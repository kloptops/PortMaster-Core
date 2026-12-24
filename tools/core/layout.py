"""How a whole port is laid out in this repo, so that one ordinary pull request shows everything that changed in it, whoever sent it and
from whichever repo:

    everything a person can read      as it is: script, controls, configs, licenses, recipe, patches
    files.txt                         one line for each other file, and for the programs and scripts inside archives
    source.toml                       whose it is, and where the rest is

The bot writes these when a port is sent. The checks make them again and compare, so the list can't say something else than the port."""
import bz2
import contextlib
import io
import lzma
import hashlib

import pathlib
import re
import shutil
import subprocess
import tarfile
import tempfile
import zipfile
import zlib

from .unit import GITS, RECIPE, Problem

FILES = "files.txt"
OURS = (FILES, "source.toml")
HEADER = "# Every other file of the port: size, what it is, and its fingerprint. \"a > b\" is b inside the archive a. The bot writes this.\n"
READABLE = {".gptk", ".ini", ".cfg", ".conf", ".toml", ".yaml", ".yml", ".json", ".xml", ".txt", ".md", ".sh", ".py", ".lua", ".in", ".default", ".patch", ".frag", ".vert", ".glsl", ""}
BIGGEST, MOST = 100 * 1024, 300
SHOWN = 100          # files listed for one archive; beyond that only its programs and scripts
OPENED = 4 * 1024 ** 3
MACHINES = {183: "aarch64", 62: "x86_64", 40: "armhf", 3: "x86", 8: "mips", 243: "riscv"}
SCRIPT = re.compile(r"\.(sh|bash|py|bat|cmd|ps1|pl|rb)$", re.I)

def parts(folder):
    """{name: [paths]}: a file split into name.part.001, .002... is one file"""
    out = {}
    for p in sorted(folder.rglob("*")):
        if ".git" in p.relative_to(folder).parts or p.name == ".DS_Store" or p.name.startswith("._"):
            continue
        name = p.relative_to(folder).as_posix()
        if p.is_symlink():
            raise Problem(f"{name} is a link, and links don't survive SD cards")
        if p.is_file():
            if p.stat().st_size < 1024 and p.read_bytes().startswith(b"version https://git-lfs"):
                raise Problem(f"{name} is stored with Git LFS, so only a note about it is in the repo. Attach the file to a release and list it under [files] in build.toml")
            out.setdefault(re.sub(r"\.part\.\d{3}$", "", name), []).append(p)
    return out

def can_read(p):
    if p.stat().st_size > BIGGEST or not (p.suffix.lower() in READABLE or ".gptk" in p.name.lower()):
        return False
    try:
        return "\0" not in p.read_text("utf-8")
    except UnicodeDecodeError:
        return False

def split(u):
    """(what's copied here, the rest), both {name: [paths]}. Nobody has to know this rule: it's applied when a port is sent."""
    here, rest = {}, {}
    for n, ps in parts(u.path).items():
        first = n.split("/")[0]
        if n in OURS or n.startswith("."):
            continue
        if n.split("/")[-1].lower() in GITS:  # these tell git what to hide or skip, and here they'd do that to our reviews
            rest[n] = ps
            continue
        beside = "/" not in n or first in RECIPE
        (here if beside or (len(ps) == 1 and can_read(ps[0])) else rest)[n] = ps
    inside = [n for n in here if "/" in n and n.split("/")[0] not in RECIPE]
    if len(inside) > MOST:  # a game made of text files: they're the game, not the port
        for n in inside:
            if n.count("/") > 1:
                rest[n] = here.pop(n)
    return here, rest

def size(n):
    return f"{n / 1048576:.1f} MB" if n >= 1048576 else f"{n / 1024:.0f} KB" if n >= 1024 else f"{n} bytes"

def what(name, head):
    """What a file is, from how it starts rather than from what it's called"""
    if head[:4] == b"\x7fELF" and len(head) > 19:
        machine = MACHINES.get(int.from_bytes(head[18:20], "little" if head[5] == 1 else "big"), "another machine")
        return f"{'Android ' if re.search(r'(^|/)lib/(arm|x86|mips)', name) else ''}program, {machine}"
    if head[:2] == b"MZ":
        return "Windows program"
    if head[:2] == b"#!" or SCRIPT.search(name):
        return "script"
    if archive(head):
        return "archive"
    return pathlib.PurePosixPath(name.rsplit(" > ", 1)[-1]).suffix.lstrip(".").lower() or "data"

