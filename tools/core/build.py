"""Makes the zip of a port, or the squashfs of a runtime: fetches what build.toml pins, compiles if there's a build.sh, puts it together."""
import glob
import gzip
import http.client
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
import zipfile

from .unit import KINDS, LISTING, NAME, ROOT, Port, Problem, awkward, file_hash, sha256

RECORDS = "https://github.com/kloptops/PortMaster-Core/releases/latest/download/records.json"

DATE = (2024, 1, 1, 0, 0, 0)  # every file in every zip: the same files always make the same zip
BIG = 2 * 1024 ** 3
SPLIT_OVER, PART = 90 * 1024 ** 2, 50 * 1024 ** 2  # like PortMaster-New
SPLIT_BY_US = "# Split into parts by ./port, because GitHub refuses files over 100 MB"
YARD = {"aarch64": "arm64", "x86_64": "x86", "armhf": "armhf"}


class Unreadable(Problem):
    """A repo or a commit that isn't there (any more)"""


def say(text):
    print(text, file=sys.stderr, flush=True)


def run(*args, cwd=None, quiet=False, env=None):
    args = [str(a) for a in args]
    done = subprocess.run(args, cwd=cwd, env={**os.environ, **({'PWD': str(cwd)} if cwd else {}), **(env or {})}, stdout=subprocess.PIPE if quiet else sys.stderr, stderr=subprocess.STDOUT if quiet else None, text=True)
    if done.returncode:
        raise Problem(f"this didn't work: {' '.join(args)}\n{(done.stdout or '')[-3000:]}".rstrip())
    return done.stdout or ""


def git_env():
    """Only https, no questions, and nothing from the person's own git settings that could run a program on checkout."""
    # lots of repos name their submodules in ways that only work with an account, or don't work any more
    old, n = {}, int(os.environ.get("GIT_CONFIG_COUNT", 0))
    for i, way in enumerate(("git@github.com:", "ssh://git@github.com/", "git://github.com/", "http://github.com/"), n):
        old.update({f"GIT_CONFIG_KEY_{i}": "url.https://github.com/.insteadOf", f"GIT_CONFIG_VALUE_{i}": way, "GIT_CONFIG_COUNT": str(i + 1)})
    return {**old, "GIT_ALLOW_PROTOCOL": os.environ.get("CORE_GIT_PROTOCOLS", "https"), "GIT_TERMINAL_PROMPT": "0", "GIT_LFS_SKIP_SMUDGE": "1"}


WAITS = (5, 20, 60, 120)  # seconds: servers are away for a moment every day, and a build shouldn't fail over that
AWAY = re.compile(r"could not resolve|couldn't connect|failed to connect|unreachable|timed out|connection (was )?(reset|refused)|early EOF|RPC failed|unexpected disconnect|returned error: (429|5\d\d)", re.I)


def patiently(do, away):
    """Tries again a few times if the server is away. away(problem): is it that, or is there no point?"""
    for wait in (*WAITS, None):
        try:
            return do()
        except Exception as e:
            if wait is None or not away(e):
                raise
            say(f"  {str(e).strip().splitlines()[-1][:200]}\n  trying again in {wait} seconds")
            time.sleep(wait)


def fresh(path):
    if path.exists():
        shutil.rmtree(path)
    path.mkdir(parents=True)
    return path


def checkout(url, rev, dest, only=None):
    """One commit of a repo, and of only some of its folders if asked: Core's own 40 GB predecessor takes seconds this way."""
    fresh(dest)
    env = git_env()
    run("git", "init", "-q", dest, quiet=True)
    git = lambda *a: patiently(lambda: run("git", "-C", dest, *a, quiet=True, env=env), lambda e: AWAY.search(str(e)))
    git("remote", "add", "origin", url)
    if only:
        git("config", "remote.origin.promisor", "true")
        git("config", "remote.origin.partialclonefilter", "blob:none")
        git("sparse-checkout", "set", "--no-cone", *[f"/{o}/" for o in only])
    try:
        git("fetch", "-q", "--depth", "1", *(["--filter=blob:none"] if only else []), "origin", rev)
    except Problem as e:
        say(str(e))
        try:  # some servers only give whole branches
            git("fetch", "-q", "--tags", "origin", "+refs/heads/*:refs/remotes/origin/*")
            git("cat-file", "-e", f"{rev}^{{commit}}")
        except Problem:
            raise Unreadable(f"can't get {url} at {rev[:10]}. Is that repo public, and is that version pushed?")
    git("checkout", "-q", rev)
    if not only and (dest / ".gitmodules").is_file():
        git("submodule", "update", "-q", "--init", "--recursive", "--depth", "1")


