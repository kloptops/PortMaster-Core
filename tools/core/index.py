"""The web page that lists every port here: python3 -m core.index OUT. web/index.html reads the index.json this writes."""
import json
import pathlib
import shutil
import sys

from . import sample
from .gh import REPO, SERVER
from .unit import ROOT, Problem, every


def entry(u, records, repo):
    """One port or runtime, as short as it can be: there are a thousand of these in one file"""
    info, s = u.info(), u.source()
    attr = info.get("attr", {})
    zipped = records.get(u.outputs()[0], {})
    web = u.origin().removesuffix(".git") if "repo" in s else ""
    whole = f"{s['repo'].removesuffix('.git')}/tree/{s['commit']}/{u.id}" if web else s.get("zip", "")
    e = {"id": u.id, "title": attr.get("title") or info["name"], "by": attr.get("porter") or [], "genres": attr.get("genres") or [], "about": " ".join((attr.get("desc") or "").split())[:260],
         "updated": zipped.get("date_updated", ""), "zip": zipped.get("url", ""), "whole": whole, "from": web.removeprefix("https://github.com/") if s.get("owners") else ""}
    shot = (attr.get("image") or {}).get("screenshot")
    if shot:
        e["picture"] = f"https://raw.githubusercontent.com/{repo}/main/{u.id}/{shot}"
    return {k: v for k, v in e.items() if v}


def root_follow(root):
    """How well our list matches the one devices read (follow.py), for the page with what's in the works"""
    f = pathlib.Path(root) / "tools/following.json"
    s = json.loads(f.read_text()) if f.is_file() else {}
    return {"since": s["since"], **{k: s["days"][-1][k] for k in ("day", "release", "live", "same")}, "moved": len(s["days"][-1]["moved"]), "wrong": len(s["days"][-1]["wrong"])} if s.get("days") else None


def make(root, out, records, repo=REPO, template="kloptops/PortMaster-Port", name="PortMaster"):
    out = pathlib.Path(out)
    shutil.copytree(ROOT / "web", out, dirs_exist_ok=True, ignore=shutil.ignore_patterns("*.py", "__pycache__"))
    rows = []
    for u in every(root):
        try:
            rows.append(entry(u, records, repo))
        except (Problem, KeyError) as e:
            print(f"left out {u.id}: {e}", file=sys.stderr)
    rows.sort(key=lambda e: e["title"].casefold())
    follow = root_follow(root)
    (out / "index.json").write_text(json.dumps({"name": name, **({"follow": follow} if follow else {}), "core": f"{SERVER}/{repo}", "template": f"{SERVER}/{template}", "ports": rows}, ensure_ascii=False, separators=(",", ":")), "utf-8")
    shutil.copyfile(ROOT / "tools/core/testing.json", out / "testing.json")  # firmwares, screens and devices, for the testing pages
    (out / "testing-sample.json").write_text(json.dumps(sample.threads()), "utf-8")
    return len(rows)


if __name__ == "__main__":
    from .ci import records
    print(make(ROOT, sys.argv[1], records()[0]), "ports and runtimes")
