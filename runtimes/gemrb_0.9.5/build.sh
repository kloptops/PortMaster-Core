# Runs once for each architecture. $SRC has the sources from build.toml with patches/ applied; what goes in $PORT is the runtime.
# GemRB with its own Python, OpenAL and on-screen keyboard. The small libraries are linked in, so the firmware's copies are
# never replaced in the game's process.
base="$CFLAGS -fPIC"
export CFLAGS=$base CXXFLAGS=$base CPPFLAGS="-I$BOATYARD_PREFIX/include"
P=$BOATYARD_PREFIX

at() { rm -rf "$BUILD/$1"; cp -a "$SRC/$1" "$BUILD/$1"; cd "$BUILD/$1"; echo "$ARCH: $1"; }
quiet() { "$@" > log 2>&1 || { tail -40 log; exit 1; }; }
conf() { quiet ./configure --host="$BOATYARD_TRIPLET" --prefix="$P" --enable-static --disable-shared "$@"; quiet make; quiet make install; }

at zlib; CHOST=$BOATYARD_TRIPLET quiet ./configure --static --prefix="$P"; quiet make; quiet make install
at libpng; conf
at expat; conf --without-docbook --without-tests --without-examples
at ogg; conf
at vorbis; conf --disable-oggtest
at freetype; conf --with-brotli=no --with-harfbuzz=no --with-bzip2=no
# GNU libiconv: glibc's iconv needs conversion modules (gconv) that small firmwares don't always have
at iconv; conf

# A plain Python for this container: building one for another machine takes the same version, and it compiles the scripts below
host=$BUILD/../python-host
if [ ! -x "$host/bin/python3.9" ]; then
  at python
  (unset CPATH LDFLAGS CPPFLAGS PKG_CONFIG_LIBDIR CFLAGS CXXFLAGS; export CC=gcc CXX=g++ AR=ar RANLIB=ranlib PATH=/usr/local/bin:/usr/bin:/bin
   quiet ./configure --prefix="$host" --without-ensurepip; quiet make install)
fi
export PATH=$host/bin:$PATH

# libpython, with everything GemRB's scripts can import built in, and expat and zlib inside
at python
cat > Modules/Setup.local <<SETUP
*static*
_struct _struct.c
math mathmodule.c _math.c -DPy_BUILD_CORE_BUILTIN -I\$(srcdir)/Include/internal
_random _randommodule.c -DPy_BUILD_CORE_MODULE
_datetime _datetimemodule.c -DPy_BUILD_CORE_BUILTIN
_bisect _bisectmodule.c
_heapq _heapqmodule.c -DPy_BUILD_CORE_MODULE
_json _json.c -DPy_BUILD_CORE_BUILTIN
_pickle _pickle.c -DPy_BUILD_CORE_MODULE
_opcode _opcode.c
_sha1 sha1module.c
_sha256 sha256module.c -DPy_BUILD_CORE_BUILTIN
_sha512 sha512module.c -DPy_BUILD_CORE_BUILTIN
_sha3 _sha3/sha3module.c
_md5 md5module.c
_blake2 _blake2/blake2module.c _blake2/blake2b_impl.c _blake2/blake2s_impl.c
array arraymodule.c
select selectmodule.c
fcntl fcntlmodule.c
unicodedata unicodedata.c -DPy_BUILD_CORE_BUILTIN
binascii binascii.c -I$P/include
zlib zlibmodule.c -I$P/include -L$P/lib -l:libz.a
pyexpat pyexpat.c -DHAVE_EXPAT_H -DUSE_PYEXPAT_CAPI -I$P/include -L$P/lib -l:libexpat.a
SETUP
LDFLAGS="$LDFLAGS -Wl,--as-needed -Wl,--exclude-libs,ALL" quiet ./configure --prefix="$P/python" \
  --host="$BOATYARD_TRIPLET" --build=x86_64-boatyard-linux-gnu --enable-shared --without-ensurepip --with-system-expat --disable-ipv6 \
  ac_cv_file__dev_ptmx=no ac_cv_file__dev_ptc=no ac_cv_buggy_getaddrinfo=no
quiet make libpython3.9.so
mkdir -p "$P/python"/{lib,include} "$PORT"/{libs,python/lib,licenses}
cp -r Include/. pyconfig.h "$P/python/include/"
cp libpython3.9.so.1.0 "$P/python/lib/"; ln -sf libpython3.9.so.1.0 "$P/python/lib/libpython3.9.so"
cp libpython3.9.so.1.0 "$PORT/libs/"
# The standard library, minus what a game never imports
cp -r Lib "$PORT/python/lib/python3.9"
(cd "$PORT/python/lib/python3.9" && rm -rf test */test */tests idlelib lib2to3 tkinter turtledemo turtle.py ensurepip distutils venv \
  pydoc_data pydoc.py sqlite3 ctypes curses dbm multiprocessing asyncio wsgiref xmlrpc msilib config-* site-packages && mkdir -p lib-dynload)

