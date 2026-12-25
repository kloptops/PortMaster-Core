"""A port or a runtime: where its files are, what's wrong with them, and whether a change needs a new zip.

In a porter's ports repo, ports/<name>/ is the whole port: the script, the listing, the port's folder, and a recipe if it's compiled.
In this repo it's an entry: everything a person can read, a list of the other files (files.txt), and source.toml, which says where the
whole port is and at which commit. `send` makes the entries, so nobody has to know that. See layout.py."""
import hashlib
import json
import pathlib
import re

from . import details, portinfo, tomli

ROOT = pathlib.Path(__file__).resolve().parents[2]
ARCHES = ("aarch64", "x86_64", "armhf")
IMAGES = re.compile(r"^(screenshot|cover)(\.[a-z0-9]+)?\.(png|jpg)$", re.I)
LISTING = re.compile(r"^(readme\.md|gameinfo\.xml|port\.json|(screenshot|cover)(\.[a-z0-9]+)?\.(png|jpg))$", re.I)
NAME = re.compile(r"^[a-z0-9][a-z0-9._+-]*\Z")
# our own files on a release, and what PortMaster and the devices have beside the ports
TAKEN = re.compile(r"^(images(\.\d+)?|gameinfo|portmaster|ports|records|.*\.(include|squashfs))\Z")
BESIDE = {"portmaster", "images", "videos", "manuals", "autoinstall", "downloads", "gamelist.xml"}
GITS = (".gitattributes", ".gitignore", ".gitmodules")
GITHUB = re.compile(r"^https://github\.com/[\w.-]+/[\w.-]+?(\.git)?\Z", re.A)
SHA1, SHA256 = re.compile(r"^[0-9a-f]{40}\Z"), re.compile(r"^[0-9a-f]{64}\Z")
CLEAN_SINCE = "2024-01-26"  # ports added after this day have to follow every rule. PortMaster-New got strict about names that day
RECIPE = ("build.sh", "build.toml", "patches")


class Problem(Exception):
    """Something to tell the person, in words they can act on."""


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def file_hash(*paths, kind="sha256"):
    """Of a file, or of several as if they were one"""
    h = hashlib.new(kind)
    for path in paths:
        with open(path, "rb") as f:
            for block in iter(lambda: f.read(1 << 20), b""):
                h.update(block)
    return h.hexdigest()


def awkward(names):
    """Names that go wrong on an SD card, which is what Windows would make of them: [(name, what's wrong)]"""
    out, seen = [], {}
    for n in sorted(names):
        if re.search(r'[<>:"|?*\\\x00-\x1f\x7f-\x9f\u200b-\u200f\u2028-\u202e\u2066-\u2069]|[. ](/|\Z)', n):
            out.append((n, "has a name SD cards can't have"))
        for i in range(1, n.count("/") + 2):  # folders too: Data/ and data/ become one
            part = "/".join(n.split("/")[:i])
            if seen.setdefault(part.lower(), part) != part:
                out.append((n, f"and {seen[part.lower()]} are the same file or folder on an SD card"))
                break
    return out


