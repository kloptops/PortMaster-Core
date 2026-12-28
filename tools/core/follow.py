"""While PortMaster-New still releases ports, this keeps up with it: python3 -m core.follow

It looks at PortMaster-New's latest release and at the commit that was made from, and brings in what changed since the last time. What the crew
improved here stays: it's merged, like when a porter sends something. Then it makes our own ports.json and compares it with the one devices read.
tools/following.json remembers how far we are, and how well the lists matched, day by day.

Ports that have moved here are left alone: from then on this repo decides about them."""
import datetime
import json
import os
import pathlib
import shutil
import sys
import tempfile
import urllib.request

from . import build, legacy, listing, send, unit
from .gh import api, summary

OLD, REPO = legacy.OLD, legacy.OLD.removeprefix("https://github.com/")
MANY, GONE = 300, 15   # more changes, or more ports gone, than this at once is probably a mistake
DAYS = 90


def live():
    """(tag, commit, ports.json, ports_status.json) of PortMaster-New's latest release"""
    tag = api(f"repos/{REPO}/releases/latest")["tag_name"]
    read = lambda name: json.load(urllib.request.urlopen(f"{OLD}/releases/download/{tag}/{name}", timeout=120))
    return tag, api(f"repos/{REPO}/commits/{tag}")["sha"], read("ports.json"), read("ports_status.json")


def changed(before, after):
    """The ports that aren't the same in two commits of PortMaster-New. Only looks at the lists of files, so it downloads next to nothing."""
    with tempfile.TemporaryDirectory() as t:
        git = lambda *a: build.run("git", "-C", t, *a, quiet=True, env=build.git_env())
        git("init", "-q"); git("remote", "add", "origin", OLD)
        git("config", "remote.origin.promisor", "true"); git("config", "remote.origin.partialclonefilter", "blob:none")
        git("fetch", "-q", "--depth", "1", "--filter=blob:none", "origin", before, after)
        return {n.split("/")[1] for n in git("diff", "--name-only", "--no-renames", "-z", before, after, "--", "ports").split("\0") if n.count("/") > 1}


def follow(root, tag, commit, theirs, status, before):
    """Brings `root` up to date. Returns what happened: {ports, runtimes, gone, clash: [names]}"""
    root, f = pathlib.Path(root), pathlib.Path(root) / "tools/legacy-records.json"
    records = json.loads(f.read_text())
    moved = lambda u: u.exists and u.pin() and u.pin().get("repo") != OLD
    source = lambda name: {k: theirs["ports"][f"{name}.zip"]["source"][k] for k in legacy.KEEP}
    names = {n[:-4] for n in theirs["ports"]}
    other = changed(before, commit) & names if before != commit else set()
    todo = sorted(n for n in names if not moved(unit.Port(n, root)) and
                  (n in other or not unit.Port(n, root).exists or any(records.get(f"{n}.zip", {}).get(k) != v for k, v in source(n).items())))
    gone = sorted(u.name for u in unit.every(root) if u.kind == "ports" and not moved(u) and u.name not in names)
    if len(todo) > MANY or len(gone) > GONE:
        raise unit.Problem(f"{len(todo)} ports changed and {len(gone)} are gone since {before[:10]}. That's a lot at once: look at it, and use core.legacy if it's right")
    done = {"ports": [], "runtimes": [], "gone": gone, "clash": []}
    for name in todo:
        u = unit.Port(name, root)
        if name in other or not u.exists:
            u, clash, _ = send.bring_in(root, {"repo": OLD, "commit": commit}, "ports", name)
            done["clash"] += [f"{name}/{n}" for n in clash]
        records[f"{name}.zip"] = {**source(name), "build_hash": u.build_hash(), "compiled": False}
        done["ports"].append(name)
    by_runtime = {}
    for n, e in theirs["utils"].items():
        if n.endswith(".squashfs"):
            by_runtime.setdefault(e["runtime_name"][:-9], {})[n] = e
    for name, files in by_runtime.items():
        if not moved(unit.Runtime(name, root)) and any(records.get(n, {}).get("md5") != e["md5"] or records[n]["url"] != e["url"] for n, e in files.items()):
            u = legacy.runtime(name, files, root)
            records.update({n: {**{k: status[n][k] for k in legacy.KEEP if k in status[n]}, "url": e["url"], "build_hash": u.build_hash(), "compiled": False} for n, e in files.items()})
            done["runtimes"].append(name)
    for name in gone:
        shutil.rmtree(root / "ports" / name)
        records.pop(f"{name}.zip", None)
    f.write_text(json.dumps(records, indent=1, sort_keys=True) + "\n")
    return done


