"""The details people read: the texts in port.json, and gameinfo.xml, which fills in the device's own menu. pmcheck looks at these too, but
not at the markdown texts (the website shows those, devices the plain ones), nor at more than one <game>."""
import re
import xml.etree.ElementTree as ET

TAG = re.compile(r"</?([a-z][\w-]*)[^<>\n]*>", re.I)
GENERATOR = "https://portmaster.games/tools/json-generator/"


def words(text):
    return set(re.findall(r"\w{3,}", re.sub(r"\]\([^)]*\)|https?://\S+", " ", text.lower())))


def port_json(raw, bad):
    attr = raw.get("attr") if isinstance(raw.get("attr"), dict) else {}
    kinds = ("free", "full", "demo", "paid")
    if not attr.get("availability"):
        bad("port.json", "availability isn't filled in", "full: everything is in the port. demo: a demo is. free: the player adds files that are free. paid: the player adds files they bought.", "WARN")
    elif attr["availability"] not in kinds:
        bad("port.json", f"availability is {attr['availability']!r}", f"It's one of {', '.join(kinds)}.")
    text = {k: attr.get(k) for k in ("desc", "inst", "desc_md", "inst_md")}
    for k, v in text.items():
        if v is not None and not isinstance(v, str):
            bad("port.json", f"{k} has to be text", f"Make it with {GENERATOR}")
            text[k] = None
        elif v and re.search(r"\\[nrt]", v):
            bad("port.json", f"{k} has \\n in it as two characters, and players would read those", "Press Enter in the generator instead, or write \\n once in the file, not \\\\n.")
    if not (text["desc"] or "").strip():
        bad("port.json", "desc is empty", "A sentence or two about the game: devices show this one, also when there's a desc_md.")
    if not (text["inst"] or "").strip() and not attr.get("rtr"):
        bad("port.json", "inst is empty, and the port isn't ready to run", "Say which files the player needs and where they go.")
    for k in ("desc", "inst"):
        md, plain = text[f"{k}_md"] or "", text[k] or ""
        if not md.strip():
            continue
        loose = re.sub(r"```.*?```|`[^`\n]*`", " ", md, flags=re.S)  # in backticks anything goes
        tags = {t.lower(): m for m, t in ((m[0], m[1]) for m in TAG.finditer(loose))}
        if set(tags) & {"script", "iframe", "object", "embed", "style", "form", "meta", "link", "svg"} or re.search(r"<[^>]*\son\w+\s*=", loose, re.I):
            bad("port.json", f"{k}_md has code for a web page in it", "Only text, lists and links.")
        elif tags:
            bad("port.json", f"{k}_md has {next(iter(tags.values()))}, and the website hides that: it looks like HTML", "Put `backticks` around it.", "WARN")
        for link in re.findall(r"\]\(\s*<?([^)\s>]*)", loose):
            if not re.match(r"(https?|steam)://", link):
                bad("port.json", f"{k}_md has a link that goes nowhere: {link[:60]!r}", "Write the whole address, with https://")
        if loose.count("**") % 2 or md.count("```") % 2:
            bad("port.json", f"{k}_md has a ** or ``` that's never closed", "Look at the preview in the generator.", "WARN")
        mine, other = words(md), words(text["inst" if k == "desc" else "desc"] or "")
        same = lambda w: len(mine & w) / max(1, len(mine))
        if len(mine) >= 5 and len(other) >= 5 and same(other) > .5 and same(words(plain)) < .2:
            bad("port.json", f"{k}_md has the {'instructions' if k == 'desc' else 'description'} in it", f"The website shows it as the {'description' if k == 'desc' else 'instructions'}.")
        elif len(words(plain)) >= 5 and len(words(plain) & mine) / len(words(plain)) < .1:
            bad("port.json", f"{k}_md says something else than {k}", f"The website shows {k}_md, devices show {k}: tell people the same.", "WARN")


def gameinfo(path, scripts, dirs, there, bad):
    """there: the names beside the script, and what's in the port's folder"""
    f = path.name
    try:
        root = ET.fromstring(path.read_bytes())
    except (ET.ParseError, ValueError, LookupError) as e:
        return bad(f, f"can't be read: {e}", "An & has to be written as &amp;amp; and every <tag> needs its </tag>.".replace("&amp;amp;", "&amp;"))
    games = root.findall("game")
    if not games:
        return bad(f, "has no <game> in it", "It looks like <gameList><game>...</game></gameList>.")
    get = lambda g, t: (g.findtext(t) or "").strip()
    found = {re.sub(r"^\./", "", get(g, "path")): g for g in games}
    for p in found:
        if p not in scripts:
            near = next((s for s in scripts if s.lower().removesuffix(".sh") == p.lower().removesuffix(".sh")), None)
            bad(f, f"<path> is {p!r}, and there's no script called that", f"<path>./{near}</path>: capitals and .sh count." if near else f"The scripts are: {', '.join(scripts)}.")
    for s in scripts:
        if s not in found:
            bad(f, f"has no <game> for {s!r}", "Without one, the device's menu only shows the file's name.")
    for p, g in list(found.items())[1:]:  # pmcheck looks at the first
        empty = [t for t in ("name", "image", "desc", "developer", "releasedate", "genre") if not get(g, t)]
        if empty:
            bad(f, f"{p}: nothing in " + ", ".join(f"<{t}>" for t in empty), "Fill it in like the first <game>.", "ERROR" if "name" in empty else "WARN")
        if get(g, "releasedate") and not re.match(r"^\d{8}T\d{6}\Z", get(g, "releasedate")):
            bad(f, f"{p}: <releasedate> is {get(g, 'releasedate')!r}", "Write it like 19970930T000000.", "WARN")
        image = re.sub(r"^\./", "", get(g, "image"))
        if image and (image.split("/")[0] not in dirs or image.split("/", 1)[-1] not in there):
            bad(f, f"{p}: <image> is {image!r}, which isn't there", f"Like ./{dirs[0] if dirs else 'mygame'}/screenshot.png.")
