"""GitHub, through its own `gh` program (already on GitHub's machines)"""
import json
import os
import re
import subprocess

from .unit import Problem

REPO = os.environ.get("GITHUB_REPOSITORY", "kloptops/PortMaster-Core")
SERVER = os.environ.get("GITHUB_SERVER_URL", "https://github.com")


def gh(*args, data=None, ok404=False):
    done = subprocess.run(["gh", *map(str, args)], input=data, capture_output=True, text=True)
    if done.returncode:
        if ok404 and "404" in done.stderr:
            return None
        raise Problem(f"gh {' '.join(map(str, args))[:200]}: {done.stderr.strip()[:500]}")
    return done.stdout


def api(path, method="GET", ok404=False, **fields):
    args = ["api", path, "-X", method]
    out = gh(*args, *(["--input", "-"] if fields else []), data=json.dumps(fields) if fields else None, ok404=ok404)
    return json.loads(out) if out and out.strip() else None


def pages(path):
    out = gh("api", path + ("&" if "?" in path else "?") + "per_page=100", "--paginate", "--slurp")
    return [x for page in json.loads(out) for x in page]


def newest(releases):
    """Newest first. GitHub sorts releases by day, and those of one day by name: there build-9 comes before build-11"""
    return sorted(releases or [], key=lambda r: r.get("published_at") or "", reverse=True)


def plain(text, lines=False):
    """Other people's text inside our comments: no pings, no hidden html. Unless `lines`, also nothing that could pass for our own words:
    no headings, no links with another name on them."""
    text = re.sub(r"<(?=[!/a-zA-Z])", "&lt;", str(text).replace("@", "@\u200b"))
    return text if lines else re.sub(r"\](?=[(\[:])", "]\u200b", re.sub(r"[\s\u2028\u2029\u202a-\u202e\u2066-\u2069]+", " ", text))


def hidden(text, key="core"):
    """The facts we keep in a comment or release note, out of sight"""
    m = re.search(rf"<!-- {key}: (.*?) -->", text or "", re.S)
    try:
        return json.loads(m[1]) if m else {}
    except ValueError:
        return {}


def hide(facts, key="core"):
    return f"<!-- {key}: {json.dumps(facts).replace('--', '-\\u002d').replace('@', '\\u0040')} -->"  # nobody gets a message because of what's hidden


def output(**values):
    with open(os.environ.get("GITHUB_OUTPUT", "/dev/stdout"), "a") as f:
        for k, v in values.items():
            if isinstance(v, str) and re.search(r"[\r\n]", v):
                raise Problem(f"{k} has a line break in it")
            f.write(f"{k}={v if isinstance(v, str) else json.dumps(v)}\n")


def summary(text):
    with open(os.environ.get("GITHUB_STEP_SUMMARY", "/dev/stdout"), "a") as f:
        f.write(text + "\n")
