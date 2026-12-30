"""./port in a porter's own ports repo. Every command says what it did and what to do next, and none of them needs git knowledge."""
import argparse
import difflib
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import unicodedata
import urllib.error
import urllib.request
import webbrowser

from . import build as builder, check as checker
from .gh import hidden, newest
from .unit import NAME, Port, Problem, every, unit

CORE = pathlib.Path(__file__).resolve().parents[2]
CORE_REPO = "kloptops/PortMaster-Core"
MINE = pathlib.Path(os.environ.get("PORTS_REPO", os.getcwd())).resolve()

HELP = """
  ./port new "Title"           start a port: makes its folder in ports/, with everything to fill in
  ./port check [NAME]          is anything wrong with it?
  ./port share ["what's new"]  put it on GitHub, which makes a test zip with a link you can give people
  ./port status                is the zip ready, and where's the link?
  ./port send NAME             send it to PortMaster
  ./port pull NAME             get a port that PortMaster has, with all its files, to work on it. If you have it already: get
                               what changed. The title works too: ./port pull "Fallout 2"

  ./port build NAME            make the zip on this computer (compiled ports need Docker or Podman)

NAME is the port's folder in ports/, like fallout1. For a runtime it's runtimes/NAME.
"""


def git(*a, ok=False):
    done = subprocess.run(["git", "-C", str(MINE), *a], capture_output=True, text=True)
    if done.returncode and not ok:
        raise Problem(f"git said: {(done.stderr or done.stdout).strip()}")
    return done.stdout.strip() if not done.returncode else ""


def my_repo():
    url = git("remote", "get-url", "origin", ok=True)
    m = re.search(r"github\.com[:/]([\w.-]+/[\w.-]+?)(\.git)?$", url)
    if not m:
        raise Problem("This folder isn't connected to GitHub yet. On GitHub, open your ports repo, press Code, and clone it: then work in that folder.")
    return m[1]


def fetch(path):
    try:
        with urllib.request.urlopen(urllib.request.Request(f"https://api.github.com/{path}", headers={"User-Agent": "portmaster-core", "Accept": "application/vnd.github+json"}), timeout=20) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        if e.code == 403:
            raise Problem("GitHub wants us to slow down: try again in a few minutes, or look at the Actions tab of your repo.")
        return None
    except OSError as e:
        raise Problem(f"can't reach GitHub: {e}")


def mine(name):
    u = unit(name, MINE)
    if not u.exists:
        have = ", ".join(x.name for x in every(MINE)) or "none yet"
        raise Problem(f"there's no {u.id}/ here. You have: {have}")
    return u


def show(u, found):
    mark = {"ERROR": "FIX ", "WARN": "look", "INFO": "note"}
    print(f"\n{u.id}: {checker.words(found)}")
    for f in found:
        if f["level"] == "INFO":
            continue
        where = f"{f['file']}{':' + str(f['line']) if f.get('line') else ''}"
        print(f"  {mark[f['level']]} {where + ' ' if where else ''}{f['message']}")
        if f["fix"]:
            print(f"       -> {f['fix']}")
    return any(f["level"] == "ERROR" for f in found)


def plain(title):
    """A title without what people write differently: "Half-Life" and "half life" are the same"""
    return re.sub(r"[^a-z0-9]", "", unicodedata.normalize("NFKD", title).lower())


