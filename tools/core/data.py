"""PortMaster's own copies of the ports: whole, in a few repos (data.toml), so nothing we ship depends on a porter's repo.

When the crew has read a port and asks for a zip, `copy` puts it on a branch there and the pull request pins that copy. When it's merged,
`land` brings it to that repo's main, with the texts as they are here, and removes the branch. Both only move files: nothing from a port is run.

A port is known by the git tree hash of its folder, `tree` in source.toml. That's the same in every repo, so a copy is the same port."""
import json
import os
import pathlib
import re
import subprocess
import tempfile

from . import build, layout, send, tomli
from .unit import KINDS, ROOT, Problem, unit

FULL, BIG = 8 * 1024 ** 3, 90 * 1024 * 1024  # GitHub refuses files over 100 MB
HOST = "github.com ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl\n"
WHO = {"GIT_AUTHOR_NAME": "github-actions[bot]", "GIT_AUTHOR_EMAIL": "41898282+github-actions[bot]@users.noreply.github.com"}
WHO.update({k.replace("AUTHOR", "COMMITTER"): v for k, v in WHO.items()})


def repos(root=ROOT):
    f = pathlib.Path(root) / "data.toml"
    return tomli.loads(f.read_text("utf-8"))["repos"] if f.is_file() else []


def ours(u, root=ROOT):
    return u.pin().get("repo") in repos(root)


class Work:
    """A git repo in a temporary folder. With a `home` it knows a data repo's main without downloading its files"""

    def __init__(self, folder, home):
        self.folder, self.home = pathlib.Path(folder), home
        self.git = lambda *a, **env: build.run("git", "-C", self.folder, *a, quiet=True, env={**build.git_env(), **WHO, **env}).strip()
        if not (self.folder / ".git").is_dir():
            build.run("git", "init", "-q", self.folder, quiet=True)
        if not home:  # only to know what a folder's tree would be
            return
        self.git("remote", "add", "data", home)
        self.git("config", "remote.data.promisor", "true")
        self.git("config", "remote.data.partialclonefilter", "blob:none")
        self.main = self.latest()

    def latest(self):
        self.git("fetch", "-q", "--depth", "1", "--filter=blob:none", "data", "+refs/heads/main:refs/remotes/data/main")
        return self.git("rev-parse", "refs/remotes/data/main")

    def blob(self, path):
        return self.git("hash-object", "-w", "--no-filters", "--", str(pathlib.Path(path).resolve()))

    def index(self, *steps):
        """A tree made in an index of its own: each step is a git command, or (mode, blob, name) to put a file in"""
        with tempfile.TemporaryDirectory() as t:
            env = {"GIT_INDEX_FILE": str(pathlib.Path(t) / "index")}
            for s in steps:
                self.git(*(["update-index", "--add", "--cacheinfo", ",".join(s)] if s[0].isdigit() else s), **env)
            return self.git("write-tree", "--missing-ok", **env)

    def put(self, base, folder, tree):
        """The tree of commit `base`, with `folder` replaced by `tree`"""
        return self.index(("read-tree", base), ("rm", "-r", "-f", "-q", "--cached", "--sparse", "--ignore-unmatch", "--", folder), ("read-tree", f"--prefix={folder}/", tree))

    def commit(self, tree, message, *parents):
        return self.git("commit-tree", tree, "-m", message, *[x for p in parents for x in ("-p", p)])

    def push(self, *refs):
        key = os.environ.get("DATA_KEY", "").strip()
        if not key:
            return self.git("push", "-q", "data", *refs)
        with tempfile.TemporaryDirectory() as t:
            t = pathlib.Path(t)
            (t / "hosts").write_text(HOST)
            fd = os.open(t / "key", os.O_WRONLY | os.O_CREAT, 0o600)
            with open(fd, "w") as f:
                f.write(key + "\n")
            # not git_env: that turns ssh addresses into https ones, and only this may use the key
            env = {k: v for k, v in os.environ.items() if k != "DATA_KEY" and not k.startswith("GIT_CONFIG")}
            env.update(GIT_SSH_COMMAND=f"ssh -i {t}/key -o IdentitiesOnly=yes -o UserKnownHostsFile={t}/hosts -o StrictHostKeyChecking=yes", GIT_TERMINAL_PROMPT="0")
            done = subprocess.run(["git", "-C", str(self.folder), "push", "-q", self.home.replace("https://github.com/", "git@github.com:"), *refs], env=env, capture_output=True, text=True)
            if done.returncode:
                raise Problem(f"couldn't write to {self.home}: {done.stderr.strip()[-600:]}")


def snapshot(work, folder):
    """The tree of a folder that isn't from git, like an unpacked zip. Files GitHub would refuse are split like PortMaster-New does it."""
    steps = [("read-tree", "--empty")]
    for p in sorted(p for p in pathlib.Path(folder).rglob("*") if p.is_file()):
        n = p.relative_to(folder).as_posix()
        if p.stat().st_size <= BIG:
            steps.append(("100644", work.blob(p), n))
            continue
        steps += [("100644", b, f"{n}.part.{i:03d}") for i, b in enumerate(split(work, p), 1)]
    return work.index(*steps)


def split(work, path):
    out, size = [], BIG if path.stat().st_size % BIG else BIG - 1  # the last one is always smaller: see unit.wrong_parts
    with open(path, "rb") as f, tempfile.TemporaryDirectory() as t:
        while block := f.read(size):
            part = pathlib.Path(t) / "part"
            part.write_bytes(block)
            out.append(work.blob(part))
    return out