class Unit:
    def __init__(self, kind, name, root=ROOT):
        self.kind, self.name, self.root = kind, name, pathlib.Path(root).resolve()
        self.path = self.root / kind / name
        self.id = f"{kind}/{name}"

    def __repr__(self):
        return self.id

    @property
    def exists(self):
        return self.path.is_dir()

    def files(self):
        """Everything in it. Dotfiles beside the port's folder are git's; inside it they're the port's, like a .gitkeep that keeps a folder."""
        junk = lambda p: p.name == ".DS_Store" or p.name.startswith("._") or p.relative_to(self.path).parts[0].startswith(".")
        found = [p for p in self.path.rglob("*") if (p.is_file() or p.is_symlink()) and not junk(p)]
        split = {str(p)[:-9] for p in found if p.name.endswith(".part.001")}  # their parts are what git has: see build.big_files
        return sorted(p for p in found if str(p) not in split)

    def toml(self, name):
        f = self.path / name
        if not f.is_file():
            return {}
        try:
            return tomli.loads(f.read_text("utf-8"))
        except (tomli.TOMLDecodeError, UnicodeDecodeError) as e:
            raise Problem(f"{self.id}/{name} can't be read: {e}")

    def source(self):
        """Where the whole port is: {repo, commit} or {zip, sha256}, and its owners. Empty in a ports repo."""
        return self.toml("source.toml")

    def pin(self):
        return {k: v for k, v in self.source().items() if k not in ("owners", "was", "sent", "porter")}

    def origin(self):
        """Whose it is: the porter's repo or zip, also when the files come from our own copy (data.py)"""
        s = self.source()
        return s.get("porter") or s.get("repo") or s.get("zip") or ""

    def identity(self):
        """The pin as it counts for the build hash. A repo that was rescued (see backup.py) has the same commit at a new address, with the
        old one in `was`: still the same port, so nobody is told to update."""
        s = self.source()
        if s.get("tree"):  # the folder's own fingerprint: the same port, in whichever repo it is
            return {"tree": s["tree"]}
        return {**self.pin(), **({"repo": s["was"]} if s.get("was") else {})}

    def recipe(self):
        return self.toml("build.toml")

    @property
    def compiled(self):
        return (self.path / "build.sh").is_file()

    def recipe_hash(self):
        """What's compiled and how. The same recipe makes the same programs, so they needn't be compiled again for a fix in the script."""
        if not self.compiled:
            return None
        r = {k: v for k, v in self.recipe().items() if k in ("glibc", "packages", "tools", "source", "online", "native", "compiler")}
        files = {self.rel(p): file_hash(p) for p in self.files() if self.rel(p).split("/")[0] in ("build.sh", "patches")}
        return sha256(json.dumps([r, self.arches(), files], sort_keys=True).encode())

    def rel(self, p):
        return p.relative_to(self.path).as_posix()


class Port(Unit):
    def outputs(self):
        """The files a build of this makes; the first is the one its record is under"""
        return [f"{self.name}.zip"]

    def __init__(self, name, root=ROOT):
        super().__init__("ports", name, root)

    def info(self):
        f = self.path / "port.json"
        if not f.is_file():
            raise Problem(f"{self.id} has no port.json")
        try:
            raw = json.loads(f.read_text("utf-8"))
        except (ValueError, UnicodeDecodeError) as e:
            raise Problem(f"{self.id}/port.json isn't valid JSON: {e}")
        portinfo.MESSAGES.clear()
        info = portinfo.port_info_load(raw, self.name)
        if not info or not isinstance(info.get("items"), list) or not isinstance(info["attr"].get("title"), str):
            raise Problem(f"{self.id}/port.json is missing its name, items or title")
        images = {"screenshot": None, "covers": [], "thumbnail": None, "video": None}
        for p in sorted(self.path.iterdir()):
            m = IMAGES.match(p.name)
            if m and m[1].lower() == "screenshot":
                images["screenshot"] = p.name
            elif m:
                images["covers"].append(p.name)
        info["attr"]["image"] = images
        info["name"] = f"{self.name}.zip"
        return info

    def dirs(self, info=None):
        return [i.rstrip("/") for i in (info or self.info())["items"] if not i.lower().endswith(".sh")]

    def arches(self):
        return [x for x in ARCHES if x in (self.info()["attr"].get("arch") or [])]

    def build_inputs(self):
        """Everything that changes how the port installs or runs: {name: hash}. The rest is only the listing."""
        info = self.info()
        keep = {k: info[k] for k in ("name", "items", "items_opt")}
        keep["items"] = sorted(i.rstrip("/") for i in keep["items"])
        keep["items_opt"] = sorted(keep["items_opt"] or [])
        keep.update({k: info["attr"].get(k) or [] for k in ("runtime", "arch", "reqs")})
        inputs = {"port.json": sha256(json.dumps(keep, sort_keys=True).encode()), "source": self.identity(), "build.toml": self.recipe()}
        for p in self.files():
            r = self.rel(p)
            if r not in ("source.toml", "build.toml", "files.txt") and not LISTING.match(r):
                inputs[r] = file_hash(p)
        return inputs

    def build_hash(self):
        return sha256(json.dumps(self.build_inputs(), sort_keys=True).encode())