def cmd_new(a):
    named = bool(a.title)
    if not a.title and not (NAME.match(a.name) and a.name.isalnum()):  # only a title: the name comes from that
        a.title, a.name = a.name.strip(), plain(a.name)
    if not NAME.match(a.name):
        raise Problem(f"'{a.name}' can't be a port's name: small letters, digits, dots, dashes and underscores only, like mygame")
    u = Port(a.name, MINE)
    if u.exists:
        raise Problem(f"ports/{a.name}/ is already there")
    if (CORE / "ports" / a.name).is_dir():
        raise Problem(f"PortMaster already has a port called {a.name}. To work on that one, get it: ./port pull {a.name}")
    title = a.title or a.name
    for info in () if named else (CORE / "ports").glob("*/port.json"):  # the same game in a folder with another name
        try:
            same = plain(json.loads(info.read_text("utf-8"))["attr"]["title"]) == plain(title)
        except (ValueError, KeyError, TypeError):
            continue
        if same:
            raise Problem(f"PortMaster already has {title}, as {info.parent.name}. To work on that one, get it: ./port pull {info.parent.name}\n"
                          f"If yours really is a different one, give it its own name: ./port new {a.name}2 \"{title}\"")
    script = re.sub(r"[^\w .'!&+-]", "", title) + ".sh"
    inner = u.path / a.name
    (inner / "licenses").mkdir(parents=True)
    (inner / "licenses/.gitkeep").touch()  # or git forgets the folder
    xml = lambda f, s: s.replace("&", "&amp;").replace("<", "&lt;") if f.endswith(".xml") else s
    fill = lambda f: (CORE / "tools/skeleton" / f).read_text("utf-8").replace("@NAME@", a.name).replace("@TITLE@", xml(f, title)).replace("@SCRIPT@", xml(f, script))
    info = json.loads(fill("port.json"))
    info["attr"]["title"] = title
    info["items"] = [script, a.name]
    if os.environ.get("PORTER"):
        info["attr"]["porter"] = [os.environ["PORTER"]]
    (u.path / "port.json").write_text(json.dumps(info, indent=2, ensure_ascii=False) + "\n", "utf-8")
    for f, to in (("launch.sh", u.path / script), ("README.md", u.path / "README.md"), ("gameinfo.xml", u.path / "gameinfo.xml"), ("controls.gptk", inner / f"{a.name}.gptk")):
        to.write_bytes(fill(f).encode())
    print(f"""Made ports/{a.name}/:

  {script:24} starts the game. FILL THIS IN marks what's for you
  {a.name + '/':24} put the game here. Its licenses go in {a.name}/licenses/
  port.json                what PortMaster shows: description, genres, what players need to do
  README.md                thanks, and the controls
  gameinfo.xml             the same for the device's own menu

Add screenshot.jpg and cover.jpg (640x480, under 100 KB): https://portmaster.games/tools/
Then: ./port check {a.name}""")


def big_files(units):
    """Splits what GitHub would refuse, and says so"""
    file = MINE / ".work/big-files.json"
    try:
        seen = json.loads(file.read_text("utf-8"))
    except (OSError, ValueError):
        seen = {}
    try:
        for u in units:
            for line in builder.big_files(u, seen):
                print(f"{u.id}/{line}")
    finally:
        if seen:
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(json.dumps(seen, indent=1), "utf-8")


def cmd_check(a):
    names = [mine(a.name)] if a.name else list(every(MINE))
    big_files(names)
    if not names:
        raise Problem('there are no ports here yet. Start one: ./port new mygame "My Game"')
    bad = [u for u in names if show(u, checker.check(u, CORE)[0])]
    if not checker.pmcheck_command():
        print("\nThis was the short check. GitHub does the full one when you share it.")
    print("\nNext: " + ("fix what's marked FIX, and check again." if bad else "./port share"))
    return 1 if bad else 0


def cmd_build(a):
    u = mine(a.name)
    big_files([u])
    about = builder.build(u, MINE / "out")
    print("\n" + "\n".join(f"out/{n}  {f['size'] / 1048576:.1f} MB" for n, f in about["files"].items()))
    print("Put it in PortMaster's autoinstall folder on your device and open PortMaster.\nNext: ./port share")