def archive(head):
    return ("zip" if head[:4] in (b"PK\3\4", b"PK\5\6") else "7z" if head[:6] == b"7z\xbc\xaf\x27\x1c" else "squashfs" if head[:4] == b"hsqs" else
            "gz" if head[:2] == b"\x1f\x8b" else "bz2" if head[:3] == b"BZh" else "xz" if head[:6] == b"\xfd7zXZ\0" else "rar" if head[:4] == b"Rar!" else
            "tar" if head[257:262] == b"ustar" else "zst" if head[:4] == b"\x28\xb5\x2f\xfd" else "lz4" if head[:4] == b"\x04\x22\x4d\x18" else "cab" if head[:4] == b"MSCF" else
            "cpio" if head[:5] == b"07070" else "deb" if head[:21] == b"!<arch>\ndebian-binary" else "iso" if head[32769:32774] == b"CD001" else
            "erofs" if head[1024:1028] == b"\xe2\xe1\xf5\xe0" else "ext" if head[0x438:0x43a] == b"\x53\xef" and head[:1024].count(0) == 1024 else None)


HEAD = 40000  # how much of a file it takes to know all of those
ELF = re.compile(rb"\x7fELF[\x01\x02][\x01\x02]\x01")


def hiding(before, block):
    """A program somewhere inside a file that isn't one"""
    data = before + block
    return any(int.from_bytes(data[m.start() + 18:m.start() + 20], "little") in MACHINES for m in ELF.finditer(data) if len(data) > m.start() + 20)


def zip_at_the_end(tail):
    """unzip reads a zip from its end, so a picture with one stuck to it is a zip as well"""
    i = tail.rfind(b"PK\5\6")
    return i >= 0 and len(tail) >= i + 22 and int.from_bytes(tail[i + 10:i + 12], "little") > 0 and int.from_bytes(tail[i + 20:i + 22], "little") == len(tail) - i - 22


def climbs(name, link=None):
    """Would unpacking this write outside the folder?"""
    bad = lambda t: t.startswith("/") or ".." in t.split("/") or re.match(r"^[A-Za-z]:", t)
    if link is None:
        return bad(name.replace("\\", "/"))
    depth = name.count("/")
    for part in link.split("/"):
        depth += -1 if part == ".." else part not in ("", ".")
        if depth < 0:
            return True
    return link.startswith("/")

def matters(kind):
    return "program" in kind or "a zip in it" in kind or "outside" in kind or kind in ("script", "archive")

class Gunzip(io.RawIOBase):
    """Like gunzip: every part of a .gz, and whatever follows the last one is ignored rather than an error"""

    def __init__(self, f):
        self.f, self.d, self.out, self.left, self.first = f, zlib.decompressobj(31), b"", b"", True

    def readable(self):
        return True

    def readinto(self, b):
        while not self.out:
            data = self.left or self.f.read(1 << 16)
            self.left = b""
            if not data:
                if not self.d.eof and not self.first:
                    raise EOFError("it's cut short")
                return 0
            if self.d.eof:
                if data[:2] != b"\x1f\x8b":
                    return 0
                self.d = zlib.decompressobj(31)
            self.first = False
            self.out = self.d.decompress(data, 1 << 20)
            self.left = self.d.unconsumed_tail or self.d.unused_data
        n = min(len(b), len(self.out))
        b[:n], self.out = self.out[:n], self.out[n:]
        return n


class CantOpen(Exception):
    pass


