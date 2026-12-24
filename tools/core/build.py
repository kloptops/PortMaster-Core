"""Makes the zip of a port, or the squashfs of a runtime: fetches what contents.toml pins, compiles if there's a build.sh, puts it together."""
import gzip
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tarfile
import urllib.request
import zipfile

from .unit import KINDS, LISTING, NAME, ROOT, Port, Problem, file_hash, sha256

RECORDS = "https://github.com/kloptops/PortMaster-Core/releases/latest/download/records.json"

DATE = (2024, 1, 1, 0, 0, 0)  # every file in every zip: the same files always make the same zip
BIG = 2 * 1024 ** 3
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
    return {"GIT_ALLOW_PROTOCOL": os.environ.get("CORE_GIT_PROTOCOLS", "https"), "GIT_TERMINAL_PROMPT": "0", "GIT_LFS_SKIP_SMUDGE": "1"}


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
    git = lambda *a: run("git", "-C", dest, *a, quiet=True, env=env)
    git("remote", "add", "origin", url)
    if only:
        git("config", "remote.origin.promisor", "true")
        git("config", "remote.origin.partialclonefilter", "blob:none")
        git("sparse-checkout", "set", "--no-cone", *[f"/{o}/" for o in only])
    try:
        git("fetch", "-q", "--depth", "1", *(["--filter=blob:none"] if only else []), "origin", rev)
    except Problem as e:
        say(str(e))
        raise Unreadable(f"can't get {url} at {rev[:10]}. Is that repo public, and is that version pushed?")
    git("checkout", "-q", "FETCH_HEAD")
    if not only and (dest / ".gitmodules").is_file():
        git("submodule", "update", "-q", "--init", "--recursive", "--depth", "1")


def download(url, digest, cache):
    f = cache / digest
    if f.is_file() and file_hash(f) == digest:
        return f
    say(f"getting {url}")
    cache.mkdir(parents=True, exist_ok=True)
    part = cache / (digest + ".part")
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "portmaster-core"}), timeout=60) as r, open(part, "wb") as w:
            size = 0
            for block in iter(lambda: r.read(1 << 20), b""):
                size += len(block)
                if size > BIG:
                    raise Problem(f"{url} is over 2 GB")
                w.write(block)
    except OSError as e:
        raise Problem(f"couldn't download {url}: {e}")
    got = file_hash(part)
    if got != digest:
        part.unlink()
        raise Problem(f"{url} isn't the file that was pinned.\n  expected {digest}\n  got      {got}\nIf you meant to change it, put the new checksum in contents.toml.")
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


def join_parts(folder):
    """PortMaster-New keeps files over 90 MB as name.part.001, .002..."""
    for first in sorted(folder.rglob("*.part.001")):
        whole = first.with_name(first.name[:-9])
        with open(whole, "wb") as w:
            for part in sorted(first.parent.glob(first.name[:-3].replace("[", "[[]") + "???")):
                with open(part, "rb") as r:
                    shutil.copyfileobj(r, w)
                part.unlink()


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


RUN_SH = """#!/bin/bash
# Written by tools/core/build.py: what every build.sh starts with
set -euo pipefail
export ARCH={arch} SRC={project}/src BUILD={project}/build/{arch} PORT={project}/{out}
export SOURCE_DATE_EPOCH=1704067200 TZ=UTC LC_ALL=C.UTF-8 PYTHONHASHSEED=0
# folders on this computer stay out of the programs, so a build is the same wherever it's made
export CFLAGS="-O2 -ffile-prefix-map={project}=. ${{CFLAGS:-}}" CXXFLAGS="-O2 -ffile-prefix-map={project}=. ${{CXXFLAGS:-}}"
mkdir -p "$BUILD" "$PORT"
# try_it PROGRAM...: runs something you just built, for either architecture
try_it() {{ /opt/boatyard/bin/boatyard-emulate "$BOATYARD_ARCH" "$@"; }}
# ship_libs PROGRAM...: puts the libraries it needs, and firmware doesn't have, in the port's libs.$ARCH
ship_libs() {{ /opt/boatyard/bin/boatyard-check collect "$PORT/libs.$ARCH" "$@"; }}
# lots of older makefiles look for this
mkdir -p "$BUILD/.bin"
printf '#!/bin/sh\nexec pkg-config $(echo "$@" | sed "s/--version/--modversion/;s/--static-libs/--libs/") sdl2\n' > "$BUILD/.bin/sdl2-config"
chmod +x "$BUILD/.bin/sdl2-config"; export PATH="$BUILD/.bin:$PATH"
cd {project}
source {project}/build.sh
"""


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


