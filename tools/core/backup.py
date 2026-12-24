"""Keeps copies of porters' repos, in case one disappears. Run it on a server now and then (cron), or after a merge:

    python3 -m core.backup FOLDER            copies what's new
    python3 -m core.backup FOLDER --check    also says which repos are gone

It only reads public repos, so it needs no keys. For every entry in this repo it keeps the exact commit we ship from, with its history, and
everything a recipe downloads: a port can't be built again without those either. Nothing is ever deleted from FOLDER.

When a repo is gone: make a new one (in the PortsMaster organization, say), push the kept commit to it. In source.toml, change `repo` to
the new address and add the old one as `was`. The commit stays the same, so no zip changes and nobody is told to update:

    git -C FOLDER/repos/github.com/them/their-ports.git push https://github.com/PortsMaster/their-ports refs/kept/COMMIT:refs/heads/main"""
import argparse
import os
import pathlib
import subprocess
import sys

from . import tomli
from .build import download, git_env, run
from .unit import ROOT, Problem, every

SKIP = "https://github.com/PortsMaster/"  # ours already


def keep_commit(folder, repo, commit):
    """Returns True if it was new"""
    d = folder / "repos" / (repo.split("://", 1)[1].removesuffix(".git") + ".git")
    if not d.is_dir():
        run("git", "init", "-q", "--bare", d, quiet=True)
    has = subprocess.run(["git", "-C", str(d), "rev-parse", "-q", "--verify", f"refs/kept/{commit}"], capture_output=True).returncode == 0
    if not has:
        run("git", "-C", d, "fetch", "-q", "--no-tags", repo, f"{commit}:refs/kept/{commit}", quiet=True, env=git_env())
    return not has


def recipe_at(folder, repo, commit, unit_id):
    d = folder / "repos" / (repo.split("://", 1)[1].removesuffix(".git") + ".git")
    done = subprocess.run(["git", "-C", str(d), "show", f"{commit}:{unit_id}/build.toml"], capture_output=True, text=True)
    return tomli.loads(done.stdout) if done.returncode == 0 else {}


def backup(folder, root=ROOT):
    """Returns (what was new, what couldn't be copied)"""
    folder, new, lost = pathlib.Path(folder), [], []

    def attempt(what, do):
        try:
            if do():
                new.append(what)
        except (Problem, ValueError) as e:
            lost.append(f"{what}: {str(e).splitlines()[-1]}")

    def file(url, digest):
        f = folder / "files" / digest
        there = f.is_file()
        download(url, digest, folder / "files")
        return not there

    for u in every(root):
        pin = u.pin()
        if "zip" in pin:
            attempt(f"{u.id}: {pin['zip']}", lambda: file(pin["zip"], pin["sha256"]))
        if "repo" not in pin or pin["repo"].startswith(SKIP):
            continue
        attempt(f"{u.id}: {pin['repo']} {pin['commit'][:10]}", lambda: keep_commit(folder, pin["repo"], pin["commit"]))
        try:
            recipe = recipe_at(folder, pin["repo"], pin["commit"], u.id)
        except ValueError:
            continue
        for s in [*recipe.get("source", {}).values(), *recipe.get("files", {}).values()]:
            if "git" in s:
                attempt(f"{u.id}: {s['git']} {s['rev'][:10]}", lambda s=s: keep_commit(folder, s["git"], s["rev"]))
            else:
                attempt(f"{u.id}: {s['url']}", lambda s=s: file(s["url"], s["sha256"]))
    return new, lost


def gone(root=ROOT):
    """Entries whose repo can't be read any more"""
    out, seen = [], {}
    for u in every(root):
        repo = u.pin().get("repo")
        if repo and repo not in seen:
            seen[repo] = subprocess.run(["git", "ls-remote", "-q", repo, "HEAD"], capture_output=True, env={**os.environ, **git_env()}).returncode == 0
        if repo and not seen[repo]:
            out.append(f"{u.id}: {repo}")
    return out


def main():
    p = argparse.ArgumentParser()
    p.add_argument("folder")
    p.add_argument("--check", action="store_true")
    p.add_argument("--core", default=str(ROOT))
    a = p.parse_args()
    new, lost = backup(a.folder, a.core)
    print("\n".join(f"copied {n}" for n in new) or "nothing new to copy")
    missing = gone(a.core) if a.check else []
    for m in lost:
        print(f"COULDN'T COPY {m}")
    for m in missing:
        print(f"GONE {m}")
    sys.exit(1 if lost or missing else 0)


if __name__ == "__main__":
    main()