def download(url, digest, cache):
    f = cache / digest
    if f.is_file() and file_hash(f) == digest:
        return f
    say(f"getting {url}")
    cache.mkdir(parents=True, exist_ok=True)
    part = cache / (digest + ".part")

    def get():
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "portmaster-core"}), timeout=60) as r, open(part, "wb") as w:
            size = 0
            for block in iter(lambda: r.read(1 << 20), b""):
                size += len(block)
                if size > BIG:
                    raise Problem(f"{url} is over 2 GB")
                w.write(block)
            if size < int(r.headers.get("Content-Length") or 0):
                raise OSError("the connection was lost halfway")

    try:
        patiently(get, lambda e: isinstance(e, (OSError, http.client.HTTPException)) and (getattr(e, "code", 500) >= 500 or e.code == 429))
    except (OSError, http.client.HTTPException) as e:
        raise Problem(f"couldn't download {url}: {e}")
    got = file_hash(part)
    if got != digest:
        part.unlink()
        raise Problem(f"{url} isn't the file that was pinned.\n  expected {digest}\n  got      {got}\nIf you meant to change it, put the new checksum in build.toml.")
    part.rename(f)
    return f


def safe_zip(path):
    """The files in a zip: {name: ZipInfo}. Refuses names that would land outside the folder, links, and bombs."""
    try:
        z = zipfile.ZipFile(path)
    except zipfile.BadZipFile:
        raise Problem("that isn't a zip file")
    files = {}
    for i in z.infolist():
        name = i.filename.replace("\\", "/")
        if i.is_dir() or "__MACOSX" in name or name.endswith(".DS_Store"):
            continue
        if name.startswith("/") or ".." in name.split("/") or re.match(r"^[A-Za-z]:", name) or any(ord(c) < 32 for c in name):
            raise Problem(f"the zip has a file with an unsafe name: {name!r}")
        if (i.external_attr >> 16) & 0o170000 == 0o120000:
            raise Problem(f"{name} in the zip is a link, and links don't survive SD cards")
        files[name] = i
    if sum(i.file_size for i in files.values()) > 2 * BIG:
        raise Problem("the zip unpacks to more than 4 GB")
    return z, files


def copy_tree(src, dest):
    for p in sorted(src.rglob("*")):
        if ".git" in p.relative_to(src).parts:
            continue
        if p.is_symlink():
            raise Problem(f"{p.relative_to(src)} is a link, and links don't survive SD cards")
        if p.is_file() and p.name != ".DS_Store" and not p.name.startswith("._"):
            to = dest / p.relative_to(src)
            to.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(p, to)


def parts_of(whole):
    """GitHub refuses files over 100 MB, so those are kept as name.part.001, .002... like in PortMaster-New, and joined before the zip is made"""
    return sorted(p for p in whole.parent.glob(glob.escape(whole.name) + ".part.*") if re.search(r"\.part\.\d{3}\Z", p.name))


def join(whole):
    temp = whole.with_name(whole.name + ".joining")
    with open(temp, "wb") as w:
        for part in parts_of(whole):
            with open(part, "rb") as r:
                shutil.copyfileobj(r, w)
    temp.replace(whole)


def join_parts(folder):
    for first in sorted(folder.rglob("*.part.001")):
        whole = first.with_name(first.name[:-9])
        join(whole)
        for part in parts_of(whole):
            part.unlink()


def big_files(u, seen):
    """In a porter's own folder: every file GitHub would refuse gets its parts beside it, and .gitignore keeps the whole one out of git. They
    work on the whole file and never have to think about the parts. `seen`: {file: how it was when both were last the same}, which tells
    who changed: they (new parts), or somebody else whose parts came in from GitHub (a new whole file)."""
    done, ignore = [], []
    files = [p for p in u.files() if not p.is_symlink()]
    found = {p for p in files if p.stat().st_size > SPLIT_OVER and not re.search(r"\.part\.\d{3}\Z", p.name)}
    found |= {p.with_name(p.name[:-9]) for p in files if p.name.endswith(".part.001")}
    for whole in sorted(found):
        name, parts = whole.relative_to(u.path).as_posix(), parts_of(whole)
        key, ours = f"{u.id}/{name}", file_hash(whole) if whole.is_file() else None
        theirs = file_hash(*parts) if parts else None
        if ours is None or (theirs not in (None, ours) and seen.get(key) == ours):
            join(whole)
            ours = theirs
            done.append(f"{name}: put together from its {len(parts)} parts")
        elif theirs != ours:
            if theirs and seen.get(key) not in (None, theirs):
                raise Problem(f"{u.id}/{name} was changed here, and on GitHub too. Keep one: delete {whole.name} to get GitHub's, or delete {whole.name}.part.* to keep yours. Then try again.")
            for p in parts:
                p.unlink()
            part = PART if whole.stat().st_size % PART else PART - 1  # the last one is always smaller: see unit.wrong_parts
            with open(whole, "rb") as f:
                n = 0
                while block := f.read(part):
                    n += 1
                    whole.with_name(f"{whole.name}.part.{n:03d}").write_bytes(block)
            done.append(f"{name}: split into {n} parts, because GitHub refuses files over 100 MB. Keep working on {whole.name} itself")
        seen[key] = ours
        ignore.append("/" + re.sub(r"([\\\[*?])", r"\\\1", name))
    file = u.path / ".gitignore"
    have = file.read_text("utf-8").splitlines() if file.is_file() else []
    marks = [i for i, l in enumerate(have) if l in (SPLIT_BY_US, "# Autogenerated by tools/build_data.py")]  # the second is PortMaster-New's
    theirs = have[:marks[0]] if marks else have  # below that line it's ours, and a file that isn't split now goes
    want = theirs + ([SPLIT_BY_US, *(l for l in ignore if l not in theirs)] if ignore else [])
    if want != have:
        file.write_text("\n".join(want) + "\n", "utf-8") if want else file.unlink()
    return done