def compile_unit(u, pins, project, cache, outs):
    """Runs build.sh once per architecture in Boatyard's container, which sees only `project`."""
    yard = boatyard()
    lines = [f"glibc {pins.get('glibc', '2.35')}"] + [f"tool {p}" for p in pins.get("tools", [])] + (["arch armhf"] if "armhf" in u.arches() else []) + list(pins.get("packages", []))
    (project / "boatyard.packages").write_text("\n".join(lines) + "\n")
    fetch_sources(u, pins, project, cache)
    shutil.copyfile(u.path / "build.sh", project / "build.sh")
    if (project / "build").exists():
        shutil.rmtree(project / "build")
    here = pathlib.Path(os.path.abspath(project))
    for arch in u.arches():
        say(f"building {u.name} for {arch}")
        (project / "run.sh").write_text(RUN_SH.format(arch=arch, project=here, out=outs[arch]))
        # Everything a build uses is pinned and already here, so it doesn't get a network: what isn't in build.toml can't sneak in
        run(yard, YARD[arch], "bash", "run.sh", cwd=here, env={} if pins.get("online") else {"BOATYARD_NETWORK": "none"})
    return yard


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
    return got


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
    """Puts the files of each include in the port's folder. Returns {name in the zip: include}"""
    came, main = {}, u.dirs()[0]
    for name in recipe.get("include", []):
        z, files = safe_zip(released_include(name, cache))
        for n, i in files.items():
            to = f"{main}/{n}"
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


def ready_made(project):
    """Programs that were in the sources already: a build.sh that only copies one hasn't compiled it"""
    return {file_hash(p) for p in (project / "src").rglob("*") if p.is_file() and not p.is_symlink() and is_elf(p)} if (project / "src").is_dir() else set()


def build_include(u, out, work, cache):
    if not u.compiled:
        raise Problem(f"{u.id} has no recipe")
    yard = compile_unit(u, u.recipe(), work, cache, {a: "zip" for a in u.arches()})
    check_programs(yard, work, "zip")
    files = {p.relative_to(work / "zip").as_posix(): p for p in sorted((work / "zip").rglob("*")) if p.is_file()}
    dest = pathlib.Path(out) / u.outputs()[0]
    write_zip(files, dest)
    theirs = ready_made(work)
    programs = {n: file_hash(p) in theirs for n, p in files.items() if is_elf(p)}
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
    everything = lambda: {p.relative_to(stage).as_posix(): (p.stat().st_mtime_ns, p.stat().st_size) for p in stage.rglob("*") if p.is_file()}
    made, theirs = [], set()
    if u.compiled:
        made = compiled_before(u, stage, cache)
        if made is None:
            before = everything()
            compile_unit(u, recipe, work, cache, {a: f"zip/{main}" for a in u.arches()})
            check_programs(boatyard(), work, f"zip/{main}")
            made = sorted(n for n, s in everything().items() if before.get(n) != s)
            theirs = ready_made(work)
    files = port_files(u, info, stage)
    dest = pathlib.Path(out) / f"{u.name}.zip"
    write_zip(files, dest)
    now = programs()
    built = sorted(n for n, h in now.items() if supplied.get(n) != h and h not in theirs)
    now = {n: h for n, h in now.items() if n not in came}
    played = {n: p for n, p in files.items() if not (n.count("/") == 1 and LISTING.match(n.split("/")[1]))}
    made = {"files": [dest.name], "built": built, "supplied": sorted(set(now) - set(built)), "includes": sorted(set(came.values())), "files_hash": files_hash(played), "recipe": u.recipe_hash(), "made": made}
    return dest, made


def build_runtime(u, out, work, cache):
    if not u.compiled:
        raise Problem(f"{u.id} is a legacy runtime from PortMaster-New: it can only be changed by giving it a recipe")
    pins = u.recipe()
    pins["tools"] = sorted({*pins.get("tools", []), "squashfs-tools"})
    outs = {a: f"root/{a}" for a in u.arches()}
    yard = compile_unit(u, pins, work, cache, outs)
    names, hashes = [], {}
    for a, folder in outs.items():
        run(yard, "check", folder, cwd=os.path.abspath(work))
        name = u.file_name(a)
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
    about["files"] = {n: {"size": (out / n).stat().st_size, "md5": file_hash(out / n, "md5"), "sha256": file_hash(out / n)} for n in made["files"]}
    if u.kind == "ports":
        about["runtimes"] = u.info()["attr"]["runtime"]
    (out / f"{u.name}.build.json").write_text(json.dumps(about, indent=2) + "\n")
    return about