def attached(work, recipe, cache):
    """What [files] in a recipe downloads, kept as files/<checksum>/001, 002...: those can disappear as well. Returns steps for index()"""
    steps, there = [], set(work.git("ls-tree", "--name-only", work.main, "files/").splitlines())
    for f in recipe.get("files", {}).values():
        if f"files/{f['sha256']}" not in there:
            steps += [("100644", b, f"files/{f['sha256']}/{i:03d}") for i, b in enumerate(split(work, build.download(f["url"], f["sha256"], cache)), 1)]
    return steps


def copy(u, branch, message, root=ROOT):
    """Puts the port that entry `u` pins on a branch of a data repo, and pins that. Returns the data repo's address."""
    pin, s, known = u.pin(), u.source(), repos(root)
    before = type(u)(u.name, root)
    home = before.pin().get("repo") if before.exists and before.pin().get("repo") in known else known[-1]
    with tempfile.TemporaryDirectory(prefix="core-data-") as t:
        t = pathlib.Path(t)
        got = build.fetch_pin(pin, u.kind, u.name, t / "whole", t / "cache")
        if "zip" in pin:
            work = Work(t / "git", home)
            tree = snapshot(work, got.path)
        else:
            work = Work(t / "whole", home)
            tree = work.git("rev-parse", f"{pin['commit']}:{u.id}")
        if pin.get("tree", tree) != tree:
            raise Problem(f"{u.id} isn't the port that was sent")
        full = work.put(work.main, u.id, tree)
        extra = attached(work, got.recipe(), t / "cache")
        if extra:
            full = work.index(("read-tree", full), *extra)
        commit = work.commit(full, message, work.main)
        work.push(f"+{commit}:refs/heads/{branch}")
    porter = s.get("porter") or pin.get("repo") or pin.get("zip")
    (u.path / "source.toml").write_text(send.source_text({"repo": home, "commit": commit, "tree": tree}, s.get("owners") or [], sent=s.get("sent"), porter=porter), "utf-8")
    return home


def land(u, reachable, root=ROOT):
    """Brings a merged port to the main of its data repo, with the files a person can read as they are here. Returns True if that changed anything.
    reachable(repo, commit): is that commit in its main already?"""
    pin = u.pin()
    with tempfile.TemporaryDirectory(prefix="core-data-") as t:
        t = pathlib.Path(t)
        got = build.fetch_pin(pin, u.kind, u.name, t / "whole", t / "cache")
        work = Work(t / "whole", pin["repo"])
        modes = {}
        for l in work.git("ls-tree", "-r", f"{pin['commit']}:{u.id}").splitlines():
            head, n = l.split("\t", 1)
            modes[n] = head.split()[0]
        here = {u.rel(p): p for p in u.files() if u.rel(p) not in layout.OURS}
        gone = [n for n in layout.split(got)[0] if n not in here]
        steps = [("read-tree", f"{pin['commit']}:{u.id}")]
        steps += [("rm", "-f", "-q", "--cached", "--sparse", "--ignore-unmatch", "--", *gone)] if gone else []
        steps += [(modes.get(n, "100644"), work.blob(p), n) for n, p in here.items()]
        tree, keep = work.index(*steps), [] if reachable(pin["repo"], pin["commit"]) else [pin["commit"]]
        for again in range(5):
            full = work.put(work.main, u.id, tree)
            if keep:  # what [files] downloads came along on the branch
                names = work.git("ls-tree", "--name-only", pin["commit"], "files/").splitlines()
                there = set(work.git("ls-tree", "--name-only", work.main, "files/").splitlines())
                new = [n for n in names if n not in there]
                full = work.index(("read-tree", full), *[("read-tree", f"--prefix={n}/", f"{pin['commit']}:{n}") for n in new]) if new else full
            if not keep and full == work.git("rev-parse", f"{work.main}^{{tree}}"):
                return False
            commit = work.commit(full, f"{u.id}: as it is in PortMaster-Core", work.main, *keep)
            try:
                work.push(f"{commit}:refs/heads/main")
                return True
            except Problem:  # somebody else's port landed in the meantime
                if again == 4:
                    raise
                work.main = work.latest()


def forget(home, branches):
    """Removes branches of pull requests that are closed"""
    if branches:
        with tempfile.TemporaryDirectory(prefix="core-data-") as t:
            Work(pathlib.Path(t) / "git", home).push(*[f":refs/heads/{b}" for b in branches])


def kept(home):
    """The ports, runtimes and includes on a data repo's main"""
    with tempfile.TemporaryDirectory(prefix="core-data-") as t:
        work = Work(pathlib.Path(t) / "git", home)
        return [n for k in KINDS for n in work.git("ls-tree", "-d", "--name-only", work.main, f"{k}/").splitlines()]


def remove(home, ids):
    """Takes ports off a data repo's main that aren't in PortMaster any more. Its history still has them, and so do the commits that were pinned."""
    with tempfile.TemporaryDirectory(prefix="core-data-") as t:
        work = Work(pathlib.Path(t) / "git", home)
        tree = work.index(("read-tree", work.main), ("rm", "-r", "-f", "-q", "--cached", "--sparse", "--ignore-unmatch", "--", *ids))
        work.push(f"{work.commit(tree, 'Not in PortMaster any more: ' + ', '.join(ids), work.main)}:refs/heads/main")


def branches(home):
    out = build.run("git", "ls-remote", "--heads", home, "pr-*", quiet=True, env=build.git_env())
    return {m[1]: int(m[2]) for m in re.finditer(r"refs/heads/(pr-(\d+))$", out, re.M)}