@contextlib.contextmanager
def unzstd(path, _):
    if not shutil.which("zstd"):
        raise CantOpen("there's no program here to open it")
    with subprocess.Popen(["zstd", "-dcq", str(path)], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as p:
        yield p.stdout
        p.stdout.read()
    if p.returncode:
        raise CantOpen("it's damaged")

def inside(path, kind, work):
    """Yields (name, size, file) of what's in an archive"""
    if kind == "zip":
        try:
            with zipfile.ZipFile(path) as z:
                for i in z.infolist():
                    if not i.is_dir():
                        if i.flag_bits & 1:
                            raise CantOpen("it has a password")
                        if (i.external_attr >> 16) & 0o170000 == 0o120000:
                            to = z.read(i).decode("utf-8", "replace")
                            if climbs(i.filename, to):
                                yield i.filename, 0, f"link to {to}, outside the folder"
                            continue
                        with z.open(i) as f:
                            yield i.filename, i.file_size, f
        except (zipfile.BadZipFile, NotImplementedError, EOFError, OSError, ValueError, RuntimeError, zlib.error) as e:
            raise CantOpen(str(e) or "it's damaged")
    elif kind in ("gz", "bz2", "xz", "tar", "zst"):
        opener = {"zst": unzstd, "gz": lambda p, m: io.BufferedReader(Gunzip(open(p, m)), 1 << 16), "bz2": bz2.open, "xz": lzma.open, "tar": open}[kind]
        try:
            with opener(path, "rb") as f:
                head = f.peek(512)[:512] if hasattr(f, "peek") else f.read(512)
                if head[257:262] == b"ustar":
                    with tarfile.open(fileobj=f, mode="r|") as t:
                        for m in t:
                            if m.isfile():
                                yield m.name, m.size, t.extractfile(m)
                            elif m.issym() and climbs(m.name, m.linkname) or m.islnk() and climbs(m.linkname):
                                yield m.name, 0, f"link to {m.linkname}, outside the folder"
                else:
                    yield re.sub(r"\.(gz|bz2|xz|zst)$", "", pathlib.Path(path).name), None, f
        except (OSError, EOFError, tarfile.TarError, lzma.LZMAError, zlib.error, ValueError) as e:
            raise CantOpen(str(e) or "it's damaged")
    elif kind in ("7z", "squashfs", "cab", "cpio", "deb", "iso", "ext"):
        tool = shutil.which("7zz") or shutil.which("7z") if kind != "squashfs" else shutil.which("unsquashfs")
        if not tool:
            raise CantOpen("there's no program here to open it")
        out = pathlib.Path(tempfile.mkdtemp(dir=work))
        try:
            args = [tool, "x", "-y", "-p", f"-o{out}", str(path)] if kind != "squashfs" else [tool, "-q", "-n", "-no-xattrs", "-f", "-d", str(out / "x"), str(path)]
            if subprocess.run(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=900).returncode:
                raise CantOpen("it's damaged, or has a password")
            root = out if kind != "squashfs" else out / "x"
            for p in sorted(root.rglob("*")):
                if p.is_file() and not p.is_symlink():
                    with open(p, "rb") as f:
                        yield p.relative_to(root).as_posix(), p.stat().st_size, f
        finally:
            shutil.rmtree(out, ignore_errors=True)
    else:
        raise CantOpen("we can't open this kind")

def describe(name, sources, work, depth=0):
    """The lines about one file: [(name, size, kind, fingerprint)]"""
    h, total, head, whole, tail, program = hashlib.sha256(), 0, b"", None, b"", False
    try:
        for s in sources:
            f = open(s, "rb") if isinstance(s, pathlib.Path) else s
            for block in iter(lambda: f.read(1 << 20), b""):
                if not total:
                    head = block[:HEAD]
                    if archive(head) and (len(sources) > 1 or f is s):
                        whole = tempfile.TemporaryFile(dir=work)  # to be opened below, it has to be a file
                if head[:4] != b"\x7fELF" and not archive(head):
                    program, tail = program or hiding(tail[-32:], block), (tail + block)[-66000:]
                total += len(block)
                if total > OPENED:
                    raise CantOpen("it unpacks to more than 4 GB")
                h.update(block)
                if whole:
                    whole.write(block)
            if f is not s:
                f.close()
        rows = lines_about(name, sources, work, depth, size(total), h.hexdigest()[:16], head, whole)
        more = [what for what, there in (("a program in it", program), ("a zip in it", zip_at_the_end(tail))) if there]
        if more:
            rows[0] = (*rows[0][:2], f"{rows[0][2]} with {' and '.join(more)}", rows[0][3])
        if depth and climbs(name.rsplit(" > ", 1)[1]):
            rows[0] = (*rows[0][:2], f"{rows[0][2]}, unpacks outside the folder", rows[0][3])
        return rows
    except (zlib.error, lzma.LZMAError, EOFError, OSError, zipfile.BadZipFile, tarfile.TarError, RuntimeError) as e:
        if depth:  # inside an archive: that one is damaged
            raise CantOpen(str(e) or "it's damaged")
        raise
    finally:
        if whole:
            whole.close()


def lines_about(name, sources, work, depth, how_big, mark, head, whole):
    kind, fmt = what(name, head), archive(head)
    rows = [(name, how_big, kind, mark)]
    if kind != "archive":
        return rows
    if depth > 1:
        return [(name, how_big, "archive in an archive in an archive, NOT LOOKED INTO: that's deep enough", mark)]
    found, count = [], 0
    try:
        with tempfile.NamedTemporaryFile(dir=work, suffix="-" + re.sub(r"[^\w.]", "_", pathlib.PurePosixPath(name).name)) if whole else open(sources[0], "rb") as real:
            if whole:
                whole.seek(0)
                shutil.copyfileobj(whole, real)
                real.flush()
            opened = 0
            for n, _, f in inside(real.name, fmt, work):
                count += 1
                n = re.sub(r"^[\w]{8}-", "", n) if depth == 0 and fmt in ("gz", "bz2", "xz", "zst") and count == 1 and "/" not in n else n
                sub = [(f"{name} > {n}", size(0), f, "-")] if isinstance(f, str) else describe(f"{name} > {n}", [f], work, depth + 1)
                opened += 1
                found.append(sub)
                if opened > 200000:
                    raise CantOpen("it has too many files")
    except CantOpen as e:
        rows[0] = (name, rows[0][1], f"archive, NOT LOOKED INTO: {e}", rows[0][3])
        return rows
    rows[0] = (name, rows[0][1], f"archive of {count} file{'' if count == 1 else 's'}", rows[0][3])
    for sub in found:
        if count <= SHOWN or matters(sub[0][2]) or sub[0][2].startswith("archive"):
            rows += sub
    return rows

def files_text(rest):
    """files.txt for these files"""
    rows = []
    with tempfile.TemporaryDirectory(prefix="core-look-") as work:
        for n, ps in sorted(rest.items()):
            try:
                rows += describe(n, ps, work)
            except CantOpen as e:
                raise Problem(f"{n}: {e}")
    clean = lambda s: re.sub(r"[\x00-\x1f|\x7f-\x9f\u200b-\u200f\u2028-\u202e\u2066-\u2069]", "?", s)
    out, seen = [HEADER], {}
    for name, *more in rows:
        name = clean(name)
        seen[name] = seen.get(name, 0) + 1
        if seen[name] > 1:  # an archive can have two files with one name: both count
            name += f" (number {seen[name]} with this name)"
        out.append("  |  ".join([name, *map(clean, more)]) + "\n")
    return "".join(out)

def read_list(folder):
    """files.txt as {name: (size, kind, fingerprint)}"""
    f = pathlib.Path(folder) / FILES
    rows = [l.split("  |  ") for l in f.read_text("utf-8").split("\n")] if f.is_file() else []
    return {r[0]: tuple(r[1:]) for r in rows if len(r) == 4}

def fetched(u, cache):
    """The lines about what the recipe downloads straight into the port. Listed, so a program in there isn't a surprise either."""
    from . import build
    recipe, rows = u.recipe(), []
    if not (recipe.get("get") or recipe.get("files")):
        return ""
    with tempfile.TemporaryDirectory(prefix="core-get-", dir=cache.parent if cache.parent.is_dir() else None) as t:
        t = pathlib.Path(t)
        for name, g in recipe.get("get", {}).items():
            stage = t / "one"
            packed = build.packed(g["to"])
            build.get_from_repos({"get": {name: {**g, "to": "x"} if packed else g}}, stage, t)
            files = parts(stage / "x") if packed else parts(stage)
            if packed:
                files = {f"{g['to']} > {n}": p for n, p in files.items()}
            lines = files_text(files).splitlines()[1:]
            total = sum(p.stat().st_size for ps in files.values() for p in ps)
            rows.append(f"{g['to']}{'' if packed else '/'}  |  {size(total)}  |  {len(files)} files from {g['git'].split('://')[1].removesuffix('.git')}  |  {g['rev'][:16]}")
            rows += [l for l in lines if len(files) <= SHOWN or matters(l.split("  |  ")[2])]
            shutil.rmtree(stage)
        stage = t / "files"
        build.get_files(recipe, stage, cache)
        if stage.is_dir():
            rows += files_text(parts(stage)).splitlines()[1:]
    return "".join(r + "\n" for r in rows)


def lay_out(u, dest, cache):
    """Writes how whole port u looks in this repo, except source.toml"""
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    here, rest = split(u)
    for n, ps in here.items():
        (dest / n).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ps[0], dest / n)
    listed = (files_text(rest) if rest else HEADER) + fetched(u, cache)
    if listed != HEADER:
        (dest / FILES).write_text(listed, "utf-8")