class Runtime(Unit):
    """runtimes/<name>/: runtime.json, and a recipe (or source.toml here). With neither it's legacy: its file stays where it was released. Makes <name>.squashfs for its default architecture and <name>.<arch>.squashfs for others."""

    def __init__(self, name, root=ROOT):
        super().__init__("runtimes", name, root)

    def info(self):
        try:
            info = json.loads((self.path / "runtime.json").read_text("utf-8"))
            info = {"name": str(info["name"]), "default": info["default"], "arch": list(info["arch"]), "files": dict(info.get("files", {}))}
            if not set(info["arch"]) <= set(ARCHES) or not all(re.match(r"^\w[\w.+-]*\.squashfs\Z", str(f), re.A) for f in info["files"].values()):
                raise ValueError(f"the machines are {', '.join(ARCHES)}, and files end in .squashfs")
            return info
        except (OSError, ValueError, KeyError, TypeError) as e:
            raise Problem(f"{self.id}/runtime.json needs a name, a default and an arch list ({e})")

    def arches(self):
        return self.info()["arch"]

    def outputs(self):
        i = self.info()
        return [self.file_name(a) for a in sorted(i["arch"], key=lambda a: a != i["default"])]

    def file_name(self, arch):
        """files in runtime.json: only for old runtimes that were named differently"""
        i = self.info()
        return i["files"].get(arch) or (f"{self.name}.squashfs" if arch == i["default"] else f"{self.name}.{arch}.squashfs")

    def build_hash(self):
        i = self.info()
        inputs = {"runtime.json": [i["default"], i["arch"]], "source": self.identity(), "build.toml": self.recipe()}
        inputs.update({self.rel(p): file_hash(p) for p in self.files() if self.rel(p) not in ("runtime.json", "source.toml", "build.toml", "files.txt", "README.md")})
        return sha256(json.dumps(inputs, sort_keys=True).encode())


class Include(Runtime):
    """includes/<name>-<version>/: something many ports carry a copy of, like gmloader. Built once; a port that says
    include = ["<name>-<version>"] in its build.toml gets its files. A version never changes: ports were tested with it."""

    def __init__(self, name, root=ROOT):
        Unit.__init__(self, "includes", name, root)

    def info(self):
        try:
            info = json.loads((self.path / "include.json").read_text("utf-8"))
            if not info["arch"] or not set(info["arch"]) <= set(ARCHES):
                raise ValueError(f"the machines are {', '.join(ARCHES)}")
            return {"name": str(info["name"]), "arch": list(info["arch"])}
        except (OSError, ValueError, KeyError, TypeError) as e:
            raise Problem(f"{self.id}/include.json needs a name and an arch list ({e})")

    def outputs(self):
        return [f"{self.name}.include.zip"]

    def build_hash(self):
        inputs = {"include.json": self.info()["arch"], "source": self.identity(), "build.toml": self.recipe()}
        inputs.update({self.rel(p): file_hash(p) for p in self.files() if self.rel(p) not in ("include.json", "source.toml", "build.toml", "files.txt", "README.md")})
        return sha256(json.dumps(inputs, sort_keys=True).encode())


KINDS = {"ports": Port, "runtimes": Runtime, "includes": Include}


