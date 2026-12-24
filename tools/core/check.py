"""Checks a port the way a reviewer would: our own layout rules, then PortMaster's pmcheck. Nothing from the port is run."""
import collections
import json
import os
import pathlib
import re
import shutil
import subprocess
import tempfile

from .build import fresh, safe_zip, whole
from . import layout
from .unit import before_the_rules, BEFORE, LISTING, RECIPE, ROOT, Problem, problems

# pmcheck looks at a finished port. Before it's compiled, these only say that the programs aren't there yet
NOT_YET = ("files.missing", "sh.missing", "port.json.arch", "port.json.min_glibc", "elf.", "files.no-binary")


def pmcheck_command():
    return os.environ.get("PMCHECK") or shutil.which("pmcheck")


def pmcheck(u, zipped=None):
    """pmcheck's findings on a whole port, or on its finished zip"""
    cmd = pmcheck_command()
    if not cmd:
        return []
    with tempfile.TemporaryDirectory(prefix="core-check-") as t:
        folder = fresh(pathlib.Path(t) / u.name)
        dirs = u.dirs()
        if zipped:
            z, files = safe_zip(zipped)
            for n, i in files.items():
                (folder / n).parent.mkdir(parents=True, exist_ok=True)
                (folder / n).write_bytes(z.read(i))
            for p in (folder / dirs[0]).iterdir():  # the listing is beside the script here; a second copy would be reported
                if p.is_file() and LISTING.match(p.name):
                    p.unlink()
        for p in u.path.iterdir():
            if p.is_file() and p.name not in (*RECIPE, *layout.OURS) and not p.name.startswith("."):
                shutil.copyfile(p, folder / p.name)
            elif p.is_dir() and p.name in dirs and not zipped:
                shutil.copytree(p, folder / p.name)
        done = subprocess.run([cmd, str(folder), "--pr", "--format", "json"], capture_output=True, text=True, env={k: v for k, v in os.environ.items() if "TOKEN" not in k})
        try:
            found = json.loads(done.stdout)["findings"]
        except (ValueError, KeyError):
            return [{"level": "WARN", "file": "", "line": 0, "message": "pmcheck didn't finish: " + (done.stderr or done.stdout)[-300:], "fix": "", "rule": "pmcheck"}]
    out = []
    for f in found:
        rule = f.get("rule", "")
        if rule == "port.json.runtime" and "not in PortMaster's runtime catalog" in f["message"]:
            continue  # it has its own, older list; check() below looks at the one here
        if not zipped and u.compiled and rule.startswith(NOT_YET):
            continue
        out.append({"level": f["severity"], "file": f.get("file", ""), "line": f.get("line", 0), "message": f["message"], "fix": f.get("fix", ""), "rule": rule, "listing": f.get("listing", [])})
    return out


def check(u, core, entry=False, zipped=None):
    """(all findings on a unit, worst first; the whole port, if it could be fetched)
    core: this repo's root. entry: u is an entry in this repo; otherwise it's a whole port in a ports repo."""
    all_of_it = None if entry else u
    row = lambda p: {"level": p[0], "file": p[1], "line": 0, "message": p[2], "fix": p[3], "rule": "layout"}
    try:
        found = [row(p) for p in problems(u, core, entry)]
        if entry and not any(f["level"] == "ERROR" for f in found) and u.pin():
            all_of_it = whole(u, u.root / ".work/whole" / u.id)
            found += [f for f in map(row, problems(all_of_it, core)) if f not in found]
            # the list is what people review, so it has to be the truth
            with tempfile.TemporaryDirectory(prefix="core-list-") as t:
                theirs = whole(u, pathlib.Path(t) / "theirs", u.root / ".work/cache", ours=False)
                layout.lay_out(theirs, pathlib.Path(t) / "laid", u.root / ".work/cache")
                old = type(u)(u.name, ROOT)  # a list from before we learned to look deeper isn't this pull request's doing
                same = old.exists and old.path != u.path and old.pin() == u.pin() and layout.read_list(old.path) == layout.read_list(u.path)
                if not same and layout.read_list(u.path) != layout.read_list(pathlib.Path(t) / "laid"):
                    found.append({"level": "ERROR", "file": layout.FILES, "line": 0, "message": "isn't what's really in the port", "fix": "Send the port again: the bot writes this list.", "rule": "layout"})
            for n, (_, kind, _) in layout.read_list(u.path).items():
                if "NOT LOOKED INTO" in kind:
                    found.append({"level": "WARN", "file": layout.FILES, "line": 0, "message": f"nobody can see what's in {n}: {kind.split(': ', 1)[1]}", "fix": "Use an ordinary zip, or put the files in the port's folder.", "rule": "layout"})
        if u.kind == "ports" and not any(f["level"] == "ERROR" for f in found):
            missing = [r for r in u.info()["attr"]["runtime"] or [] if not known_runtime(r, u, core)]
            found += [{"level": "ERROR", "file": "port.json", "line": 0, "message": f"needs the runtime {r}, which PortMaster doesn't have yet", "fix": "Send the runtime first. When it's in, comment /update on the port's pull request.", "rule": "runtime"} for r in missing]
            found += excused(pmcheck(all_of_it, zipped), u)
    except Problem as e:
        found = [{"level": "ERROR", "file": "", "line": 0, "message": str(e), "fix": "", "rule": "layout"}]
    return sorted(found, key=lambda f: ("ERROR", "WARN", "INFO").index(f["level"])), all_of_it


def excused(found, u):
    """What pmcheck already had to say about the version we have, if it's an old one, is only a note now: see problems()"""
    old = before_the_rules(u)
    if not old or not any(f["level"] != "INFO" for f in found):
        return found
    key = lambda f: (f["rule"], f["file"], re.sub(r"\d+", "0", f["message"]))
    try:
        before = collections.Counter(map(key, pmcheck(whole(old, u.root / ".work/before" / u.id, u.root / ".work/cache"))))
    except Problem:
        return found
    for f in found:
        if before[key(f)]:
            before[key(f)] -= 1
            if f["level"] != "INFO":
                f.update(level="INFO", fix=f"{BEFORE} {f['fix']}".strip())
    return found


def known_runtime(name, u, core):
    name = name[:-9] if name.endswith(".squashfs") else name
    return any((pathlib.Path(root) / "runtimes" / name).is_dir() for root in (u.root, core, ROOT)) or name in (ROOT / "tools" / "portmaster-runtimes.txt").read_text().split()


def words(found):
    e, w = (sum(f["level"] == x for f in found) for x in ("ERROR", "WARN"))
    s = lambda n, what: f"{n} {what}{'' if n == 1 else 's'}"
    return "nothing to fix" if not e and not w else s(e, "error") + (f" and {s(w, 'warning')}" if w else "") if e else s(w, "warning")