# --- what changed -----------------------------------------------------------------------------------------------------

def _rules(*rows):
    return [(re.compile(p), why) for p, why in rows]


# Only what runs is looked at, by the rules of its own language: a warning that's usually wrong is one people stop reading
SHELL = _rules(
    (r"(^|[;&|(`]|\bdo|\bthen|\$ESUDO|sudo)\s*(curl|wget|nc|ncat|socat|ftp|scp|ssh|telnet)\s", "goes online"),
    (r"\|\s*(sudo\s+|\$ESUDO\s+)?(ba|da|z)?sh\b(?!\.)|\bbase64\s+(-d|--decode)|\bxxd\s+-r|(^|[;&|]\s*)eval\s", "runs a command that isn't written here"),
    (r"authorized_keys|/etc/(passwd|shadow|sudoers|cron|init|systemd|rc|profile|ld\.so)|\bcrontab\b|systemctl\s+(enable|mask|disable)|(~|\$HOME|\$\{HOME\})/\.(bashrc|profile|bash_profile)", "changes the device itself"),
    (r"\brm\s+(-\w+\s+)*[\"']?(/(\s|$|\*)|/(etc|usr|bin|lib|boot|roms|storage|mnt|home|root|userdata)\b|(~|\$HOME|\$\{HOME\}|\$directory|/\$directory)/?[\"']?(\s|$|\*))", "deletes things outside the port"),
    (r"\bmkfs|\bflash_erase|\bdd\b.*\bof=[\"']?/dev/|>\s*/dev/(mmc|sd[a-z]|block)", "writes to a disk"),
    (r"\b(insmod|modprobe|mount\s+-o\s+\S*remount|setenforce|chattr)\b", "changes the system"))