def cmd_share(a):
    repo = my_repo()
    big_files(every(MINE))
    bad = [u for u in every(MINE) if any(p[0] == "ERROR" for p in checker.problems(u, CORE))]
    changed = [l[3:] for l in git("status", "--porcelain", "-uall").splitlines()]
    big = [f for f in changed if (MINE / f.strip('"')).is_file() and (MINE / f.strip('"')).stat().st_size > 95 * 1024 * 1024]
    if big:
        raise Problem(f"{big[0]} is over 95 MB, and GitHub refuses files over 100 MB. Only files of a port are split into parts, and this isn't one.")
    for u in bad:
        show(u, checker.check(u, CORE)[0])
    if changed:
        git("add", "-A")
        units = sorted({"/".join(f.strip('"').split("/")[1:2]) for f in changed if f.strip('"').startswith(("ports/", "runtimes/"))})
        git("commit", "-m", a.message or f"Update {', '.join(units) or 'the repo'}")
    branch = git("rev-parse", "--abbrev-ref", "HEAD")
    if git("ls-remote", "--heads", "origin", branch):
        git("fetch", "-q", "origin", branch)
        if git("rev-list", f"HEAD..origin/{branch}"):
            done = subprocess.run(["git", "-C", str(MINE), "pull", "-q", "--rebase", "origin", branch], capture_output=True, text=True)
            if done.returncode:
                git("rebase", "--abort", ok=True)
                raise Problem("You changed the same lines here and on GitHub, and only you know which are right. Nothing is lost: your changes are saved here, and GitHub has the others. Ask on Discord if you're stuck.")
        elif not changed and not git("rev-list", f"origin/{branch}..HEAD"):
            print("Everything is on GitHub already."); return cmd_status(a)
    done = subprocess.run(["git", "-C", str(MINE), "push", "-q", "-u", "origin", branch])
    if done.returncode:
        raise Problem("GitHub didn't accept it. If it asked who you are: install https://cli.github.com and run `gh auth login`, then try again. Your changes are saved here.")
    print(f"\nShared. GitHub is making the zips: https://github.com/{repo}/actions")
    if bad:
        print("The ones marked FIX above don't get a zip until they're fixed.")
    print("Next: ./port status, in a few minutes")


def latest(repo):
    out = {}
    for r in newest(fetch(f"repos/{repo}/releases?per_page=60")):
        facts = hidden(r["body"], "build")
        if facts.get("unit") and facts["unit"] not in out:
            out[facts["unit"]] = (r, facts)
    return out


def cmd_status(a):
    repo = my_repo()
    runs = (fetch(f"repos/{repo}/actions/runs?per_page=1") or {}).get("workflow_runs", [])
    head = git("rev-parse", "HEAD", ok=True)
    if runs:
        r = runs[0]
        state = {"success": "finished", "failure": "stopped with a problem", "cancelled": "was cancelled"}.get(r["conclusion"], "is still working")
        print(f"GitHub {state}: {r['html_url']}")
    else:
        print(f"GitHub hasn't built anything yet. The first time, open https://github.com/{repo}/actions and allow workflows if it asks.")
    if git("status", "--porcelain"):
        print("You have changes here that aren't shared: ./port share")
    done = latest(repo)
    for u in every(MINE):
        r, facts = done.get(u.id, (None, {}))
        fresh = bool(r) and facts["build_hash"] == u.build_hash()
        print(f"\n{u.id}: " + ("no test zip yet" if not r else r["html_url"] + ("" if fresh else "\n  (older than what's here)")))
    print("\nHappy with it? ./port send NAME" if done and head else "")


def cmd_send(a):
    u, repo = mine(a.name), my_repo()
    if git("status", "--porcelain", "--", u.id):
        raise Problem("you've changed it since you shared it: ./port share, try that zip, then send")
    if git("rev-list", "@{u}..HEAD", ok=True):
        raise Problem("the newest version isn't on GitHub yet: ./port share")
    r, facts = latest(repo).get(u.id, (None, {}))
    if not r or facts["build_hash"] != u.build_hash():
        raise Problem("its test zip isn't ready yet: ./port status")
    commit = git("rev-parse", "HEAD")
    same = facts["commit"] == commit or not git("diff", "--name-only", facts["commit"], commit, "--", u.id, ok=True)
    link = r["html_url"] if same else f"https://github.com/{repo}/tree/{git('rev-parse', '--abbrev-ref', 'HEAD')}/{u.id}"
    from urllib.parse import urlencode
    page = f"https://github.com/{CORE_REPO}/issues/new?" + urlencode({"template": "send.yml", "title": f"Send: {u.name}", "link": link})
    print(f"Opening the form, already filled in:\n\n  {page}\n\nSay what you tested it on and press Create. A pull request appears by itself, and the crew takes it from there.\n"
          f"To change something later: ./port share, then comment /update on that pull request.")
    webbrowser.open(page)