def unit(text, root=ROOT):
    """'fallout1', 'ports/fallout1' or 'runtimes/gemrb_0.9.5'"""
    kind, _, name = text.strip("/").rpartition("/")
    if not NAME.match(name):
        raise Problem(f"'{name}' can't be a port's name: small letters, digits, dots, dashes and underscores only")
    if not kind:
        kind = next((k for k in KINDS if (pathlib.Path(root) / k / name).is_dir()), "ports")
    if kind not in KINDS:
        raise Problem(f"there's no {kind}/ here: only {', '.join(KINDS)}")
    return KINDS[kind](name, root)


def every(root=ROOT):
    for kind, cls in KINDS.items():
        d = pathlib.Path(root) / kind
        for p in sorted(d.iterdir() if d.is_dir() else []):
            if p.is_dir() and NAME.match(p.name):
                yield cls(p.name, root)


def recipe_problems(u, bad):
    try:
        folders = tuple(f"{d}/" for d in u.dirs()) if u.kind == "ports" else ()
    except Problem:
        folders = None  # port.json is wrong, and that's said elsewhere
    outside = lambda to: folders is not None and (not str(to).startswith(folders) or ".." in str(to).split("/"))
    try:
        r = u.recipe()
    except Problem as e:
        return bad("build.toml", str(e), "Check the quotes and brackets on that line.")
    known = {"glibc", "packages", "tools", "files", "get", "source", "include", "online", "native", "compiler"}
    for k in set(r) - known:
        bad("build.toml", f"has '{k}', which means nothing here", f"Use only: {', '.join(sorted(known))}.")
    for i in r.get("include", []):
        if not NAME.match(str(i)):
            bad("build.toml", f"include {i!r} isn't a name", 'Like include = ["gmloadernext-2026.06.26"].')
    for name, f in r.get("files", {}).items():
        if not isinstance(f, dict) or not str(f.get("url")).startswith("https://") or not SHA256.match(str(f.get("sha256"))):
            bad("build.toml", f'[files] "{name}" needs a url and a sha256', "Copy the checksum from the release page.")
        if outside(name):
            bad("build.toml", f'[files] "{name}" points outside the port', "Start it with the port's folder.")
    for name, g in r.get("get", {}).items():
        if not (isinstance(g, dict) and str(g.get("git")).startswith("https://") and SHA1.match(str(g.get("rev"))) and g.get("to")) or set(g) - {"git", "rev", "folder", "to"}:
            bad("build.toml", f"[get.{name}] needs git, rev (the full 40 letters and digits) and to", 'And folder = "...", if you only want part of it.')
        elif outside(g["to"].rstrip("/") + "/x") or ".." in str(g.get("folder", "")).split("/") or str(g.get("folder", "")).startswith("/"):
            bad("build.toml", f"[get.{name}] points outside", "Start `to` with the port's folder.")
    for name, s in r.get("source", {}).items():
        if not NAME.match(name.lower()):
            bad("build.toml", f"[source.{name}] isn't a simple name", "Use letters, digits and dashes.")
        git = isinstance(s, dict) and str(s.get("git")).startswith("https://") and SHA1.match(str(s.get("rev")))
        url = isinstance(s, dict) and str(s.get("url")).startswith("https://") and SHA256.match(str(s.get("sha256")))
        if not git and not url:
            bad("build.toml", f"[source.{name}] isn't pinned", "It needs git and rev (the full 40 letters and digits, not a branch), or url and sha256.")
    for p in [*r.get("packages", []), *r.get("tools", [])]:
        if not re.match(r"^[a-z0-9][a-z0-9.+-]+\Z", str(p)):
            bad("build.toml", f"{p!r} isn't a package name", "Names are like libfreetype-dev.")
    if "online" in r and not (isinstance(r["online"], str) and len(r["online"]) > 5):
        bad("build.toml", "`online` has to say why", 'Like online = "cargo gets the crates in Cargo.lock". Leave it out if you can: then nothing can be downloaded while it compiles.')
    if r.get("compiler", "gcc") not in ("gcc", "clang"):
        bad("build.toml", f"compiler {r['compiler']!r} isn't one we have", '"clang", or leave it out for GCC 13.')
    if r.get("native") not in (None, True, False):
        bad("build.toml", "`native` is true or left out", "native = true")
    if u.compiled and u.kind == "ports":
        try:
            if r.get("native") and "armhf" in u.arches():
                bad("build.toml", "32-bit can't be compiled with `native`", "Leave `native` out: Boatyard cross-compiles for armhf.")
            if not u.arches():
                bad("port.json", "doesn't say which machines to compile for", 'Add them to arch, like "arch": ["aarch64"].')
        except Problem:
            pass
    if u.compiled and not r.get("source"):
        bad("build.toml", "there's a build.sh but no [source.*] to build", "Add what it compiles.")
    if str(r.get("glibc", "2.35")) not in ("2.31", "2.35"):
        bad("build.toml", f"glibc {r['glibc']} isn't one we can build for", 'Use "2.35", or "2.31" for older firmware too.')


