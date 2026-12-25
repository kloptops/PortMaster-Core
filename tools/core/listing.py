"""What devices read: ports.json and the zips of pictures, in PortMaster-New's format.

records.json remembers, for every zip we've released, its checksum, address and build hash. A port whose build hash hasn't
changed keeps its record, so its zip isn't touched and nobody is told to update."""
import json
import pathlib

from .build import write_zip
from .unit import Problem, every, file_hash

PER_ZIP = 100


def groups(records, ports):
    """Which images.NNN.zip each port's picture is in: about a hundred to a zip, by the day they were added, so old zips rarely change"""
    out, group, count, last = {}, 0, 0, ""
    for name in sorted(ports, key=lambda n: (records[n + ".zip"]["date_added"], n)):
        day = records[name + ".zip"]["date_added"]
        if count >= PER_ZIP and day != last:
            group, count = group + 1, 0
        out[name] = group
        count, last = count + 1, day
    return out


def add(records, name, path, release, base_url, today, **more):
    """Records a file of this release. Returns True if it's new or changed."""
    md5 = file_hash(path, kind="md5")
    old = records.get(name, {})
    if old.get("md5") == md5:
        old.update(more, sha256=file_hash(path))
        return False
    records[name] = {"date_added": old.get("date_added", today), "date_updated": today, "md5": md5, "sha256": file_hash(path), "size": path.stat().st_size,
                     "release_id": release, "url": f"{base_url}/{release}/{path.name.replace(' ', '.')}", **more}
    return True


def needs_zip(u, records):
    """None if the released zip is still right, else why not"""
    old = records.get(u.outputs()[0])
    if not old:
        return "new"
    return None if old.get("build_hash") == u.build_hash() else "changed"


def make(root, records, built, release, base_url, today, out):
    """built: {unit id: (folder, build.json)} of the zips to release now. Writes this release's files to `out`; returns a summary."""
    out, summary = pathlib.Path(out), {"zips": [], "listing": [], "waiting": []}
    out.mkdir(parents=True, exist_ok=True)
    listed, infos, runtimes = [], {}, []
    for u in every(root):
        why = needs_zip(u, records)
        if why and u.id in built:
            folder, about = built[u.id]
            if about["build_hash"] != u.build_hash():
                raise Problem(f"the build of {u.id} isn't of what's here now")
            for name in about["files"]:
                source = pathlib.Path(folder) / name
                if file_hash(source) != about["files"][name]["sha256"]:
                    raise Problem(f"{name} isn't the file that was tested")
                (out / name).write_bytes(source.read_bytes())
                add(records, name, out / name, release, base_url, today)
                records[name].update(build_hash=about["build_hash"], compiled=bool(about.get("compiled")), **({"recipe": about["recipe"], "made": about["made"]} if about.get("recipe") else {}))
                summary["zips"].append(name)
        elif why:
            summary["waiting"].append(u.id)
        if u.kind == "ports" and f"{u.name}.zip" in records:
            listed.append(u)
            infos[u.name] = u.info()
        elif u.kind == "runtimes" and f"{u.name}.squashfs" in records:
            runtimes.append(u)

    ports = {}
    for u in sorted(listed, key=lambda u: infos[u.name]["attr"]["title"].casefold()):
        r = records[f"{u.name}.zip"]
        ports[f"{u.name}.zip"] = {**infos[u.name], "source": {k: r[k] for k in ("date_added", "date_updated", "md5", "release_id", "size", "url")}}

    pictures, xml = {}, {}
    in_group = groups(records, [u.name for u in listed])
    for u in listed:
        shot = infos[u.name]["attr"]["image"]["screenshot"]
        main = u.dirs(infos[u.name])[0]
        if shot:
            pictures[f"{u.name}.{shot}"] = (u.path / shot, in_group[u.name])
        for p in u.path.iterdir():
            if p.name.lower() == "gameinfo.xml" or p.name == shot or p.name in infos[u.name]["attr"]["image"]["covers"]:
                xml[f"{main}/{p.name}"] = p
    utils = {"gameinfo.zip": xml, "images.zip": {n: p for n, (p, _) in pictures.items()}}
    for g in range(max(in_group.values(), default=-1) + 1):
        utils[f"images.{g:03d}.zip"] = {n: p for n, (p, i) in pictures.items() if i == g}
    entries = {}
    for name, files in utils.items():
        write_zip(files, out / name)
        if add(records, name, out / name, release, base_url, today):
            summary["listing"].append(name)
        else:
            (out / name).unlink()
        r = records[name]
        entries[name] = {"name": name, "md5": r["md5"], "size": r["size"], "url": r["url"]}
        if name.startswith("images.") and name != "images.zip":
            entries[name]["images"] = sorted(files)
    for u in runtimes:
        i = u.info()
        for arch in i["arch"]:
            f = u.file_name(arch)
            if f in records:
                r = records[f]
                entries[f] = {"name": i["name"], "runtime_name": f"{u.name}.squashfs", "runtime_arch": arch, "md5": r["md5"], "size": r["size"], "url": r["url"]}
    listing = {"ports": ports, "utils": dict(sorted(entries.items()))}
    (out / "ports.json").write_text(json.dumps(listing, indent=2) + "\n")
    (out / "records.json").write_text(json.dumps(records, indent=1, sort_keys=True) + "\n")
    return summary
