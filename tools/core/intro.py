"""The top of a pull request that the "send a port" form opened: what this is, for people who have never seen it. `facts` reads the port,
`text` writes it. It's made again at every check, so it's always about the port as it is now; what the porter wrote below it stays."""
import re
from urllib.parse import quote

from .gh import REPO, SERVER, plain
from .unit import IMAGES

START, END = "<!-- port -->", "<!-- /port -->"
FILES = {"full": "Ready to play: everything is in the port", "demo": "A demo is in the port", "free": "Players add files that are free to get", "paid": "Players add the game they bought"}
ARCH = {"aarch64": "64-bit ARM", "armhf": "32-bit ARM", "x86_64": "x86_64"}
NEEDS = {"power": "a fast device", "analog_1": "an analog stick", "analog_2": "two analog sticks", "opengl": "OpenGL", "!lowres": "a screen bigger than 480x320"}


def facts(u):
    info = u.info()
    if u.kind != "ports":
        return {"arch": u.arches()}
    a = info["attr"]
    words = lambda v: [str(x) for x in v if x] if isinstance(v, list) else [str(v)] if v else []
    stores = [(str(s.get("name") or "Store"), str(s.get("gameurl") or s.get("url") or "")) for s in a.get("store") or [] if isinstance(s, dict)]
    readme = next((p for p in u.path.iterdir() if p.name.lower() == "readme.md"), None)
    return {"by": words(a.get("porter")), "genres": words(a.get("genres")), "about": str(a.get("desc_md") or a.get("desc") or "")[:3000],
            "do": str(a.get("inst_md") or a.get("inst") or "")[:3000], "files": str(a.get("availability") or "").lower(), "arch": words(a.get("arch")),
            "glibc": str(a.get("min_glibc") or ""), "needs": words(a.get("reqs")), "runtime": [r.removesuffix(".squashfs") for r in words(a.get("runtime"))],
            "stores": [s for s in stores if re.fullmatch(r"https?://[^\s<>()\[\]\"'`\\|]+", s[1])][:6],
            "pictures": sorted((p.name for p in u.path.iterdir() if p.is_file() and IMAGES.match(p.name)), key=lambda n: (n.lower().startswith("cover"), n))[:4],
            "readme": readme.read_text("utf-8", "replace")[:6000] if readme else ""}


def text(unit_id, f, sha, link, repo=None):
    """f: from facts(). link: where the whole port can be read. repo: where the pictures are, if that isn't here"""
    def said(s):
        s = plain(s.replace("\r", "").strip(), lines=True)
        for fence in ("```", "~~~"):  # one that isn't closed would swallow everything after it
            s += f"\n{fence}" if len(re.findall(rf"^\s*{fence}", s, re.M)) % 2 else ""
        return s

    cell = lambda s: plain(s).replace("|", "\\|")
    out = []
    if f.get("pictures"):
        at = f"{SERVER}/{repo or REPO}/raw/{sha}/{quote(unit_id)}/"
        out += [" ".join(f'<img src="{at}{quote(n)}" width="{49 if len(f["pictures"]) > 1 else 70}%" alt="{n.split(".")[0].lower()}">' for n in f["pictures"]), ""]
    if f.get("about"):
        out += ["\n".join(f"> {l}".rstrip() for l in said(f["about"]).split("\n")), ""]
    arch = ", ".join(ARCH.get(a, cell(a)) for a in f.get("arch", [])) or ("Whatever its runtime works on" if f.get("runtime") else "All")
    rows = [("Ported by", cell(", ".join(f.get("by", [])))), ("Genre", cell(", ".join(f.get("genres", [])))), ("Game files", FILES.get(f.get("files"), "")),
            ("Get the game", ", ".join(f"[{cell(n)}]({url})" for n, url in f.get("stores", []))),
            ("Runtime", cell(", ".join(f.get("runtime", [])))), ("Devices", arch + (f", glibc {cell(f['glibc'])} or newer" if f.get("glibc") else "")),
            ("Needs", cell(", ".join(" or ".join(NEEDS.get(x, x) for x in n.split("|")) for n in f.get("needs", [])))), ("All its files", f"[Look inside]({link})" if link else "")]
    out += ["| | |", "|---|---|", *[f"| **{k}** | {v} |" for k, v in rows if v], ""]
    if f.get("do"):
        out += ["**What players have to do**", "", said(f["do"]), ""]
    if f.get("readme"):
        out += ["<details><summary>Its README, with the controls</summary>", "", said(f["readme"]), "", "</details>", ""]
    return "\n".join([START, *out, END])


def put(body, new):
    """The pull request's text with the new introduction in it, instead of the old one"""
    if START in body and END in body.split(START, 1)[1]:
        before, rest = body.split(START, 1)
        return before + new + rest.split(END, 1)[1]
    return f"{new}\n\n{body}"
