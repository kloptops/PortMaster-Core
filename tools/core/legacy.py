"""Legacy entries: ports and runtimes that still live in PortMaster-New.

    python3 -m core.legacy --new CLONE [--core FOLDER] [NAME... | --all]

CLONE is a checkout of PortMaster-New. For each port this writes ports/<name>/ (the files beside the port's folder, plus a source.toml that
points back to PortMaster-New at CLONE's commit) and a record of the zip players have today: its address in PortMaster-New's release and
its checksum. So nothing is downloaded, rebuilt or updated by the move. A port stops being legacy when somebody next sends it."""
import argparse
import json
import pathlib
import subprocess
import urllib.request

from . import layout, send, unit

OLD = "https://github.com/PortsMaster/PortMaster-New"
KEEP = ("date_added", "date_updated", "md5", "release_id", "size", "url")


def port(name, clone, commit, root):
    old, u = unit.Port(name, clone), unit.Port(name, root)
    layout.lay_out(old, u.path, pathlib.Path(root) / ".work/cache")
    (u.path / "source.toml").write_text(send.source_text({"repo": OLD, "commit": commit}, []))
    return u


def runtime(name, theirs, root):
    """theirs: PortMaster-New's entries for it, one for each architecture"""
    u = unit.Runtime(name, root)
    u.path.mkdir(parents=True, exist_ok=True)
    main = f"{name}.squashfs"
    info = {"name": theirs[main]["name"], "default": theirs[main]["runtime_arch"], "arch": [e["runtime_arch"] for e in theirs.values()]}
    odd = {e["runtime_arch"]: f for f, e in theirs.items() if f not in (main, f"{name}.{e['runtime_arch']}.squashfs")}
    (u.path / "runtime.json").write_text(json.dumps({**info, **({"files": odd} if odd else {})}, indent=2) + "\n")
    return u


def main():
    p = argparse.ArgumentParser()
    p.add_argument("names", nargs="*"); p.add_argument("--all", action="store_true"); p.add_argument("--new", required=True); p.add_argument("--core", default=str(unit.ROOT))
    p.add_argument("--listing", default=f"{OLD}/releases/latest/download/ports.json"); p.add_argument("--status", default=f"{OLD}/releases/latest/download/ports_status.json")
    a = p.parse_args()
    read = lambda where: json.load(urllib.request.urlopen(where) if where.startswith("https:") else open(where))
    theirs, status = read(a.listing), read(a.status)
    commit = subprocess.run(["git", "-C", a.new, "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
    root, f = pathlib.Path(a.core), pathlib.Path(a.core) / "tools/legacy-records.json"
    records = json.loads(f.read_text()) if f.is_file() else {}
    by_runtime = {}
    for n, e in theirs["utils"].items():
        if n.endswith(".squashfs"):
            by_runtime.setdefault(e["runtime_name"][:-9], {})[n] = e
    wanted = {n[:-4] for n in theirs["ports"]} | set(by_runtime) if a.all else set(a.names)
    for name in sorted(wanted):
        moved = lambda u: u.exists and (u.pin() and u.pin().get("repo") != OLD)
        if name in by_runtime and moved(unit.Runtime(name, root)) or f"{name}.zip" in theirs["ports"] and moved(unit.Port(name, root)):
            print(f"left {name} alone: it has moved here already")
            continue
        if name in by_runtime:  # rlvm is both
            u = runtime(name, by_runtime[name], root)
            for n in by_runtime[name]:
                records[n] = {**{k: status[n][k] for k in KEEP if k in status[n]}, "url": by_runtime[name][n]["url"], "build_hash": u.build_hash(), "compiled": False}
        if f"{name}.zip" in theirs["ports"]:
            if not (pathlib.Path(a.new) / "ports" / name).is_dir():
                print(f"skipped {name}: it isn't in {a.new}")
                continue
            try:
                u = port(name, a.new, commit, root)
                records[f"{name}.zip"] = {**{k: theirs["ports"][f"{name}.zip"]["source"][k] for k in KEEP}, "build_hash": u.build_hash(), "compiled": False}
            except (unit.Problem, OSError) as e:
                print(f"skipped {name}: {e}")
        elif name not in by_runtime:
            print(f"PortMaster has no port or runtime called {name}")
    f.parent.mkdir(exist_ok=True)
    f.write_text(json.dumps(records, indent=1, sort_keys=True) + "\n")
    print(f"{len(wanted)} entries, pointing at {OLD} {commit[:10]}")


if __name__ == "__main__":
    main()