def source_problems(u, bad):
    try:
        s = u.pin()
    except Problem as e:
        return bad("source.toml", str(e), "Send the port again: that writes this file.")
    repo = GITHUB.match(str(s.get("repo"))) and SHA1.match(str(s.get("commit"))) and set(s) - {"tree"} == {"repo", "commit"}
    zipped = str(s.get("zip")).startswith("https://github.com/") and SHA256.match(str(s.get("sha256"))) and set(s) - {"tree"} == {"zip", "sha256"}
    if not repo and not zipped or not SHA1.match(str(s.get("tree", "a" * 40))):
        bad("source.toml", "doesn't say where the port is", "Send the port again: that writes this file.")


def problems(u, core=None, entry=False, names=None):
    """What's wrong with a unit's files, without running or downloading anything: [(level, file, message, fix)]
    core: this repo's root, to look for names that are taken. entry: it's an entry in this repo, not a whole port.

    Rules get stricter, and old ports were made before some of them. So in a port from before CLEAN_SINCE, what was wrong already is only a
    note. Newer ones have to follow every rule. names: names_taken(core), if you're asking about lots of ports."""
    out, old = everything_wrong(u, core, entry, names), before_the_rules(u)
    if out and old:
        before = {(f, m) for _, f, m, _ in everything_wrong(old, ROOT, True, names)}
        out = [("INFO", f, m, f"{BEFORE} {fix}") if (f, m) in before else (level, f, m, fix) for level, f, m, fix in out]
    return out


BEFORE = "It was like this already, so it doesn't hold anything up."


def before_the_rules(u):
    """The port as PortMaster has it, if it's from before CLEAN_SINCE"""
    old = type(u)(u.name, ROOT)
    f = ROOT / "tools/legacy-records.json"
    if not old.exists or old.path == u.path or not f.is_file():
        return None
    added = json.loads(f.read_text("utf-8")).get(f"{u.name}.zip", {}).get("date_added", "9")
    return old if added <= CLEAN_SINCE else None


def names_taken(core):
    """Every port's script and folder: {name in small letters: port}"""
    out = {}
    for u in every(core):
        if u.kind == "ports":
            try:
                out.update({i.rstrip("/").lower(): u.name for i in u.info()["items"] if out.setdefault(i.rstrip("/").lower(), u.name) == u.name})
            except Problem:
                continue
    return out