def is_elf(p):
    with open(p, "rb") as f:
        return f.read(4) == b"\x7fELF"


def boatyard():
    """The pinned Boatyard: it only holds the script, and downloads the build image itself."""
    if os.environ.get("BOATYARD"):
        return os.environ["BOATYARD"]
    if os.name == "nt":
        raise Problem("Compiling doesn't work from Windows itself. Use WSL, or push: GitHub compiles it for you.")
    url, rev = (ROOT / "tools/boatyard.version").read_text().split()
    d = ROOT / ".work/tools" / f"boatyard-{rev[:12]}"
    if not (d / "boatyard").is_file():
        checkout(url, rev, d)
    if not (os.environ.get("BOATYARD_ENGINE") or shutil.which("docker") or shutil.which("podman")):
        raise Problem("This port is compiled, and that takes Docker or Podman here. You don't need either: `./port share` has GitHub compile it.")
    return str(d / "boatyard")


# What a build.sh starts with. The same names mean the same in both places it can run
RUN_SH = """#!/bin/bash
# Written by tools/core/build.py: what every build.sh starts with
set -euo pipefail
export ARCH={arch} SRC={project}/src BUILD={project}/build/{arch} PORT={project}/made/{arch}
export SOURCE_DATE_EPOCH=1704067200 TZ=UTC LC_ALL=C.UTF-8 PYTHONHASHSEED=0
# folders on this computer stay out of the programs, so a build is the same wherever it's made
export CFLAGS="-O2 -ffile-prefix-map={project}=. ${{CFLAGS:-}}" CXXFLAGS="-O2 -ffile-prefix-map={project}=. ${{CXXFLAGS:-}}"
mkdir -p "$BUILD/.bin" "$PORT"
{where}
# lots of older makefiles look for this
printf '#!/bin/sh\nexec pkg-config $(echo "$@" | sed "s/--version/--modversion/;s/--static-libs/--libs/") sdl2\n' > "$BUILD/.bin/sdl2-config"
chmod +x "$BUILD/.bin/sdl2-config"; export PATH="$BUILD/.bin:$PATH"
cd {project}
source {project}/build.sh
"""
IN_BOATYARD = """export PREFIX=$BOATYARD_PREFIX
# try_it PROGRAM...: runs something you just built, for any architecture
try_it() { /opt/boatyard/bin/boatyard-emulate "$BOATYARD_ARCH" "$@"; }
# ship_libs PROGRAM...: puts the libraries it needs, and firmware doesn't have, in the port's libs.$ARCH
ship_libs() { /opt/boatyard/bin/boatyard-check collect "$PORT/libs.$ARCH" "$@"; }"""
FIRMWARE = "ld-linux.*|lib(c|m|dl|rt|pthread|util|resolv|gcc_s|z|SDL2-2[.]0|GL|OpenGL|EGL|GLESv1_CM|GLESv2|GLdispatch|GLX|drm|gbm|asound|udev|pulse|pulse-simple|SDL2_image-2[.]0|SDL2_mixer-2[.]0|png16|freetype|expat|bz2)"
IN_NATIVE = """export HOME=$BUILD PREFIX=$BUILD/prefix CC=gcc CXX=g++ STRIP=strip MAKEFLAGS=-j$(nproc) CMAKE_BUILD_PARALLEL_LEVEL=$(nproc)
export PKG_CONFIG_PATH=$PREFIX/lib/pkgconfig CPATH=$PREFIX/include LDFLAGS="-L$PREFIX/lib" PATH=$PREFIX/bin:$PATH; mkdir -p "$PREFIX"/{bin,lib,include}
try_it() { "$@"; }
ship_libs() {
  mkdir -p "$PORT/libs.$ARCH"
  { ldd "$@" || true; } | awk '/=> [/]/ {print $3}' | sort -u | grep -vE '/(FIRMWARE)[.]so' | while read -r l; do cp -L "$l" "$PORT/libs.$ARCH/"; echo "$l"; done
}""".replace("FIRMWARE", FIRMWARE)

# native = true: a plain Debian 11 or Ubuntu 22.04 on the real kind of machine, for what doesn't cross-compile. Exactly these images
PLAIN = {"2.31": "debian:11-slim@sha256:e5b6442dd2e9684cf5e87d8338b5968f3b348636fc0be6d7850a381e3731a2bd", "2.35": "ubuntu:22.04@sha256:f8094bc50f643efc04935a4bc01e4050c7e117cfaefc6653c8215aa876f7762f"}
PLATFORM = {"aarch64": "linux/arm64", "x86_64": "linux/amd64"}
# The same recipe gets the same packages for good: Debian 11 is finished and in the archive, and Ubuntu keeps every day
UBUNTU_DAY = "20261223T000000Z"  # not before the image above was made, or its packages are newer than the ones here
SNAPSHOT = "apt-get update && apt-get install -y --no-install-recommends ca-certificates && rm -f /etc/apt/sources.list && for s in jammy jammy-updates jammy-security; do " \
           f"echo \"deb https://snapshot.ubuntu.com/ubuntu/{UBUNTU_DAY} $s main universe\" >> /etc/apt/sources.list; done && "