def find(text):
    """The port or runtime somebody means: its folder, its title, or a link to it"""
    text = re.sub(r"^Get\s+(?=\S)", "", text.strip()).rstrip("/")  # the title of the issue that a button opens
    m = re.search(r"\b(ports|runtimes|includes)/([^/?#]+)", text) or re.search(r"[?&#/](?:name|id)=([\w.+-]+)", text)
    name = "/".join(m.groups()) if m else text
    if re.match(r"^((ports|runtimes|includes)/)?[\w.+-]+\Z", name) and NAME.match(name.split("/")[-1].lower()):
        u = unit(name.lower(), CORE)
        if u.path.is_dir():
            return u
    known = {}
    for u in every(CORE):
        try:
            known.setdefault(plain(u.info()["attr"]["title"] if u.kind == "ports" else u.info()["name"]), []).append(u)
        except Problem:
            continue
    if len(known.get(plain(text), [])) == 1:
        return known[plain(text)][0]
    near = known.get(plain(text)) or [u for t, us in known.items() for u in us if plain(text) and plain(text) in t] or \
        [u for t in difflib.get_close_matches(plain(text), known, 5, .6) for u in known[t]]
    names = [f"  {u.name}" + (f"   ({u.info()['attr']['title']})" if u.kind == "ports" else "   (a runtime)") for u in near[:12]]
    raise Problem(f"PortMaster has no port called {text!r}." + ("\nDid you mean one of these?\n" + "\n".join(names) if names else " Look for its name on https://portmaster.games"))


def cmd_pull(a):
    theirs = find(a.name)
    subprocess.run(["git", "-C", str(CORE), "sparse-checkout", "add", f"/{theirs.id}/"], capture_output=True)
    u = type(theirs)(theirs.name, MINE)
    if u.exists:
        big_files([u])  # git doesn't see a change to a split file until its parts change
    if u.exists and git("status", "--porcelain", "--", u.id):
        raise Problem("you have changes to it that aren't saved: ./port share first, so nothing gets lost")
    new = not u.exists
    from_me = theirs.origin().lower().removesuffix(".git") == f"https://github.com/{my_repo()}".lower() if not new else False
    if not from_me:  # somebody else's port, or a legacy one, or somebody else updated yours: all of it
        if not new:
            shutil.rmtree(u.path)
        shutil.copytree(builder.whole(theirs, MINE / ".work/pull", MINE / ".work/cache").path, u.path)
    else:
        for p in theirs.files():
            if p.name not in ("source.toml", "files.txt"):
                (u.path / theirs.rel(p)).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(p, u.path / theirs.rel(p))
    big_files([u])
    changed = git("status", "--porcelain", "-uall", "--", u.id).splitlines()
    print(f"{u.id} is " + ("here now." if new else f"up to date with PortMaster: {len(changed)} files changed." if changed else "already the same."))
    if changed:
        print("Next: change what you want, then ./port share" if new else "Look them over, then ./port share")


def main():
    p = argparse.ArgumentParser(prog="port", usage="./port COMMAND", add_help=False)
    s = p.add_subparsers(dest="cmd")
    for c, *args in (("new", "name", "title?"), ("check", "name?"), ("build", "name"), ("share", "message?"), ("status",), ("send", "name"), ("pull", "name"), ("help",)):
        q = s.add_parser(c, usage=HELP)
        for x in args:
            q.add_argument(x.rstrip("?"), nargs="?" if x.endswith("?") else None)
    a = p.parse_args()
    if a.cmd in (None, "help"):
        print(HELP); return
    try:
        sys.exit(globals()["cmd_" + a.cmd](a))
    except Problem as e:
        sys.exit(f"\n{e}")
    except KeyboardInterrupt:
        sys.exit("\nstopped")


if __name__ == "__main__":
    main()