def wrong_parts(files):
    """[(file, what's wrong, what to do)] with files split into .part.001, .002... Every tool that splits makes all parts the same size and
    the last one smaller. So one that's forgotten shows, and so does one that's left from an older version, and neither ends up in a zip."""
    split, out = {}, []
    for name, size in files.items():
        if m := re.fullmatch(r"(.+)\.part\.(\d{3})", name):
            split.setdefault(m[1], {})[int(m[2])] = size
        elif m := re.fullmatch(r"(.+\.part)(?:\.(\d{3}))?(?: ?\(\d+\)|-\d+)(?:\.(\d{3}))?", name):
            if n := m[2] or m[3]:
                out.append((name, "got another name when it was saved", f"It has to be {m[1].split('/')[-1]}.{n}: delete this one, and upload it with that name."))
    for name, parts in sorted(split.items()):
        last, first = max(parts), parts.get(1)
        missing = [n for n in range(1, last) if n not in parts]
        short = [n for n in range(2, last) if parts.get(n, first) != first]
        if missing:
            out.append((f"{name}.part.{missing[0]:03d}", "isn't there" + (f", and neither are {len(missing) - 1} other parts" if len(missing) > 1 else ""), "Upload the missing parts."))
        elif short or parts[last] > first:
            out.append((name, "has parts that don't belong together, probably some from an older version", "Delete all its parts, and upload the new ones."))
        elif parts[last] == first:
            out.append((f"{name}.part.{last + 1:03d}", "isn't there: the end of the file is missing", "Upload the rest of the parts."))
    return out