ARCHIVE = "printf 'deb http://archive.debian.org/debian bullseye main\\ndeb http://archive.debian.org/debian-security bullseye-security main\\n' > /etc/apt/sources.list && "


def fetch_sources(u, pins, project, cache):
    src = fresh(project / "src")
    for name, s in pins.get("source", {}).items():
        say(f"source {name}: {s.get('git') or s['url']}")
        if "git" in s:
            checkout(s["git"], s["rev"], src / name)
        else:
            f = download(s["url"], s["sha256"], cache)
            (src / name).mkdir()
            if zipfile.is_zipfile(f):
                z, files = safe_zip(f)
                top = {n.split("/")[0] for n in files}
                strip = 1 if len(top) == 1 else 0
                for n, i in files.items():
                    to = src / name / "/".join(n.split("/")[strip:])
                    to.parent.mkdir(parents=True, exist_ok=True)
                    to.write_bytes(z.read(i))
            else:
                run("tar", "xf", f, "-C", src / name, "--strip-components=1", quiet=True)
        for patch in sorted((u.path / "patches" / name).glob("*.patch")):
            say(f"  patch {patch.name}")
            run("git", "apply", "--whitespace=nowarn", patch, cwd=src / name, quiet=True, env={"GIT_CEILING_DIRECTORIES": str(src)} if "git" in s else {"GIT_DIR": "/nonexistent"})