def compare(root, theirs, known):
    """Our own list next to theirs: {live, same, moved, texts, wrong: [names]}. `wrong` has to be empty before anybody relies on ours."""
    with tempfile.TemporaryDirectory() as t:
        listing.make(root, json.loads(json.dumps(known)), {}, "-", "-", "-", t)
        ours = json.loads((pathlib.Path(t) / "ports.json").read_text())

    def plain(e):  # the order of a port's covers says nothing: theirs is the order of the files on the disk it was made on
        e = json.loads(json.dumps(e))
        (e["attr"].get("image") or {}).get("covers", []).sort()
        return e
    out = {"live": len(theirs["ports"]), "same": 0, "moved": [], "texts": [], "wrong": []}
    for n in sorted(set(theirs["ports"]) | set(ours["ports"])):
        a, b, pin = theirs["ports"].get(n), ours["ports"].get(n), unit.Port(n[:-4], root).pin() if unit.Port(n[:-4], root).exists else {}
        if a and b and plain(a) == plain(b):
            out["same"] += 1
        else:
            out["moved" if b and pin.get("repo") != OLD else "texts" if a and b and a["source"] == b["source"] else "wrong"].append(n[:-4])
    files = {n for n in theirs["utils"] if n.endswith(".squashfs")}
    out["wrong"] += sorted(n for n in files if theirs["utils"][n] != ours["utils"].get(n) and
                           unit.Runtime(theirs["utils"][n]["runtime_name"][:-9], root).pin().get("repo", OLD) == OLD)
    return out


def main():
    from .ci import records
    root = unit.ROOT
    f = root / "tools/following.json"
    state = json.loads(f.read_text())
    tag, commit, theirs, status = live()
    done = follow(root, tag, commit, theirs, status, state["commit"])
    now = compare(root, theirs, records()[0])
    day = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")
    days = [d for d in state["days"] if d["day"] != day] + [{"day": day, "release": tag, **now}]
    since = None if now["wrong"] else state.get("since") or day
    f.write_text(json.dumps({"release": tag, "commit": commit, "since": since, "days": days[-DAYS:]}, indent=1) + "\n")
    news = [f"{len(done[k])} {what}: {', '.join(done[k][:20])}" for k, what in (("ports", "ports brought in"), ("runtimes", "runtimes brought in"), ("gone", "ports gone"), ("clash", "files changed here and there, theirs used")) if done[k]]
    said = f"PortMaster-New {tag}: {now['same']} of {now['live']} ports are the same in our list" + "".join(f", {len(now[k])} {what}" for k, what in (("moved", "have moved here"), ("texts", "have other texts here"), ("wrong", "are wrong")) if now[k])
    print(said, *news, sep="\n")
    summary("\n".join([f"### {said}", "", *[f"- {n}" for n in news], *([f"- ❌ {', '.join(now['wrong'][:40])}"] if now["wrong"] else [])]))
    if "GITHUB_OUTPUT" in os.environ:
        with open(os.environ["GITHUB_OUTPUT"], "a") as o:
            o.write(f"said={said}\nnews={'yes' if done['ports'] or done['runtimes'] or done['gone'] else ''}\n")


if __name__ == "__main__":
    try:
        main()
    except unit.Problem as e:
        print(f"::error::{str(e).splitlines()[0]}")
        sys.exit(str(e))
