"""Brings a port or runtime into this repo, from a porter's ports repo or from a finished zip.

The rule is about place, not about kinds of file: what's beside the port's folder is copied here, where it's reviewed, and everything
else stays there and is pinned by source.toml. If somebody here changed one of those files since it was last sent (a reviewer's
fix), that's kept: it's a three-way merge between what was sent last time, what's here now, and what's new."""
import json
import os
import pathlib
import shutil
import subprocess
import tempfile

from .build import checkout, fresh, git_env, unpack_port
from .unit import KINDS, RECIPE, Problem


def source_text(pin, owners, was=None):
    out = "# Written when the port is sent. The whole port is there; what's in this folder is what players see, and the script.\n"
    if owners:
        out += f"owners = {json.dumps(list(owners))}\n"
    return out + "".join(f"{k} = {json.dumps(v)}\n" for k, v in pin.items()) + (f"was = {json.dumps(was)}\n" if was else "")


def beside(u, dest):
    """Copies the files beside the port's folder"""
    fresh(dest)
    for p in sorted(u.path.iterdir()):
        if p.is_symlink():
            raise Problem(f"{p.name} is a link, and links don't survive SD cards")
        if p.is_file() and p.name not in RECIPE and p.name != "source.toml" and not p.name.startswith("."):
            shutil.copyfile(p, dest / p.name)


def get(pin, kind, name, work):
    """The whole port a pin points at"""
    if "zip" in pin:
        return unpack_port(pin["zip"], pin["sha256"], fresh(work), work.parent / "cache")
    checkout(pin["repo"], pin["commit"], work, only=[f"{kind}/{name}"])
    u = KINDS[kind](name, work)
    if not u.exists:
        raise Problem(f"{pin['repo']} has no {kind}/{name}/ at that commit")
    return u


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
    """Makes or updates the entry <root>/<kind>/<name>/. Returns (unit, files both sides changed)."""
    with tempfile.TemporaryDirectory(prefix="core-send-") as t:
        t = pathlib.Path(t)
        new = get(pin, kind, name, t / "new")
        u = type(new)(new.name, root)
        if new.kind == "ports":
            new.info()  # says what's wrong with port.json now rather than later
        beside(new, t / "theirs")
        was = u.source() if u.exists else {}
        old_pin = u.pin() if u.exists else {}
        fresh(t / "base")
        if old_pin:
            old = get(old_pin, u.kind, u.name, t / "old")
            beside(old, t / "base")
            if same_inside(old, new):
                pin = old_pin  # only the script or the listing changed: the port's folder is still that one
        if u.exists:
            beside(u, t / "ours")
        clash = merge(t / "base", t / "ours", t / "theirs", t / "result")
        if u.exists:
            shutil.rmtree(u.path)
        u.path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(t / "result", u.path)
        (u.path / "source.toml").write_text(source_text(pin, was.get("owners") or owners, was.get("was") if pin is old_pin else None), "utf-8")
    return u, clash


def same_inside(a, b):
    """Is everything but the files beside the folder the same?"""
    def inside(u):
        files = {n: h for n, h in u.build_inputs().items() if "/" in n or n in RECIPE} if u.kind == "ports" else {"all": u.build_hash()}
        return files
    try:
        return inside(a) == inside(b)
    except Problem:
        return False