def everything_wrong(u, core, entry, names=None):
    out = []
    bad = lambda file, message, fix, level="ERROR": out.append((level, file, message, fix))
    files = u.files()
    for p in files:
        if p.is_symlink():
            bad(u.rel(p), "is a link, and links don't survive SD cards", "Put the real file there.")
        elif p.stat().st_size < 1024 and p.read_bytes().startswith(b"version https://git-lfs"):
            bad(u.rel(p), "is stored with Git LFS, so only a note about it is in the repo", "Attach the file to a release and list it under [files] in build.toml.")
        elif not entry and p.stat().st_size > 95 * 1024 * 1024 and not re.search(r"\.part\.\d{3}$", p.name):
            bad(u.rel(p), f"is {p.stat().st_size / 1048576:.0f} MB, and GitHub refuses files over 100 MB", "./port share splits it into parts. Without ./port: attach it to a release and list it under [files] in build.toml.")
    for n, why in awkward(u.rel(p) for p in files):
        bad(n, why, "Rename it.")
    for n, why, fix in wrong_parts({u.rel(p): p.stat().st_size for p in files if ".part" in p.name and not p.is_symlink()}):
        bad(n, why, fix)
    if entry:
        source_problems(u, bad)
        for p in files:
            if not p.is_symlink() and "/" in u.rel(p) and p.stat().st_size > 1024 * 1024 and u.rel(p).split("/")[0] not in RECIPE:
                bad(u.rel(p), "belongs in a ports repo, not here", "Put the whole port in your own ports repo and send it. That fills in this folder for you.")
    recipe_problems(u, bad)
    if u.kind == "runtimes":
        try:
            i = u.info()
            if i["default"] not in i["arch"]:
                bad("runtime.json", "the default isn't in the arch list", "Add it.")
            for theirs in every(core or u.root):
                if theirs.kind != "runtimes" or theirs.name == u.name:
                    continue
                try:
                    taken = set(theirs.outputs())
                except Problem:
                    continue
                if taken & set(u.outputs()):
                    bad("runtime.json", f"makes a file that belongs to {theirs.name}", "Leave `files` out: then they're named after this runtime.")
        except Problem as e:
            bad("runtime.json", str(e), "See another runtime.")
        if not entry and not u.compiled:
            bad("build.sh", "is missing", "A runtime needs a recipe: build.toml and build.sh.")
        return out
    if u.kind == "includes":
        try:
            u.info()
        except Problem as e:
            bad("include.json", str(e), "See another include.")
        if not re.search(r"-\d", u.name):
            bad("include.json", "its folder has no version in its name", "Name it like gmloadernext-2026.06.26: ports say exactly which one they want.")
        if not entry and not u.compiled:
            bad("build.sh", "is missing", "An include needs a recipe: build.toml and build.sh.")
        for there in (Include(u.name, core or ROOT), Include(u.name, ROOT)):
            if there.exists and there.path != u.path and there.pin() and u.pin() and there.build_hash() != u.build_hash():
                bad("source.toml", "changes a version that ports already use", "Make a new version beside it: ports were tested with this one.")
                break
        return out

    try:
        info = u.info()
    except Problem as e:
        bad("port.json", str(e), "Make it with https://portmaster.games/tools/json-generator/")
        return out
    notes = [m for level in ("errors", "warnings") for m in portinfo.MESSAGES.get(u.name, {}).get(level, [])]
    raw = json.loads((u.path / "port.json").read_text("utf-8"))
    details.port_json(raw, bad)
    if raw.get("name") != f"{u.name}.zip":
        bad("port.json", f"its name is {raw.get('name')!r}, but the folder is {u.name}", f'"name": "{u.name}.zip"')
    if TAKEN.match(u.name):
        bad("port.json", f"{u.name} is a name PortMaster uses itself", "Use another one.")
    for i in [*info["items"], *(info["items_opt"] or [])]:
        n = i.rstrip("/")
        if "/" in n or n.startswith(".") or n.lower() in BESIDE:
            bad("port.json", f"items has {i!r}, which isn't the port's own", "Only the port's script and its folder go there.")
    taken = names_taken(core or u.root) if names is None else names
    names = {p.name for p in u.path.iterdir()}
    dirs, scripts = u.dirs(info), [i for i in info["items"] if i.lower().endswith(".sh")]
    for s in scripts:
        if s not in names:
            bad("port.json", f"lists {s!r}, which isn't here", "Fix the name in items, or add the script.")
    if not scripts:
        bad("port.json", "lists no launch script", "Add it to items.")
    if not dirs:
        bad("port.json", "lists no folder", "Add the port's folder to items.")
    elif dirs != [u.name]:  # since January 2024
        bad("port.json", f"its folder is {' and '.join(dirs)}, not {u.name}", "One folder, with the same name as the port. Then the zip, the folder and the port are easy to find.")
    if "gameinfo.xml" in names:
        main = u.path / (dirs[0] if dirs else u.name)
        details.gameinfo(u.path / "gameinfo.xml", sorted(n for n in names if n.lower().endswith(".sh") and n not in RECIPE), dirs, names | {p.relative_to(main).as_posix() for p in files if main in p.parents}, bad)
    for need, fix in (("README.md", "Add one: what the player needs, and the controls."), ("gameinfo.xml", "Copy one from another port and change the text.")):
        if need not in names:
            bad(need, "is missing", fix)
    if not info["attr"]["image"]["screenshot"]:
        bad("screenshot.jpg", "is missing", "Add a 640x480 picture of the game being played.")
    for n in sorted(names):
        if IMAGES.match(n) and (u.path / n).is_file() and not (u.path / n).read_bytes()[:8].startswith((b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff")):
            bad(n, "isn't a PNG or JPEG picture, whatever its name says", "Save it again as one.")
    for n in sorted(names):
        p = u.path / n
        if p.is_file() and not (LISTING.match(n) or n in scripts or n in RECIPE or n in ("source.toml", "files.txt") or n.startswith(".")):
            bad(n, "doesn't belong beside the port's folder", f"Move it into {dirs[0] if dirs else u.name}/, or delete it.")
        if p.is_dir() and n not in dirs and n not in RECIPE:
            bad(n + "/", "isn't in port.json's items, so it would never be installed", "Add it to items, or move it into the port's folder.")
    for n in sorted(names):
        p = u.path / n
        if p.is_file() and not entry and p.suffix in (".json", ".md", ".xml", ".sh") and "FILL THIS IN" in p.read_text("utf-8", "replace"):
            bad(n, "still has a FILL THIS IN in it", "Fill it in, and take those words out.")
    # Names nobody else may use: two ports with one script or folder overwrite each other on the device
    for i in info["items"]:
        if taken.get(i.rstrip("/").lower(), u.name) != u.name:
            bad("port.json", f"{i!r} already belongs to {taken[i.rstrip('/').lower()]}", "Use another name.")
    for m in notes:
        bad("port.json", m, "Make it with https://portmaster.games/tools/json-generator/", "WARN")
    return out