PYTHON = _rules(
    (r"\b(urllib|requests|http\.client|socket|ftplib|paramiko)\b.*(import|\.(get|post|urlopen|request|connect|socket)\()|^\s*(import|from)\s+(requests|socket|ftplib|paramiko|urllib)", "goes online"),
    (r"\b(exec|eval)\s*\(\s*(compile|base64|zlib|codecs|bytes|requests|urllib)|marshal\.loads|b64decode", "runs code that isn't written here"))
LUA = _rules((r"\bio\.popen\b|\bos\.execute\b", "runs programs"), (r"require\s*\(?\s*[\"'](socket|https?|ssl)", "goes online"))


HIDDEN = re.compile("[\u200b\u200e\u200f\u202a-\u202e\u2066-\u2069]")  # these can make a line look like another one


def language(name, first):
    base = name.split("/")[-1].lower()
    if base.endswith((".sh", ".bash")) or base in ("patchscript", "build.sh") or re.match(r"#!.*\b(ba|da|z|a)?sh\b", first):
        return SHELL
    if base.endswith(".py") or re.match(r"#!.*python", first):
        return PYTHON
    return LUA if base.endswith(".lua") else None


def worth_a_look(old, new):
    """Lines added since `old` that a person should read: [(file, line number, line, why)]"""
    out = []
    here = {p.relative_to(new).as_posix(): p for p in sorted(new.rglob("*")) if p.is_file() and p.relative_to(new).as_posix() not in OURS}
    for n, p in here.items():
        patch = n.endswith(".patch")
        if p.stat().st_size > 2 * 1024 * 1024:
            continue
        try:
            lines = p.read_text("utf-8").splitlines()
            rules = SHELL + PYTHON if patch else language(n, lines[0] if lines else "")
            if not rules:
                continue
            before = set((old / n).read_text("utf-8").splitlines()) if old and (old / n).is_file() else set()
        except UnicodeDecodeError:
            continue
        for i, l in enumerate(lines, 1):
            if l not in before and HIDDEN.search(l):
                out.append((n, i, HIDDEN.sub("?", l).strip()[:120], "has characters you can't see"))
                continue
            if l in before or re.match(r"\s*(#|--)", l) or (patch and not l.startswith("+")):
                continue
            why = next((w for r, w in rules if r.search(l[1:] if patch else l)), None)
            if why:
                out.append((n, i, l.strip()[:120], why))
    return out


def differences(old, new):
    """What a reviewer should know about the list: {added, removed, changed}, each [(name, kind)], what matters first"""
    a, b = read_list(old) if old else {}, read_list(new)
    order = lambda rows: sorted(rows, key=lambda r: (not matters(r[1]) and "NOT LOOKED" not in r[1], " > " in r[0], r[0]))
    return {"added": order((n, b[n][1], b[n][2], b[n][0]) for n in b.keys() - a.keys()), "removed": order((n, a[n][1], a[n][2], a[n][0]) for n in a.keys() - b.keys()),
            "changed": order((n, b[n][1], b[n][2], b[n][0]) for n in a.keys() & b.keys() if a[n][2] != b[n][2])}
