"""Brings a port, runtime or include into this repo, from a porter's ports repo or from a finished zip.

The bot lays it out (layout.py): what a person can read is copied here, the rest is listed. If somebody here changed one of those files
since it was last sent (a reviewer's fix), that's kept: it's a three-way merge between what was sent last time, what's here now, and
what's new."""
import json
import os
import pathlib
import shutil
import subprocess
import tempfile

from . import layout
from .build import Unreadable, fetch_pin, fresh, git_env, run
from .unit import Problem


def source_text(pin, owners, was=None, sent=None, porter=None):
    out = "# Written when the port is sent. The whole port is there, at that commit. This folder has what a person can read of it.\n"
    if owners:
        out += f"owners = {json.dumps(list(owners))}\n"
    more = {**({"was": was} if was else {}), **({"sent": sent} if sent else {}), **({"porter": porter} if porter else {})}
    return out + "".join(f"{k} = {json.dumps(v)}\n" for k, v in {**pin, **more}.items())


def merge(base, ours, theirs, result):
    """Folders in, folder out. Returns the files both sides changed in the same place: theirs was used."""
    fresh(result)

    def git(*a, ok=(0,)):
        done = subprocess.run(["git", "-C", str(result), "-c", "user.name=core", "-c", "user.email=core@localhost", "-c", "commit.gpgsign=false", "-c", "core.quotepath=off", *a],
                              capture_output=True, text=True, env={**os.environ, **git_env()})
        if done.returncode not in ok:
            raise Problem(f"git {a[0]}: {done.stderr.strip()}")
        return done.stdout

    def commit(folder, name):
        for p in result.iterdir():
            if p.name != ".git":
                shutil.rmtree(p) if p.is_dir() else p.unlink()
        if folder.is_dir():
            shutil.copytree(folder, result, dirs_exist_ok=True)
        git("add", "-A", "-f")
        git("commit", "-qm", name, "--allow-empty")

    git("init", "-q", "-b", "base")
    (result / ".git/info").mkdir(exist_ok=True)
    (result / ".git/info/attributes").write_text("* -text\n")
    commit(base, "base")
    git("checkout", "-qb", "theirs")
    commit(theirs, "theirs")
    git("checkout", "-qb", "ours", "base")
    commit(ours, "ours")
    git("merge", "-q", "--no-edit", "theirs", ok=(0, 1))
    clash = git("diff", "--name-only", "--diff-filter=U").splitlines()
    for n in clash:
        if (theirs / n).exists():
            shutil.copyfile(theirs / n, result / n)
        else:
            (result / n).unlink(missing_ok=True)
    shutil.rmtree(result / ".git")
    return clash


def bring_in(root, pin, kind="ports", name=None, owners=()):
    """Makes or updates the entry <root>/<kind>/<name>/. Returns (unit, files both sides changed, notes for the reviewer).
    owners: who sends it."""
    with tempfile.TemporaryDirectory(prefix="core-send-") as t:
        t = pathlib.Path(t)
        cache = t / "cache"
        new = fetch_pin(pin, kind, name, t / "new", cache)
        if "repo" in pin:
            pin = {**pin, "tree": run("git", "-C", t / "new", "rev-parse", f"{pin['commit']}:{new.id}", quiet=True, env=git_env()).strip()}
        else:  # what the folder will be in our own copy, so that's known to be the same port
            from . import data
            pin = {**pin, "tree": data.snapshot(data.Work(t / "tree", None), new.path)}
        u = type(new)(new.name, root)
        if new.kind == "ports":
            new.info()  # says what's wrong with port.json now rather than later
        layout.lay_out(new, t / "theirs", cache)
        fresh(t / "base")
        was, old_pin, sent, notes, porter, before = {}, {}, None, [], None, ""
        if u.exists:
            was, old_pin, before = u.source(), u.pin(), u.origin()
            # what was sent last time isn't always what's pinned: see below
            last = {"repo": u.origin(), "commit": was["sent"]} if was.get("sent") else old_pin
            shutil.copytree(u.path, t / "ours")
            try:
                try:
                    if last:
                        layout.lay_out(fetch_pin(last, u.kind, u.name, t / "old", cache), t / "base", cache)
                except Unreadable:
                    if last is old_pin or not was.get("porter"):
                        raise
                    layout.lay_out(fetch_pin(old_pin, u.kind, u.name, t / "old", cache), t / "base", cache)  # we have our own copy
            except Unreadable:  # the old repo is gone. What's here is then the best "before" there is
                shutil.copytree(u.path, t / "base", dirs_exist_ok=True)
                notes.append("The version PortMaster has came from a repo that's gone, so fixes the crew made to it since can't be told apart and may be undone here. "
                             "Everything that changes is in \"Files changed\".")
        (t / "ours").mkdir(exist_ok=True)
        listed = (t / "theirs" / layout.FILES)
        listed = listed.read_text("utf-8") if listed.is_file() else ""
        if u.exists and old_pin and "repo" in pin and u.origin() == pin["repo"] and layout.read_list(t / "base") == layout.read_list(t / "theirs"):
            # Only readable files changed, and those are here: the port stays pinned where it is, so a new text doesn't make a new zip
            sent = pin["commit"] if pin["commit"] != old_pin["commit"] else None
            porter = was.get("porter")
            pin = old_pin
        for side in ("base", "ours", "theirs"):
            for f in layout.OURS:
                (t / side / f).unlink(missing_ok=True)
        clash = merge(t / "base", t / "ours", t / "theirs", t / "result")
        keep = was.get("owners") or []
        moved = pin is not old_pin and pin.get("repo", pin.get("zip")) != before
        if not keep or moved and not set(owners) & set(keep):
            keep = list(owners)  # it lives with somebody else from now on. The comment on the pull request says so first
        if u.exists:
            shutil.rmtree(u.path)
        u.path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(t / "result", u.path)
        if listed:
            (u.path / layout.FILES).write_text(listed, "utf-8")
        (u.path / "source.toml").write_text(source_text(pin, keep, was.get("was") if pin is old_pin else None, sent, porter), "utf-8")
    return u, clash, notes


def catch_up(before, main, sent, result):
    """Somebody else's change was merged while this pull request was open. Folders of one entry: as it was when the pull request was made, as it
    is on main, and as it was sent. Returns the files both changed: what was sent was used."""
    kept = {f: (sent / f).read_bytes() for f in layout.OURS if (sent / f).is_file()}
    with tempfile.TemporaryDirectory(prefix="core-catch-") as t:
        sides = []
        for i, side in enumerate((before, main, sent)):
            d = pathlib.Path(t) / str(i)
            shutil.copytree(side, d) if side.is_dir() else d.mkdir()
            for f in layout.OURS:
                (d / f).unlink(missing_ok=True)
            sides.append(d)
        clash = merge(*sides, result)
    for f, data in kept.items():
        (result / f).write_bytes(data)
    return clash