at openal
CFLAGS= CXXFLAGS= quiet cmake -B build -G Ninja -DCMAKE_INSTALL_PREFIX="$P/openal" -DALSOFT_UTILS=OFF -DALSOFT_EXAMPLES=OFF -DALSOFT_BACKEND_SDL2=ON \
  -DALSOFT_REQUIRE_SDL2=ON -DALSOFT_REQUIRE_ALSA=ON -DALSOFT_REQUIRE_PULSEAUDIO=ON -DALSOFT_BACKEND_OSS=OFF \
  -DALSOFT_BACKEND_JACK=OFF -DALSOFT_EMBED_HRTF_DATA=ON
quiet cmake --build build --target install
cp -L "$P/openal/lib/libopenal.so.1" "$PORT/libs/"

cd "$BUILD"
# SDL draws everything (OPENGL_BACKEND=None): GemRB's own OpenGL ES can't start on real OpenGL ES, in 0.9.5 or in master (2026-12)
cmake -S "$SRC/gemrb" -B gemrb -G Ninja -DCMAKE_INSTALL_PREFIX="$BUILD/out" -DCMAKE_SKIP_RPATH=ON -DLAYOUT=home \
  -DSDL_BACKEND=SDL2 -DOPENGL_BACKEND=None -DDISABLE_VIDEOCORE=1 -DDISABLE_WERROR=1 -DUSE_LIBVLC=OFF -DUSE_SDLMIXER=OFF \
  -DPython_INCLUDE_DIR="$P/python/include" -DPython_LIBRARY="$P/python/lib/libpython3.9.so" \
  -DIconv_IS_BUILT_IN=FALSE -DIconv_INCLUDE_DIR="$P/include" -DIconv_LIBRARY="$P/lib/libiconv.a" \
  -DZLIB_INCLUDE_DIR="$P/include" -DZLIB_LIBRARY="$P/lib/libz.a" \
  -DPNG_PNG_INCLUDE_DIR="$P/include" -DPNG_LIBRARY="$P/lib/libpng16.a" \
  -DFREETYPE_INCLUDE_DIR_ft2build="$P/include/freetype2" -DFREETYPE_INCLUDE_DIR_freetype2="$P/include/freetype2" \
  -DFREETYPE_LIBRARY="$P/lib/libfreetype.a;$P/lib/libpng16.a;$P/lib/libz.a;m" \
  -DVORBIS_FILE="$P/include" -DVORBIS_LIBRARY="$P/lib/libvorbisfile.a;$P/lib/libvorbis.a;$P/lib/libogg.a;m" \
  -DOPENAL_INCLUDE_DIR="$P/openal/include/AL" -DOPENAL_LIBRARY="$P/openal/lib/libopenal.so" \
  -DCMAKE_MODULE_LINKER_FLAGS="-Wl,--exclude-libs,ALL -Wl,--gc-sections" -DCMAKE_SHARED_LINKER_FLAGS="-Wl,--exclude-libs,ALL -Wl,--gc-sections"
cmake --build gemrb --target install
cp out/gemrb "$PORT/"
cp -r out/{plugins,GUIScripts,override,unhardcoded} "$PORT/"
cp out/libgemrb_core.so.0.9.5 "$PORT/libs/"

# The on-screen keyboard
cmake -S "$SRC/omniosk" -B omniosk -G Ninja -DOMNI_BUILD_TESTS=OFF -DOMNI_BUILD_EVDEV=OFF
cmake --build omniosk
cp omniosk/lib/libomni_osk.so "$PORT/libs/"

cd "$PORT"
find . -name __pycache__ -prune -exec rm -rf {} +
# What Python writes depends a little on the .pyc files it was itself loaded from, and those are made by several processes at once
find "$host" -name __pycache__ -prune -exec rm -rf {} +
python3.9 -B -m compileall -q --invalidation-mode unchecked-hash GUIScripts python/lib/python3.9
$STRIP --strip-unneeded gemrb libs/* plugins/*.so
chmod 755 gemrb

license() { cp "$SRC/$1" "licenses/LICENSE.$2.txt"; }
license gemrb/COPYING gemrb
license omniosk/LICENSE omniosk
license omniosk/third_party/imgui/LICENSE.txt dear-imgui
license python/LICENSE python
license openal/COPYING openal-soft
license zlib/LICENSE zlib
license libpng/LICENSE libpng
license expat/COPYING expat
license ogg/COPYING libogg
license vorbis/COPYING libvorbis
license iconv/COPYING.LIB libiconv
license freetype/docs/FTL.TXT freetype