def native_image(glibc, arch, packages):
    engine = os.environ.get("BOATYARD_ENGINE") or shutil.which("docker") or shutil.which("podman")
    if not engine:
        raise Problem("This port is compiled, and that takes Docker or Podman here. You don't need either: `./port share` has GitHub compile it.")
    text = f"""FROM {PLAIN[glibc]}
RUN echo 'Acquire::Retries "6";' > /etc/apt/apt.conf.d/80patient && {ARCHIVE if glibc == "2.31" else SNAPSHOT}apt-get -o Acquire::Check-Valid-Until=false update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \\
  build-essential pkg-config git ca-certificates file python3 cmake ninja-build xz-utils unzip patch {" ".join(sorted(packages))}
"""
    tag = f"portmaster-native:{sha256((arch + text).encode())[:12]}"
    if subprocess.run([engine, "image", "inspect", tag], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode:
        with tempfile.TemporaryDirectory() as d:
            (pathlib.Path(d) / "Dockerfile").write_text(text)
            run(engine, "build", "--platform", PLATFORM[arch], "-t", tag, d)
    return engine, tag


def run_build(u, project, pins, here, glibc, arch, offline):
    if pins.get("native"):
        engine, tag = native_image(glibc, arch, [*pins.get("packages", []), *pins.get("tools", [])])
        run(engine, "run", "--rm", "--platform", PLATFORM[arch], *(["--network", "none"] if offline else []), "-v", f"{here}:{here}", "-w", here, "-u", f"{os.getuid()}:{os.getgid()}", tag, "bash", "run.sh")
    else:
        lines = [f"glibc {glibc}"] + [f"tool {p}" for p in pins.get("tools", [])] + (["arch armhf"] if "armhf" in u.arches() else []) + (["compiler clang"] if pins.get("compiler") == "clang" else []) + list(pins.get("packages", []))
        (project / "boatyard.packages").write_text("\n".join(lines) + "\n")
        run(boatyard(), YARD[arch], "bash", "run.sh", cwd=here, env={"BOATYARD_NETWORK": "none"} if offline else {})


def compile_arch(u, project, cache, arch):
    """Runs build.sh for one architecture. What it leaves in $PORT is in project/made/<arch>. Returns what of that was ready-made in the sources."""
    pins, here = u.recipe(), pathlib.Path(os.path.abspath(project))
    glibc = str(pins.get("glibc", "2.35"))
    if not (project / "src").is_dir():
        fetch_sources(u, pins, project, cache)
        theirs = ready_made(project)  # before build.sh runs: it could delete them, and it makes programs in there itself
        sources_list(project).write_text(json.dumps(sorted(theirs)))
        shutil.copyfile(u.path / "build.sh", project / "build.sh")
    fresh(project / "made" / arch)
    say(f"building {u.name} for {arch}")
    (project / "run.sh").write_text(RUN_SH.format(arch=arch, project=here, where=IN_NATIVE if pins.get("native") else IN_BOATYARD))
    # Everything a build uses is pinned and already here, so it doesn't get a network: what isn't in build.toml can't sneak in
    offline = not pins.get("online")
    hint = ("\nDoes it say \"Could not resolve host\" above? Then it wanted to download something, and there's no network while it compiles. Add that as a [source.NAME] in build.toml "
            "and tell the build where it is. For CMake's FetchContent that's -DFETCHCONTENT_SOURCE_DIR_NAME=\"$SRC/name\": see ports/fallout1 in PortMaster-Ports.") if offline else ""
    try:
        run_build(u, project, pins, here, glibc, arch, offline)
    except Problem as e:
        raise Problem(f"{e}{hint}")
    theirs = set(json.loads(sources_list(project).read_text()))
    made = {p.relative_to(project / "made" / arch).as_posix(): p for p in sorted((project / "made" / arch).rglob("*")) if p.is_file() and not p.is_symlink()}
    if not made:
        raise Problem(f"build.sh put nothing in $PORT for {arch}")
    if not pins.get("native"):
        check_programs(boatyard(), project, f"made/{arch}")
    return sorted(n for n, p in made.items() if is_elf(p) and file_hash(p) in theirs)


def compile_unit(u, project, cache):
    """Compiles it for every architecture, or takes what other machines compiled (CORE_MADE: a folder with <kind>-<name>-<arch>.tar).
    Returns {architecture: names of the files that were ready-made in the sources}"""
    ready, elsewhere = {}, os.environ.get("CORE_MADE")
    for arch in u.arches():
        if elsewhere:
            tar = pathlib.Path(elsewhere) / f"{u.kind}-{u.name}-{arch}.tar"
            if not tar.is_file():
                raise Problem(f"compiling it for {arch} didn't work: that job's log says why")
            fresh(project / "made" / arch)
            run("tar", "xf", tar.resolve(), "-C", project / "made" / arch, quiet=True)
            note = project / "made" / arch / ".ready-made.json"
            ready[arch] = json.loads(note.read_text())
            note.unlink()
        else:
            ready[arch] = compile_arch(u, project, cache, arch)
    return ready


def compile_for(u, arch, out):
    """One architecture of one unit, packed for the job that puts it together"""
    place = pathlib.Path(os.environ.get("CORE_WORK") or u.root / ".work")
    work = place / u.id
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    u = whole(u, place / "whole", place / "cache")
    if arch not in u.arches():
        raise Problem(f"{u.id} isn't for {arch}")
    ready = compile_arch(u, work, place / "cache", arch)
    note = work / "made" / arch / ".ready-made.json"
    if note.is_symlink() or note.exists():
        raise Problem(f"build.sh made a {note.name}, and that name is ours")
    note.write_text(json.dumps(ready))
    pathlib.Path(out).mkdir(parents=True, exist_ok=True)
    run("tar", "cf", (pathlib.Path(out) / f"{u.kind}-{u.name}-{arch}.tar").resolve(), "-C", work / "made" / arch, ".", quiet=True)


def bring_together(u, project, dest):
    """Puts what was compiled for each architecture in one folder. Returns (every file, the ready-made ones)"""
    made, theirs = {}, set()
    for arch, ready in compile_unit(u, project, project.parents[1] / "cache").items():
        folder = project / "made" / arch
        for p in sorted(folder.rglob("*")):
            if p.is_symlink():
                raise Problem(f"build.sh made a link, {p.relative_to(folder)}, and links don't survive SD cards")
            if p.is_file():
                n = p.relative_to(folder).as_posix()
                if n in made and file_hash(made[n]) != file_hash(p):
                    raise Problem(f"build.sh makes a different {n} for each architecture. Put $ARCH in its name, or in its folder's.")
                made[n] = p
                (dest / n).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(p, dest / n)
        theirs |= set(ready)
    return sorted(made), theirs


def files_hash(files):
    """One hash for what's inside, whatever the zip itself looks like: {name: path}"""
    return sha256("\n".join(f"{file_hash(p)}  {n}" for n, p in sorted(files.items())).encode())


def write_zip(files, dest):
    """{name in the zip: path}. Same files, same zip: fixed dates, order and permissions."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for name, p in sorted(files.items(), key=lambda f: f[0].lower()):
            i = zipfile.ZipInfo(name, DATE)
            with open(p, "rb") as f:
                runs = f.read(4) == b"\x7fELF" or name.endswith(".sh")
                f.seek(0)
                i.external_attr = (0o100755 if runs else 0o100644) << 16
                i.compress_type, i.create_system = zipfile.ZIP_DEFLATED, 3
                i.file_size = p.stat().st_size
                with z.open(i, "w") as w:
                    shutil.copyfileobj(f, w, 1 << 20)


def unpack_port(url, digest, dest, cache):
    """A finished zip, laid out as ports/<name>/ in a ports repo would be. Returns the port."""
    z, files = safe_zip(download(url, digest, cache))
    jsons = [n for n in files if n.count("/") == 1 and n.endswith("/port.json")]
    if len(jsons) != 1:
        raise Problem("the zip needs one <port folder>/port.json. Is it a PortMaster port, with the .sh and the port's folder at the top?")
    main = jsons[0].split("/")[0]
    try:
        raw = json.loads(z.read(files[jsons[0]]).decode("utf-8"))
        name = re.sub(r"\.zip$", "", str(raw["name"]).lower())
        items = [str(i).rstrip("/") for i in raw["items"]]
        if isinstance(raw.get("attr"), dict):
            raw["attr"]["image"] = None  # filled in when the zip is made
    except (ValueError, KeyError, TypeError):
        raise Problem("the zip's port.json can't be read, or has no name and items")
    if not NAME.match(name):
        raise Problem(f"the port.json's name {name!r} can't be a port's name")
    u = Port(name, dest)
    fresh(u.path)
    # zips made by PortMaster-New call the port's README <name>.md, and a README.md beside that is the game's own
    inside = [n.split("/")[1] for n in files if n.startswith(main + "/") and n.count("/") == 1]
    readme = next((n for want in (f"{name}.md", "readme.md") for n in inside if n.lower() == want), None)
    for n, i in files.items():
        first, _, inner = n.partition("/")
        if first not in items:
            continue
        to = u.path / n
        if first == main and inner == "port.json":
            (u.path / "port.json").write_text(json.dumps(raw, indent=2, ensure_ascii=False) + "\n", "utf-8")
            continue
        if first == main and inner == readme:
            to = u.path / "README.md"
        elif first == main and "/" not in inner and LISTING.match(inner) and inner.lower() != "readme.md":
            to = u.path / inner
        to.parent.mkdir(parents=True, exist_ok=True)
        with z.open(i) as r, open(to, "wb") as w:
            shutil.copyfileobj(r, w, 1 << 20)
    return u


def whole(u, work, cache=None, ours=True):
    """The whole port behind an entry: what source.toml points at, with this repo's copy of everything it has one of.
    ours=False: as the porter has it. In a ports repo it's simply the port itself."""
    pin = u.pin()
    if not pin:
        return u
    got = fetch_pin(pin, u.kind, u.name, work, cache or u.root / ".work/cache")
    if ours:
        from . import layout
        for n in layout.split(got)[0]:  # this repo decides about these, also when it no longer has one
            (got.path / n).unlink()
        for p in u.files():
            if u.rel(p) not in layout.OURS:
                (got.path / u.rel(p)).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(p, got.path / u.rel(p))
    return got


def fetch_pin(pin, kind, name, work, cache):
    if "zip" in pin:
        got = unpack_port(pin["zip"], pin["sha256"], work, cache)
        if name and got.name != name:
            raise Problem(f"{pin['zip']} is {got.name}, not {name}")
        return got
    say(f"{kind}/{name}: from {pin['repo']} at {pin['commit'][:10]}")
    checkout(pin["repo"], pin["commit"], work, only=[f"{kind}/{name}"])
    got = KINDS[kind](name, work)
    if not got.exists:
        raise Problem(f"{pin['repo']} has no {kind}/{name}/ at that commit")
    if pin.get("tree") and run("git", "-C", work, "rev-parse", f"{pin['commit']}:{kind}/{name}", quiet=True, env=git_env()).strip() != pin["tree"]:
        raise Problem(f"{kind}/{name} in {pin['repo']} isn't the port that was sent")
    from . import data
    if pin["repo"] in data.repos():
        kept_files(got, pin, work.parent / (work.name + ".files"), cache)
    return got


def kept_files(u, pin, work, cache):
    """What the recipe's [files] downloads, from our own copy of it: then it doesn't matter if it's gone from where the porter had it"""
    for f in u.recipe().get("files", {}).values():
        to = cache / f["sha256"]
        if to.is_file():
            continue
        checkout(pin["repo"], pin["commit"], work, only=[f"files/{f['sha256']}"])
        parts = sorted((work / "files" / f["sha256"]).glob("*"))
        if parts:
            cache.mkdir(parents=True, exist_ok=True)
            with open(str(to) + ".part", "wb") as w:
                for p in parts:
                    with open(p, "rb") as r:
                        shutil.copyfileobj(r, w)
            pathlib.Path(str(to) + ".part").rename(to)  # download() checks it before it's used
        shutil.rmtree(work)


def get_from_repos(recipe, stage, work):
    """[get.*]: a folder of somebody's repo, at one commit, straight into the port. For games that are in a repo already.
    If `to` ends in .tar.gz or .zip it's packed into that."""
    for name, g in recipe.get("get", {}).items():
        say(f"get {name}: {g['git']} at {g['rev'][:10]}")
        folder = str(g.get("folder", "")).strip("/")
        d = work / "get" / name
        checkout(g["git"], g["rev"], d, only=[folder] if folder else None)
        if not (d / folder).is_dir():
            raise Problem(f"{g['git']} has no folder {folder!r} at that commit")
        to = stage / g["to"]
        if packed(g["to"]):
            loose = work / "get" / (name + ".files")
            copy_tree(d / folder, loose)
            pack({p.relative_to(loose).as_posix(): p for p in loose.rglob("*") if p.is_file()}, to, folder.split("/")[-1])
            shutil.rmtree(loose)
        else:
            copy_tree(d / folder, to)
        shutil.rmtree(d)


def packed(to):
    return to.endswith((".tar.gz", ".zip"))


def pack(files, dest, top):
    """One archive with everything under `top`/: thousands of small files take forever on an SD card. Same files, same archive."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    names = {f"{top}/{n}" if top else n: p for n, p in files.items()}
    if dest.name.endswith(".zip"):
        return write_zip(names, dest)
    with open(dest, "wb") as raw, gzip.GzipFile("", "wb", 6, raw, mtime=0) as z, tarfile.open(fileobj=z, mode="w|", format=tarfile.GNU_FORMAT) as t:
        for n, p in sorted(names.items()):
            i = tarfile.TarInfo(n)
            i.size, i.mode, i.mtime = p.stat().st_size, 0o755 if is_elf(p) or n.endswith(".sh") else 0o644, 1704067200
            with open(p, "rb") as f:
                t.addfile(i, f)


def get_files(recipe, stage, cache):
    for name, f in recipe.get("files", {}).items():
        to = stage / name
        to.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(download(f["url"], f["sha256"], cache), to)


def port_files(u, info, stage):
    """What goes in the zip, in PortMaster's layout: {name: path}"""
    main = u.dirs(info)[0]
    files = {p.relative_to(stage).as_posix(): p for p in stage.rglob("*") if p.is_file()}
    made = stage.parent / "port.json"
    # without the picture names, so a new cover is only a change to the listing
    made.write_text(json.dumps({**info, "attr": {**info["attr"], "image": {}}}, indent=4), "utf-8")
    files[f"{main}/port.json"] = made
    for p in sorted(u.path.iterdir()):
        if p.name in info["items"] and p.is_file():
            files[p.name] = p
        elif p.name.lower() == "readme.md":
            for own in [n for n in files if n.lower() == f"{main}/readme.md".lower()]:
                files[f"{main}/README.game.md"] = files.pop(own)  # the game came with one too
            files[f"{main}/README.md"] = p
        elif LISTING.match(p.name) and p.name.lower() != "port.json":
            files[f"{main}/{p.name}"] = p
    for n in files:
        if n.split("/")[0] not in [i.rstrip("/") for i in info["items"]]:
            raise Problem(f"{n} isn't in port.json's items, so it can't be in the zip")
    for n, why in awkward(files):
        raise Problem(f"{n} {why}")
    return files


def released_include(name, cache):
    """An include as PortMaster-Core released it: everybody gets the same file"""
    try:
        with urllib.request.urlopen(urllib.request.Request(os.environ.get("CORE_RECORDS", RECORDS), headers={"User-Agent": "portmaster-core"}), timeout=60) as r:
            record = json.load(r).get(f"{name}.include.zip")
    except (OSError, ValueError) as e:
        raise Problem(f"can't look up the include {name}: {e}")
    if not record:
        raise Problem(f"PortMaster has no include called {name}. If it's new, send that first.")
    return download(record["url"], record["sha256"], cache)


def add_includes(u, recipe, stage, cache):
    """Puts the files of each include in the port's folder, for the machines the port is for. Returns {name in the zip: include}"""
    came, main = {}, u.dirs()[0]
    for name in recipe.get("include", []):
        z, files = safe_zip(released_include(name, cache))
        has = {n.split("/")[0] for n in files}
        want = [a for a in u.arches() if a in has] or sorted(has)
        for n, i in files.items():
            arch, n = n.split("/", 1)
            to = f"{main}/{n}"
            if arch not in want or came.get(to) == name and (stage / to).read_bytes() == z.read(i):
                continue
            if to in came:
                raise Problem(f"{n} is in both {came[to]} and {name}")
            if (u.path / to).exists():
                raise Problem(f"delete {to}: it comes from the include {name}")
            came[to] = name
            (stage / to).parent.mkdir(parents=True, exist_ok=True)
            (stage / to).write_bytes(z.read(i))
    return came


def check_programs(yard, work, folder):
    """Boatyard's "will it run on the devices?", for everything but Android's own libraries: a loader like gmloader runs those"""
    found = [p.relative_to(work).as_posix() for p in sorted((work / folder).rglob("*")) if p.is_file() and is_elf(p) and not re.search(r"/(arm64-v8a|armeabi[^/]*|x86|x86_64)/lib[^/]*\.so$", p.as_posix())]
    if found:
        run(yard, "check", *found, cwd=os.path.abspath(work))


def sources_list(project):
    return project.parent / f".{project.name}.ready-made.json"  # not in the folder build.sh can write to


def ready_made(project):
    """Programs that were in the sources already: a build.sh that only copies one hasn't compiled it"""
    return {file_hash(p) for p in (project / "src").rglob("*") if p.is_file() and not p.is_symlink() and is_elf(p)} if (project / "src").is_dir() else set()


def build_include(u, out, work, cache):
    if not u.compiled:
        raise Problem(f"{u.id} has no recipe")
    _, theirs = bring_together(u, work, fresh(work / "zip"))  # also says if a file is different for each
    files = {p.relative_to(work / "made").as_posix(): p for a in u.arches() for p in sorted((work / "made" / a).rglob("*")) if p.is_file()}
    dest = pathlib.Path(out) / u.outputs()[0]
    write_zip(files, dest)
    programs = {n: n.split("/", 1)[1] in theirs for n, p in files.items() if is_elf(p)}
    return dest, {"files": [dest.name], "built": sorted(n for n, t in programs.items() if not t), "supplied": sorted(n for n, t in programs.items() if t), "files_hash": files_hash(files)}


def compiled_before(u, stage, cache):
    """The programs of an earlier build with the same recipe, if CORE_REUSE has one: {unit id: {recipe, url, sha256, made}}.
    Only PortMaster-Core's own builds are offered there, never a porter's."""
    old = json.loads(os.environ.get("CORE_REUSE") or "{}").get(u.id)
    if not old or old["recipe"] != u.recipe_hash():
        return None
    try:
        z, files = safe_zip(download(old["url"], old["sha256"], cache))
    except Problem as e:
        say(f"compiling after all: {e}")
        return None
    if not old["made"] or not set(old["made"]) <= set(files):
        return None
    say(f"{u.id}: the recipe hasn't changed, so its programs come from {old['url']}")
    for n in old["made"]:
        (stage / n).parent.mkdir(parents=True, exist_ok=True)
        (stage / n).write_bytes(z.read(files[n]))
    return sorted(old["made"])


def build_port(u, out, work, cache):
    info, recipe = u.info(), u.recipe()
    stage = fresh(work / "zip")
    came = add_includes(u, recipe, stage, cache)
    get_from_repos(recipe, stage, work)
    for d in u.dirs(info):
        if (u.path / d).is_dir():
            copy_tree(u.path / d, stage / d)
    get_files(recipe, stage, cache)
    join_parts(stage)
    programs = lambda: {p.relative_to(stage).as_posix(): file_hash(p) for p in stage.rglob("*") if p.is_file() and is_elf(p)}
    supplied = programs()
    main = u.dirs(info)[0]
    (stage / main).mkdir(exist_ok=True)
    made, theirs = [], set()
    if u.compiled:
        made = compiled_before(u, stage, cache)
        if made is None:
            made, theirs = bring_together(u, work, stage / main)
            made, theirs = [f"{main}/{n}" for n in made], {f"{main}/{n}" for n in theirs}
    files = port_files(u, info, stage)
    dest = pathlib.Path(out) / f"{u.name}.zip"
    write_zip(files, dest)
    now = programs()
    built = sorted(n for n, h in now.items() if supplied.get(n) != h and n not in theirs)
    now = {n: h for n, h in now.items() if n not in came}
    played = {n: p for n, p in files.items() if not (n.count("/") == 1 and LISTING.match(n.split("/")[1]))}
    made = {"files": [dest.name], "built": built, "supplied": sorted(set(now) - set(built)), "includes": sorted(set(came.values())), "files_hash": files_hash(played), "recipe": u.recipe_hash(), "made": made}
    return dest, made


def build_runtime(u, out, work, cache):
    if not u.compiled:
        raise Problem(f"{u.id} is a legacy runtime from PortMaster-New: it can only be changed by giving it a recipe")
    compile_unit(u, work, cache)
    names, hashes, yard = [], {}, boatyard()
    (work / "boatyard.packages").write_text("tool squashfs-tools\n")
    for a in u.arches():
        folder, name = f"made/{a}", u.file_name(a)
        run(yard, "x86", "mksquashfs", folder, name, "-all-root", "-noappend", "-comp", "gzip", "-quiet", "-no-progress", "-mkfs-time", "0", "-all-time", "0", cwd=os.path.abspath(work))
        pathlib.Path(out).mkdir(parents=True, exist_ok=True)
        shutil.move(str(work / name), str(pathlib.Path(out) / name))
        names.append(name)
        hashes.update({f"{a}/{p.relative_to(work / folder).as_posix()}": p for p in (work / folder).rglob("*") if p.is_file()})
    return pathlib.Path(out) / names[0], {"files": names, "built": sorted(n for n, p in hashes.items() if is_elf(p)), "supplied": [], "files_hash": files_hash(hashes)}


def build(u, out, **about):
    """Builds it into `out`, with a <name>.build.json that says what it is. Returns that."""
    # Some programs remember the folder they were built in. On GitHub that's the same one in every repo, so a porter's build and ours match.
    place = pathlib.Path(os.environ.get("CORE_WORK") or u.root / ".work")
    out, work, cache = pathlib.Path(out), place / u.id, place / "cache"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    all_of_it = whole(u, place / "whole", cache)
    dest, made = {"ports": build_port, "runtimes": build_runtime, "includes": build_include}[u.kind](all_of_it, out, work, cache)
    about = {"version": 1, "kind": u.kind, "name": u.name, "build_hash": u.build_hash(), "compiled": all_of_it.compiled, **about, **made}
    about["files"] = {n: {"size": (out / n).stat().st_size, "md5": file_hash(out / n, kind="md5"), "sha256": file_hash(out / n)} for n in made["files"]}
    if u.kind == "ports":
        about["runtimes"] = u.info()["attr"]["runtime"]
    (out / f"{u.name}.build.json").write_text(json.dumps(about, indent=2) + "\n")
    return about
