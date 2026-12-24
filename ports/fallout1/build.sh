# Runs once for each architecture. $SRC has the sources from build.toml with patches/ applied; what goes in $PORT ships.

# zlib goes inside the game, so the firmware's own is neither needed nor replaced
cp "$BOATYARD_SYSROOT/usr/lib/$BOATYARD_TRIPLET/libz.a" "$BOATYARD_PREFIX/lib/"

cmake -S "$SRC/fallout1-ce" -B "$BUILD/fallout1-ce" -G Ninja \
  -DFETCHCONTENT_SOURCE_DIR_ADECODE="$SRC/adecode" -DFETCHCONTENT_SOURCE_DIR_FPATTERN="$SRC/fpattern"
cmake --build "$BUILD/fallout1-ce"
$STRIP -o "$PORT/fallout-ce.$ARCH" "$BUILD/fallout1-ce/fallout-ce"

# The on-screen keyboard
cmake -S "$SRC/omniosk" -B "$BUILD/omniosk" -G Ninja -DOMNI_BUILD_TESTS=OFF -DOMNI_BUILD_EVDEV=OFF
cmake --build "$BUILD/omniosk"
mkdir -p "$PORT/libs.$ARCH"
$STRIP -o "$PORT/libs.$ARCH/libomni_osk.so" "$BUILD/omniosk/lib/libomni_osk.so"
