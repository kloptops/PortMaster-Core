"""What the workflows in .github/workflows run: python3 -m core.ci COMMAND

Jobs that can write (comments, releases) never run anything from a pull request. Jobs that do run a port's build.sh have no secrets
and a read-only token, and what they hand over is checked again here."""
import argparse
import collections
import datetime
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import time

from urllib.parse import quote

from . import build as builder, check as checker, data, intro, layout, listing, portal, send, tested
from .gh import REPO, SERVER, api, gh, hidden, hide, newest, output, pages, plain, summary
from .unit import KINDS, LISTING, SHA1, Problem, every, file_hash, names_taken, problems, unit

HERE = pathlib.Path(__file__).resolve().parents[2]
BUILD, TESTED, LISTING, NEW, RUNTIME, FIXES = "build", "tested", "listing only", "new port", "runtime", "needs fixes"
MARK = "core"
OLD = "https://github.com/PortsMaster/PortMaster-New/"
ENOUGH = 0  # crew members who have to approve a pull request. 2 when the crew starts using this: one person is trying it out now
MANY, MOST = 12, 80  # more ports than this in one pull request get a line each; more than that is refused
COLOR = {"ERROR": "❌", "WARN": "⚠️", "INFO": "ℹ️"}


def now():
    return datetime.datetime.now(datetime.timezone.utc)


# --- records: what's released now -------------------------------------------------------------------------------------

def records():
    """records.json of the latest release, plus legacy entries added since: those have the zip PortMaster-New released"""
    legacy = json.loads((HERE / "tools/legacy-records.json").read_text())
    d = pathlib.Path(os.environ.get("RUNNER_TEMP", "/tmp")) / "latest"
    d.mkdir(exist_ok=True)
    latest = api(f"repos/{REPO}/releases/latest", ok404=True)
    if not latest:
        return legacy, None
    gh("release", "download", latest["tag_name"], "-R", REPO, "-p", "records.json", "-p", "ports.json", "-D", d, "--clobber")
    now = json.loads((d / "records.json").read_text())
    # While PortMaster-New still releases, legacy entries follow it: what it released last counts, not what we listed last
    now.update({n: r for n, r in legacy.items() if n not in now or now[n]["url"].startswith(OLD)})
    return now, json.loads((d / "ports.json").read_text())


# --- a pull request ---------------------------------------------------------------------------------------------------

def pr_info(number):
    pr = api(f"repos/{REPO}/pulls/{number}")
    asked = None  # when the build label was last put on: doing that again means "make it again"
    if BUILD in [l["name"] for l in pr["labels"]]:
        asked = max((e["created_at"] for e in pages(f"repos/{REPO}/issues/{number}/events") if e["event"] == "labeled" and e["label"]["name"] == BUILD), default=None)
    return {"asked": asked, "number": pr["number"], "sha": pr["head"]["sha"], "open": pr["state"] == "open", "author": pr["user"]["login"], "body": pr["body"] or "",
            "head_repo": (pr["head"]["repo"] or {}).get("full_name", ""), "branch": pr["head"]["ref"], "labels": [l["name"] for l in pr["labels"]], "title": pr["title"], "mergeable": pr.get("mergeable")}


def cmd_pr(a):
    """Which pull request, and which commit of it. After a change we're only told the commit; if a newer one is there, that one's turn comes."""
    number = a.pr or next((p["number"] for p in pages(f"repos/{REPO}/pulls?state=open") if p["head"]["sha"] == a.sha), None)
    pr = pr_info(number) if number else None
    if not pr or not pr["open"]:
        print("no open pull request is at that commit"); return
    output(number=pr["number"], sha=pr["sha"])


def cmd_check(a):
    """Read-only: checks what the pull request changes and says which zips it needs"""
    pr = pr_info(a.pr)
    changes = {f["filename"]: f for f in pages(f"repos/{REPO}/pulls/{a.pr}/files")}
    names = list(changes)
    ids = sorted({"/".join(n.split("/")[:2]) for n in names if re.match(r"^(ports|runtimes|includes)/[^/]+/", n)})
    other = sorted(n for n in names if not re.match(r"^(ports|runtimes|includes)/[^/]+/", n))
    known, _ = records()
    units = []
    texts = [n for n in names if n not in other]
    if len(ids) > MANY and not other and all(n.count("/") == 2 and LISTING.match(n.split("/")[2]) for n in texts):
        many = only_texts(ids, a.pr_dir, known, {n: f["status"] for n, f in changes.items()})
        if many:  # nobody gets a new zip: a better description for a thousand ports is one pull request
            units, ids = [many], []
    if len(ids) > MOST:  # GitHub has limits on how long a comment is, and so have people
        units.append({"id": ids[0], "title": "Too many at once", "findings": [{"level": "ERROR", "file": "", "line": 0, "message": f"this changes {len(ids)} ports", "fix": f"Split it into pull requests of at most {MOST}.", "rule": "layout"}], "zip": None})
        ids = []
    for i in ids:
        try:
            u, old = unit(i, a.pr_dir), unit(i, HERE)
        except Problem as e:
            units.append({"id": i, "findings": [{"level": "ERROR", "file": "", "line": 0, "message": str(e), "fix": "", "rule": "layout"}], "zip": None})
            continue
        if not u.exists:
            units.append({"id": i, "removed": True, "findings": [], "zip": None})
            continue
        links = [p for p in (u.path.parent, u.path, *u.path.rglob("*")) if p.is_symlink()]
        if links:  # nothing below may follow those
            units.append({"id": i, "findings": [{"level": "ERROR", "file": links[0].name, "line": 0, "message": "is a link, and links don't survive SD cards", "fix": "Put the real file there.", "rule": "layout"}], "zip": None})
            continue
        found, full = checker.check(u, a.pr_dir, entry=True)
        info = {"id": i, "findings": found, "new": not old.exists, "zip": None, "compiled": bool(full and full.compiled)}
        try:
            info["build_hash"] = u.build_hash()
            info["zip"] = listing.needs_zip(u, known)
            info["title"] = u.info()["attr"]["title"] if u.kind == "ports" else u.info()["name"]
            info["runtimes"] = (u.info()["attr"]["runtime"] or []) if u.kind == "ports" else []
            info.update(review(old, u, HERE))
            info["intro"] = intro.facts(u)
            info["was_compiled"] = old.exists and old.compiled
            if not info["zip"] and old.exists:  # only texts and pictures change, so only those have to be right
                for f in found:
                    if f["level"] != "INFO" and f"{i}/{f['file']}" not in changes:
                        f.update(level="INFO", fix=f"This pull request doesn't touch it, so it doesn't hold anything up. {f['fix']}".strip())
        except Problem:
            pass  # already among the findings
        units.append(info)
    pathlib.Path(a.out).write_text(json.dumps({"sha": pr["sha"], "units": units, "other": other}))
    # The build label counts for what people could read when it was added: what our comment is already about. If anything that would be
    # built has changed since, the label goes (see cmd_report), so new code never gets built on an old label.
    _, state = sticky(a.pr)
    matrix = unbuilt(units, {**state, "asked": pr["asked"]})
    go = matrix and BUILD in pr["labels"] and not unread(units, state)
    reuse = reusable(matrix, a.pr_dir, known) if go else {}
    wholes = {i: builder.whole(unit(i, a.pr_dir), pathlib.Path(a.pr_dir) / ".work/whole" / i, pathlib.Path(a.pr_dir) / ".work/cache") for i in matrix} if go else {}
    # Our own copy first (data.py): then this runs again and builds from that. A pull request from somebody's fork can't be changed by us.
    away = [i for i in matrix if data.repos() and not data.ours(unit(i, a.pr_dir))] if go and os.environ.get("HAS_DATA") and pr["head_repo"] == REPO else []
    if away:
        go, reuse, wholes = False, {}, {}
    output(copy=away, matrix=matrix, build="true" if go else "false", reuse=reuse, compile=to_compile(wholes.values(), reuse))
    for u in units:
        print(u["id"], "|", "zip: " + str(u["zip"]), "|", checker.words(u["findings"]))


def only_texts(ids, root, known, status):
    """One entry for a pull request that only changes texts and pictures of lots of ports, or None if some of them need a new zip"""
    taken, bad, titles = names_taken(root), [], []
    for i in ids:
        try:
            u = unit(i, root)
            if not u.exists or u.kind != "ports" or not unit(i, HERE).exists or any(p.is_symlink() for p in u.path.rglob("*")) or listing.needs_zip(u, known):
                return None
            for level, file, message, fix in problems(u, root, True, taken):
                if level != "INFO" and f"{i}/{file}" in status:
                    bad.append({"level": level, "file": f"{u.name}/{file}", "line": 0, "message": message, "fix": fix, "rule": "layout"})
            titles.append(u.info()["attr"]["title"])
        except Problem as e:
            bad.append({"level": "ERROR", "file": i, "line": 0, "message": str(e), "fix": "", "rule": "layout"})
    kinds = collections.Counter(n.split("/")[2] for n in status)
    return {"id": f"{len(ids)} ports", "title": f"The texts of {len(ids)} ports", "zip": None, "new": False, "findings": sorted(bad, key=lambda f: ("ERROR", "WARN").index(f["level"]))[:60],
            "files": kinds.most_common(6), "whole": ""}


def review(old, u, root):
    """What somebody who reviews this should know first. old is the entry as it is on main."""
    before, after = (old.source() if old.exists else {}), u.source()
    diff = layout.differences(old.path if old.exists else None, u.path)
    known = {}  # programs other ports have too: the same Android library is in hundreds
    for f in (pathlib.Path(root) / "ports").glob(f"*/{layout.FILES}"):
        if f.parent.name != u.name:
            for n, (_, kind, mark) in layout.read_list(f.parent).items():
                if "program" in kind:
                    known.setdefault(mark, set()).add(f.parent.name)
    rows = {k: [[n, kind, len(known.get(mark, ())), size] for n, kind, mark, size in v if layout.matters(kind) or "NOT LOOKED" in kind or k == "removed" and "program" in kind][:40] for k, v in diff.items()}
    readable = lambda e: {p.relative_to(e.path).as_posix(): file_hash(p) for p in e.files() if e.rel(p) not in layout.OURS} if e.exists else {}
    a, b = readable(old), readable(u)
    engines = []
    was, now = (old.recipe() if old.exists else {}), u.recipe()
    for group in ("source", "get"):
        for name, s in now.get(group, {}).items():
            o = was.get(group, {}).get(name, {})
            if "git" in s and s.get("rev") != o.get("rev"):
                web = s["git"].removesuffix(".git")
                same = o.get("git") == s["git"] and "github.com" in web
                engines.append([name, f"{web}/compare/{o['rev']}...{s['rev']}" if same else f"{web}/tree/{s['rev']}" if "github.com" in web else web, "changes" if same else "new"])
            elif "url" in s and s.get("sha256") != o.get("sha256"):
                engines.append([name, s["url"], "new"])
    out = {"owners": before.get("owners", []), "owners_now": after.get("owners", []), "from": old.origin() if old.exists else "", "to": u.origin(),
           "rows": rows, "counts": {k: len(v) for k, v in diff.items()}, "engines": engines, "online": now.get("online", "") if now.get("online") != was.get("online") else "", "includes": now.get("include", []) if now.get("include") != was.get("include") else [],
           "look": [list(x) for x in layout.worth_a_look(old.path if old.exists else None, u.path)][:25],
           "readable": {"added": sorted(b.keys() - a.keys())[:60], "removed": sorted(a.keys() - b.keys())[:60], "changed": sorted(n for n in a.keys() & b.keys() if a[n] != b[n])[:60]}}
    if after.get("repo"):
        # the pinned copy: when only texts changed since, those are here
        web, at = after["repo"].removesuffix(".git"), after["commit"]
        out.update(whole=f"{web}/tree/{at}/{u.id}", at=f"{web}/blob/{at}/{u.id}")
    else:
        out["whole"] = after.get("zip", "")
    return out


def review_lines(u, pr, state):
    """The part of the comment about one port: what matters first"""
    first, also, code = [], [], lambda n: "`" + plain(n).replace("`", "'") + "`"
    tell = lambda r: code(r[0]) + f" ({r[1]}, {r[3]})" + (f", the same one as in {r[2]} other port{'' if r[2] == 1 else 's'}" if r[2] else "")
    if u.get("new"):
        first.append("🆕 **New " + {"runtimes": "runtime", "includes": "include"}.get(u["id"].split("/")[0], "port") + ":** nobody has looked at any of it yet")
    who = lambda names: plain(", ".join(names)) or "nobody"
    if not u.get("new") and u.get("owners") != u.get("owners_now"):
        first.append(f"👤 **{'Adopted: it had no owner' if not u.get('owners') else 'New owner: ' + who(u['owners'])} → {who(u.get('owners_now', []))}**")
    elif u.get("owners") and pr["author"] not in u["owners"] and state.get("sender") not in u["owners"]:
        first.append(f"👤 Not from its owner ({who(u['owners'])}): ask them to look")
    if u.get("from") and u["from"] != u.get("to"):
        first.append(f"📦 **Comes from somewhere else now:** {plain(u['from'])} → {plain(u['to'])}")
    if u.get("compiled") and not u.get("was_compiled"):
        first.append("🔨 **Compiled from source by PortMaster**" + ("" if u.get("new") else ", which it wasn't before") + ". Its `build.sh` and patches run on GitHub: read them")
    elif u.get("was_compiled") and not u.get("compiled"):
        first.append("⚠️ **Was compiled from source, and this takes that away**")
    for name, link, kind in u.get("engines", []):
        first.append(f"🔧 **{plain(name)}:** " + (f"[what changed in it]({link})" if kind == "changes" else f"[the source it uses]({link})"))
    if u.get("online"):
        first.append(f"🌐 **Downloads things while it compiles,** so what's in it isn't all pinned. The porter says why: {plain(u['online'])}")
    if u.get("includes"):
        also.append("includes " + ", ".join(code(n) for n in u["includes"]))
    if u.get("files"):
        also.append("changes " + ", ".join(f"{n} × {code(f)}" for f, n in u["files"]))
    rows = u.get("rows", {})
    for kind, word in (("added", "New"), ("changed", "Changed")):
        mine = rows.get(kind, [])
        odd = [r for r in mine if "NOT LOOKED" in r[1]]
        programs = [r for r in mine if "program" in r[1] and r not in odd]
        known, others = [r for r in programs if r[2] >= 3], [r for r in programs if r[2] < 3]
        scripts = [r for r in mine if r[1] == "script"]
        if odd:
            first.append("❓ **Can't be looked into:** " + ", ".join(tell(r) for r in odd[:8]))
        if others:
            first.append(f"⚠️ **{word} program{'s' if len(others) > 1 else ''}, not made by us:** " + ", ".join(tell(r) for r in others[:8]) + (f" and {len(others) - 8} more" if len(others) > 8 else ""))
        if known:
            also.append(f"{word.lower()}, but well known: " + ", ".join(tell(r) for r in known[:4]) + (f" and {len(known) - 4} more" if len(known) > 4 else ""))
        if scripts:
            first.append(f"📜 **{word} script{'s' if len(scripts) > 1 else ''} inside an archive or too big to show:** " + ", ".join(code(r[0]) for r in scripts[:8]) + (f" and {len(scripts) - 8} more" if len(scripts) > 8 else ""))
    if u.get("look"):
        base = f"{SERVER}/{REPO}/blob/{state['sha']}/{u['id']}"
        first.append("👀 **Lines to read closely:**" + "".join(f"<br>[{plain(n)}:{i}]({base}/{quote(n)}#L{i}) {why}: {code(l[:90].replace('`', chr(39)))}" for n, i, l, why in u["look"][:10]) + (f"<br>and {len(u['look']) - 10} more" if len(u["look"]) > 10 else ""))
    r, c = u.get("readable", {}), u.get("counts", {})
    if not u.get("new"):
        for k, word in (("changed", "changed"), ("added", "new"), ("removed", "gone")):
            if r.get(k):
                also.append(f"{word}: " + ", ".join(code(n) for n in r[k][:12]) + (f" and {len(r[k]) - 12} more" if len(r[k]) > 12 else ""))
        total = {k: c.get(k, 0) for k in ("changed", "added", "removed")}
        if any(total.values()):
            also.append(f"other files, in `files.txt`: {total['changed']} changed, {total['added']} new, {total['removed']} gone")
    out = ["**Look at these first**", *[f"- {x}" for x in first]] if first else ["Nothing that needs special care."]
    if also:
        out += ["", "**Also**" + ("" if u.get("new") else ", compared with what PortMaster has now"), *[f"- {x}" for x in also]]
    return [*out, ""]


def unbuilt(units, state):
    """The units that need a zip and have none yet: for what's in the pull request now, made since the label was last put on"""
    have = lambda u: state.get("builds", {}).get(u["id"], {})
    return [u["id"] for u in units if u.get("zip") and (have(u).get("build_hash") != u.get("build_hash") or have(u).get("asked") != state.get("asked"))]


def to_compile(units, reuse=()):
    """One job for each architecture of each unit that has to be compiled, on a machine that suits it"""
    return [{"unit": u.id, "arch": a, "name": f"{u.kind}-{u.name}-{a}", "on": "ubuntu-24.04-arm" if u.recipe().get("native") and a == "aarch64" else "ubuntu-24.04"}
            for u in units if u.compiled and u.id not in reuse for a in u.arches()]


def reusable(ids, root, known):
    """Our own earlier builds with the same recipe: what's released, and test builds of any pull request"""
    want, out = {}, {}
    for i in ids:
        try:
            full = builder.whole(unit(i, root), pathlib.Path(root) / ".work/whole" / i, pathlib.Path(root) / ".work/cache")
            if full.kind == "ports" and full.recipe_hash():
                want[i] = full.recipe_hash()
        except Problem:
            continue
    for i, recipe in want.items():
        r = known.get(unit(i, root).outputs()[0], {})
        if r.get("recipe") == recipe and r.get("made"):
            out[i] = {"recipe": recipe, "url": r["url"], "sha256": r["sha256"], "made": r["made"]}
    if want.keys() - out.keys():
        for r in newest(pages(f"repos/{REPO}/releases")):
            f = hidden(r["body"], "build")
            i = f.get("unit")
            if r["prerelease"] and r["author"]["login"] == "github-actions[bot]" and i in want and i not in out and f.get("recipe") == want[i] and f.get("made"):
                name = f["files"][0]
                out[i] = {"recipe": want[i], "url": f"{SERVER}/{REPO}/releases/download/{r['tag_name']}/{name}", "sha256": f["sha256"][name], "made": f["made"]}
    return out


def unread(units, state):
    """The units that need a zip and aren't what our last comment was about"""
    said = {u["id"]: u.get("build_hash") for u in state.get("units", [])}
    return [u["id"] for u in units if u.get("zip") and (not u.get("build_hash") or said.get(u["id"]) != u["build_hash"])]


def sticky(number):
    """Our one comment on a pull request, kept up to date"""
    for c in pages(f"repos/{REPO}/issues/{number}/comments"):
        if c["user"]["login"] == "github-actions[bot]" and hidden(c["body"], MARK):
            return c["id"], hidden(c["body"], MARK)
    return None, {}


def finding_lines(found, where, base=""):
    """base: where the whole port can be read, so what's said about a file inside it links to the line"""
    out = []
    for f in found:
        at = f"`{plain(f['file'])}`" + (f" line {f['line']}" if f.get("line") else "") if f["file"] else where
        if base and "/" in f["file"]:
            at = f"[{at}]({base}/{quote(f['file'])}{'#L' + str(f['line']) if f.get('line') else ''})"
        out.append(f"- {COLOR[f['level']]} **{at}**: {plain(f['message'])}" + (f"<br>**Fix:** {plain(f['fix'])}" if f["fix"] else ""))
    return out


def next_step(state, labels):
    """(state of the check, one line for it, what to do next)"""
    need = [u for u in state["units"] if u.get("zip")]
    if state["errors"]:
        n = state["errors"]
        return "failure", f"{n} thing{'' if n == 1 else 's'} to fix", "**Porter:** fix what's marked ❌ below, then update this pull request (see the end of this comment)."
    if not need:
        return agreed(state, "**Crew:** only texts or pictures change, so nobody gets an update prompt. If it reads well, approve it.")
    if unbuilt(need, state) and BUILD in labels:
        return "pending", "Building the zip", f"GitHub is making it now. The link appears here when it's done: about a minute, or longer if it's compiled. [Watch it]({SERVER}/{REPO}/actions/workflows/pull-request.yml)"
    if unbuilt(need, state):
        if state.get("failed"):
            return "failure", "The build failed", f"**Porter:** [the log]({state['failed']}) says why. Fix it and update this pull request. **Crew:** if it was only GitHub having a bad moment, add the `build` label again."
        return "pending", "Waiting for a crew member to add the build label", "**Crew:** read the changes. If nothing looks hostile, add the `build` label and GitHub makes the zip."
    if TESTED not in labels:
        return "pending", "Waiting for testing", "**Testers:** install the build below and say here what you tried it on. **Crew:** tick it above, and add the `tested` label when it's enough."
    return agreed(state, "**Crew:** approve it if you agree. The zip below is the one that ships.")


def agreed(state, todo):
    """The last step: enough of the crew has approved it"""
    if state.get("against"):
        return "pending", f"{plain(state['against'][0])} asked for changes", "Settle that first: they can approve it, or somebody from the crew can dismiss that review."
    more = ENOUGH - len(state.get("approved", []))
    if more > 0:
        return "pending", f"Waiting for {'an approval' if ENOUGH == 1 else f'{more} approvals' if more > 1 else 'one more approval'}", todo
    return "success", "Ready to merge", "**Crew:** merge it. It goes out with the next release."


def approvals(pr, state):
    """(who approved it, who's against). Only the crew counts, and not for a port they sent themselves: GitHub doesn't know, because the bot opened
    the pull request. An approval of an older version counts as long as nothing that ships has changed since."""
    last = {}
    for r in pages(f"repos/{REPO}/pulls/{pr['number']}/reviews"):
        if r["user"] and r["state"] in ("APPROVED", "CHANGES_REQUESTED", "DISMISSED") and r["author_association"] in ("OWNER", "MEMBER", "COLLABORATOR"):
            last[r["user"]["login"]] = r
    own = {pr["author"], state.get("sender")}
    return (sorted(n for n, r in last.items() if r["state"] == "APPROVED" and n not in own and r["commit_id"] in state.get("read", [])),
            sorted(n for n, r in last.items() if r["state"] == "CHANGES_REQUESTED"))


def comment_text(pr, state, status):
    line, todo = status[1], status[2]
    if len(state["units"]) > MANY:
        return many_text(pr, state, status)
    out = [f"### {'✅' if status[0] == 'success' else '❌' if status[0] == 'failure' else '⏳'} {line}", "", todo, ""]
    for u in state["units"]:
        title = plain(u.get("title") or u["id"])
        if u.get("removed"):
            out += [f"#### {title}", "Removed from PortMaster by this pull request.", ""]
            continue
        need = {None: "The zip people have stays the same: nobody is asked to update.", "new": "It needs a zip.", "changed": "It needs a new zip."}[u.get("zip")]
        ours = next((r for r in data.repos() if (u.get("whole") or "").startswith(r + "/")), None)
        every_file = (f" Scripts and texts: [Files changed]({SERVER}/{REPO}/pull/{pr['number']}/files), and those are what's used. Everything else: [what changes]({ours}/compare/main...pr-{pr['number']}) "
                      f"or [the whole port]({u['whole']}) in our own copy, where scripts and texts can be older.") if ours and not pr.get("merged") else f" [The whole port]({u['whole']})" if u.get("whole") else ""
        out += [f"#### {title}", need + every_file, "", *review_lines(u, pr, state)]
        b = state.get("builds", {}).get(u["id"])
        if b and u.get("zip"):
            old = b["build_hash"] != u.get("build_hash")
            files = " and ".join(f"[{n}]({SERVER}/{REPO}/releases/download/{b['tag']}/{n})" for n in b["files"])
            out.append(("~~Old build~~ (the files have changed since): " if old else "📦 **Install this:** ") + files)
            if not old:
                for r in b.get("needs", []):
                    out.append(f"  - needs the runtime [{r['name']}]({r['url']}): put both in PortMaster's `autoinstall` folder")
                if b.get("includes"):
                    out.append(f"  - 🧩 includes {', '.join(plain(n) for n in b['includes'])}, built by PortMaster")
                if b.get("supplied"):
                    out.append(f"  - ⚠️ not built by us: {', '.join(f'`{plain(n)}`' for n in b['supplied'][:6])}{' and more' if len(b['supplied']) > 6 else ''}")
                if b.get("thread"):
                    out.append(f"  - 🧪 {b['people']} {'person' if b['people'] == 1 else 'people'} tried exactly this file: [who, and on what]({b['thread']})")
                if b.get("same_as"):
                    out.append(f"  - 🟰 the same files as the porter's own [test build]({b['same_as']}), so tests of that one count")
            out.append("")
        worst = [f for f in u["findings"] if f["level"] != "INFO"]
        notes = [f for f in u["findings"] if f["level"] == "INFO"]
        if worst:
            out += [*finding_lines(worst[:25], "the port", u.get("at")), *([f"- and {len(worst) - 25} more"] if len(worst) > 25 else []), ""]
        else:
            out += ["The checks found nothing to fix.", ""]
        if notes:
            out += [f"<details><summary>{len(notes)} note{'' if len(notes) == 1 else 's'}</summary>", "", *finding_lines(notes, "the port", u.get("at")), "", "</details>", ""]
    if state.get("other"):
        out += ["⚠️ Also changes files outside `ports/`, `runtimes/` and `includes/`: " + ", ".join(f"`{plain(n)}`" for n in state["other"][:10]), ""]
    how = "Push to your ports repo, then comment `/update` here." if state.get("sender") else "Push to this pull request's branch, or edit the files here on GitHub."
    out += [f"<sub>**To change something:** {how} This comment updates itself. Checked commit {state['sha'][:10]}.</sub>", "", hide(state, MARK)]
    return "\n".join(out)


def many_text(pr, state, status):
    """One line each, for a fix across lots of ports"""
    out = [f"### {'✅' if status[0] == 'success' else '❌' if status[0] == 'failure' else '⏳'} {status[1]}", "", status[2], "", f"**{len(state['units'])} ports and runtimes.** Read the changes in \"Files changed\".", ""]
    row = []
    for u in state["units"]:
        errors = [f for f in u["findings"] if f["level"] == "ERROR"]
        b = state.get("builds", {}).get(u["id"])
        bits = [plain(u.get("title") or u["id"])[:60]]
        bits.append("listing only" if not u.get("zip") else " ".join(f"[{n}]({SERVER}/{REPO}/releases/download/{b['tag']}/{n})" for n in b["files"]) if b and b["build_hash"] == u.get("build_hash") else "needs a zip")
        if u.get("look") or any(x for x in u.get("rows", {}).values()):
            bits.append("👀 look closely")
        row.append((not errors, "- " + ("❌ " if errors else "") + ", ".join(bits) + (f": {plain(errors[0]['message'])[:150]}" if errors else "")))
    out += [t for _, t in sorted(row, key=lambda r: r[0])]
    slim = {**state, "units": [{k: u.get(k) for k in ("id", "title", "zip", "build_hash")} | {"findings": [{k: str(f[k])[:150] for k in ("level", "file", "message")} | {"fix": ""} for f in u["findings"] if f["level"] == "ERROR"][:1]} for u in state["units"]]}
    return "\n".join([*out, "", hide(slim, MARK)])


def put_comment(pr, cid, state):
    state["approved"], state["against"] = approvals(pr, state)
    status = next_step(state, pr["labels"])
    names = f": {plain(', '.join(state['approved']))}" if state["approved"] else ""
    count = f"**Approvals:** {len(state['approved'])} of {ENOUGH}{names}" + (f" ({plain(state['sender'])} sent it, so theirs doesn't count)" if state.get("sender") else "")
    if not ENOUGH:
        count = "**Approvals:** none needed while this is being tried out. Later it takes two."
    if pr.get("mergeable") is False and status[0] != "failure":
        status = ("pending", "Somebody else's change got in first", f"**Porter:** comment `/update` here, and the two are put together. **Crew:** or use GitHub's \"Update branch\"." if state.get("sender") else "Use GitHub's \"Update branch\" or \"Resolve conflicts\" below.")
    status = (*status[:2], f"{status[2]}\n\n{count}")
    body = comment_text(pr, state, status)
    if len(body) > 65000:  # GitHub's limit: the notes go first
        for u in state["units"]:
            u["findings"] = [f for f in u["findings"] if f["level"] != "INFO"][:15]
            u["look"], u["readable"] = u.get("look", [])[:10], {}
        body = comment_text(pr, state, status)
    if cid:
        api(f"repos/{REPO}/issues/comments/{cid}", "PATCH", body=body)
    else:
        api(f"repos/{REPO}/issues/{pr['number']}/comments", "POST", body=body)
    api(f"repos/{REPO}/statuses/{state['sha']}", "POST", state=status[0], context="PortMaster", description=status[1][:139])
    print(status[0], status[1])


def set_labels(pr, on, off):
    for l in on:
        if l not in pr["labels"]:
            api(f"repos/{REPO}/issues/{pr['number']}/labels", "POST", labels=[l])
            pr["labels"].append(l)
    for l in off:
        if l in pr["labels"]:
            api(f"repos/{REPO}/issues/{pr['number']}/labels/{l.replace(' ', '%20')}", "DELETE", ok404=True)
            pr["labels"].remove(l)


def inline(pr, units):
    """Puts errors and warnings on their lines, once each, where the line is part of the change"""
    seen = {(c["path"], c["body"]) for c in pages(f"repos/{REPO}/pulls/{pr['number']}/comments")}
    changed = {}
    for f in pages(f"repos/{REPO}/pulls/{pr['number']}/files"):
        lines, n = set(), 0
        for row in (f.get("patch") or "").splitlines():
            m = re.match(r"^@@ -\d+(?:,\d+)? \+(\d+)", row)
            if m:
                n = int(m[1])
            elif not row.startswith("-"):
                lines.add(n)
                n += 1
        changed[f["filename"]] = lines
    todo = []
    for u in units:
        for f in u["findings"]:
            path = f"{u['id']}/{f['file']}"
            body = f"{COLOR[f['level']]} {plain(f['message'])}" + (f"\n\n**Fix:** {plain(f['fix'])}" if f["fix"] else "")
            if f["level"] != "INFO" and f.get("line") in changed.get(path, ()) and (path, body) not in seen:
                todo.append({"path": path, "line": f["line"], "side": "RIGHT", "body": body})
    if todo:
        api(f"repos/{REPO}/pulls/{pr['number']}/reviews", "POST", commit_id=pr["sha"], event="COMMENT", comments=todo[:20])


def cmd_report(a):
    """Writes what cmd_check found on the pull request"""
    pr = pr_info(a.pr)
    report = json.loads(pathlib.Path(a.report).read_text())
    if report["sha"] != pr["sha"]:
        print("a newer commit is there, its own check will report"); return
    cid, before = sticky(a.pr)
    state = {"sha": report["sha"], "units": report["units"], "other": report["other"], "asked": pr["asked"], "builds": before.get("builds", {}), "sender": before.get("sender") or hidden(pr["body"], "sent").get("by"),
             "errors": sum(f["level"] == "ERROR" for u in report["units"] for f in u["findings"])}
    inline(pr, report["units"])
    facts = {u["id"]: (u.pop("intro", None), u.get("whole")) for u in state["units"]}
    mine = hidden(pr["body"], "sent").get("unit")
    if pr["author"] == "github-actions[bot]" and facts.get(mine, (None,))[0]:  # the form opened it, so its text is ours
        hashes = {u["id"]: u.get("build_hash") for u in state["units"] if u.get("zip") and not u["id"].startswith("includes/")}
        body = intro.put(tested.put(pr["body"], hashes.get(mine)), intro.text(mine, facts[mine][0], report["sha"], facts[mine][1]))
        if body != pr["body"] and len(body) < 65000:
            api(f"repos/{REPO}/pulls/{pr['number']}", "PATCH", body=body)
    for u in state["units"]:
        for f in u["findings"]:
            f.pop("listing", None)
    need = [u for u in state["units"] if u.get("zip")]
    # A label from before says nothing about new code. A README fix, or main merged in, isn't that.
    stale = bool(unread(need, before))
    # the commits an approval may be of: this one, and older ones if what ships is still the same. For the tools, only this one
    state["read"] = [*([] if stale or report["other"] else before.get("read", [])), report["sha"]][-40:]
    if BUILD not in pr["labels"]:  # taking the label off throws the zip away
        state["builds"] = {}
    retest = stale or bool(before.get("builds") and unbuilt(need, state))
    if not stale and BUILD not in pr["labels"]:
        state["failed"] = before.get("failed")
    on = [LISTING] if state["units"] and not need else []
    on += [NEW] if any(u.get("new") and u["id"].startswith("ports/") for u in state["units"]) else []
    on += [RUNTIME] if any(u["id"].startswith(("runtimes/", "includes/")) for u in state["units"]) else []
    on += [FIXES] if state["errors"] else []
    # a new version of something that ships is unread and untested; a README fix isn't
    set_labels(pr, on, [l for l in (LISTING, FIXES) if l not in on] + ([BUILD] if stale else []) + ([TESTED] if retest else []))
    put_comment(pr, cid, state)


def cmd_build_failed(a):
    pr = pr_info(a.pr)
    cid, state = sticky(a.pr)
    if cid and pr["sha"] == a.sha == state["sha"]:
        state["failed"] = f"{SERVER}/{REPO}/actions/runs/{os.environ['GITHUB_RUN_ID']}"
        set_labels(pr, [], [BUILD])
        put_comment(pr, cid, state)


# --- builds -----------------------------------------------------------------------------------------------------------

def cmd_copy(a):
    """The crew has read it: puts the ports of a pull request in our own data repos, and pins those copies. The pull request's branch is ours."""
    pr = pr_info(a.pr)
    if pr["sha"] != a.sha or pr["head_repo"] != REPO:
        print("the pull request has moved on"); return
    root, git = pathlib.Path(a.pr_dir), lambda *x: builder.run("git", "-C", a.pr_dir, *x, quiet=True)
    for i in json.loads(a.units):
        u = unit(i, root)
        home = data.copy(u, f"pr-{a.pr}", f"{pr['title']}\n\nFrom {u.origin()}\nSent in {SERVER}/{REPO}/pull/{a.pr}", HERE)
        git("add", "--", f"{i}/source.toml")
        print(f"{i} is in {home}")
        used = (api(f"repos/{home.removeprefix('https://github.com/')}", ok404=True) or {}).get("size", 0) * 1024
        if used > data.FULL * .85:
            print(f"::warning::{home} has {used / 1024 ** 3:.1f} GB. Time to make the next one and add it to data.toml")
    git("-c", "user.name=github-actions[bot]", "-c", "user.email=41898282+github-actions[bot]@users.noreply.github.com", "commit", "-qm", "Our own copy of the files")
    git("push", "-q", "origin", f"HEAD:refs/heads/{pr['branch']}")


def cmd_hush(a):
    """GitHub holds every workflow that a change by the robot itself sets off, and asks the crew to approve it. Ours only says that something
    changed, and the robot has started the real one already: so the held one goes, and nobody is asked for anything."""
    sha = pr_info(a.pr)["sha"]
    for _ in range(6):
        time.sleep(5)  # it takes GitHub a moment to make it
        held = [r for r in (api(f"repos/{REPO}/actions/runs?head_sha={sha}&event=pull_request&status=action_required") or {}).get("workflow_runs", [])
                if r["actor"]["login"] == "github-actions[bot]" and r["path"].split("@")[0] == ".github/workflows/pull-request-changed.yml"]
        for r in held:
            api(f"repos/{REPO}/actions/runs/{r['id']}", "DELETE", ok404=True)
            print("removed", r["html_url"])
        if held:
            return


MANY_GONE = 5  # more than this at once is probably a mistake of ours


def cmd_land(a):
    """After a merge: our data repos get the ports as they are here now, and lose the branches of pull requests that are closed"""
    known = data.repos(HERE)
    changed = builder.run("git", "-C", HERE, "diff", "--name-only", a.before, a.after, quiet=True).splitlines() if a.before.strip("0") else []
    reachable = lambda repo, commit: (api(f"repos/{repo.removeprefix('https://github.com/')}/compare/main...{commit}", ok404=True) or {}).get("status") in ("behind", "identical")
    for i in sorted({"/".join(n.split("/")[:2]) for n in changed if n.split("/")[0] in KINDS and n.count("/") > 1}):
        u = unit(i, HERE)
        if u.exists and data.ours(u, HERE):
            print(i, "updated" if data.land(u, reachable, HERE) else "is the same already")
    for home in known:
        done = []
        for branch, n in data.branches(home).items():
            pr = api(f"repos/{REPO}/pulls/{n}", ok404=True) or {}
            if pr.get("merged") and not reachable(home, branch):
                print(f"::warning::{home} still has to get what was merged from {branch}")  # main has to have it before the branch goes
            elif pr.get("state") == "closed":
                done.append(branch)
        data.forget(home, done)
        # Ports that were taken out here. This checkout can be older than what landed there, so GitHub has the last word
        gone = [i for i in data.kept(home) if not unit(i, HERE).exists and api(f"repos/{REPO}/contents/{i}?ref=main", ok404=True) is None]
        if len(gone) > MANY_GONE:
            print(f"::warning::{len(gone)} ports in {home} aren't here any more. That's a lot at once, so none were removed: {', '.join(gone[:10])}")
        elif gone:
            data.remove(home, gone)
            print("removed from", home + ":", ", ".join(gone))


def cmd_compile(a):
    """Compiles one architecture of one unit. This runs its build.sh, so: no secrets here."""
    builder.compile_for(unit(a.unit, a.dir), a.arch, a.out)


def cmd_build(a):
    """Puts a unit's zip together, from what cmd_compile made"""
    u = unit(a.unit, a.dir)
    about = builder.build(u, a.out, commit=a.commit or "")
    if u.kind == "ports":
        found, _ = checker.check(u, HERE, entry=False, zipped=pathlib.Path(a.out) / f"{u.name}.zip")
        about["checks"] = {x: sum(f["level"] == x for f in found) for x in ("ERROR", "WARN")}
        about["findings"] = [{k: f[k] for k in ("level", "file", "line", "message", "fix")} for f in found if f["level"] != "INFO"][:30]
        (pathlib.Path(a.out) / f"{u.name}.build.json").write_text(json.dumps(about, indent=2) + "\n")
        summary(f"### {u.id}\n" + ("\n".join(finding_lines([f for f in found if f["level"] != "INFO"], "the port")) or "The checks found nothing to fix."))
    print(json.dumps(about, indent=2))


def take_build(folder, u):
    """A build another job made, checked: the files are what its build.json says, and it's of what's in `u` now"""
    folder = pathlib.Path(folder)
    about = json.loads((folder / f"{u.name}.build.json").read_text())
    want = set(u.outputs())
    if set(about["files"]) != want:
        raise Problem(f"the build of {u.id} has {sorted(about['files'])}, not {sorted(want)}")
    for n in want:
        about["files"][n] = {"size": (folder / n).stat().st_size, "md5": file_hash(folder / n, kind="md5"), "sha256": file_hash(folder / n)}
    about.update(kind=u.kind, name=u.name, build_hash=u.build_hash())
    (folder / f"{u.name}.build.json").write_text(json.dumps(about, indent=2) + "\n")
    return about


def gather(folder):
    """What the build jobs made, as {unit id: folder}. GitHub gives each job's files a folder of their own, but not when there was only one job."""
    folder = pathlib.Path(folder)
    out = {}
    for f in sorted([*folder.glob("*.build.json"), *folder.glob("*/*.build.json")]):
        about = json.loads(f.read_text())
        if about.get("kind") in KINDS and f.name == f"{about.get('name')}.build.json":
            out[f"{about['kind']}/{about['name']}"] = f.parent
    return out


def porters_build(u, about, head):
    """The same files, built in the porter's own repo? Then what testers said about that one counts here."""
    for repo in head:
        if not re.match(r"^[\w.-]+/[\w.-]+$", repo or "") or repo == REPO:
            continue
        for r in newest(api(f"repos/{repo}/releases?per_page=60", ok404=True)):
            # what their page says about itself proves nothing: GitHub's own checksum of the file does
            theirs = {x["name"]: x.get("digest") for x in r["assets"]}
            if all(theirs.get(n) == f"sha256:{f['sha256']}" for n, f in about["files"].items()):
                return r["html_url"]
    return None


def cmd_publish_pr(a):
    """Puts the zips built for a pull request where testers can get them"""
    pr = pr_info(a.pr)
    cid, state = sticky(a.pr)
    if not cid or pr["sha"] != a.sha or state["sha"] != a.sha:
        print("the pull request has moved on"); return
    todo, made = [], gather(a.builds)
    for info in state["units"]:
        folder = made.get(info["id"])
        if info.get("zip") and folder:
            u = unit(info["id"], a.pr_dir)
            todo.append((u, take_build(folder, u), folder))
    if not todo:
        raise Problem("the build jobs finished, but what they made isn't here")
    known, _ = records()
    state.pop("failed", None)
    todo.sort(key=lambda t: t[0].kind, reverse=True)  # runtimes first, so ports can link to them
    for u, about, folder in todo:
        tag = f"pr-{pr['number']}-{u.name}-{a.run}"
        same = porters_build(u, about, {u.origin().replace("https://github.com/", "").removesuffix(".git"), hidden(pr["body"], "sent").get("repo", ""), pr["head_repo"]})
        needs = []
        for r in about.get("runtimes") or []:
            r = r if r.endswith(".squashfs") else r + ".squashfs"
            b = state["builds"].get(f"runtimes/{r[:-9]}") or runtime_builds().get(r[:-9])
            if b:
                needs.append({"name": r, "url": f"{SERVER}/{REPO}/releases/download/{b['tag']}/{r}"})
            elif f"/{REPO}/" in known.get(r, {}).get("url", ""):  # released here, so PortMaster itself doesn't know it yet
                needs.append({"name": r, "url": known[r]["url"]})
        facts = {"unit": u.id, "pr": pr["number"], "build_hash": about["build_hash"], "files_hash": about["files_hash"], "files": sorted(about["files"]), "sha256": {n: f["sha256"] for n, f in about["files"].items()},
                 **({"recipe": about["recipe"], "made": about["made"]} if about.get("recipe") and len(about.get("made", [])) < 500 else {})}
        notes = f"Test build for #{pr['number']}. Not released yet.\n\n{hide(facts, 'build')}"
        gh("release", "create", tag, "-R", REPO, "--prerelease", "--title", f"Test: {u.name} (#{pr['number']})", "--notes", notes, "--latest=false", *[folder / n for n in about["files"]], folder / f"{u.name}.build.json")
        state["builds"][u.id] = {"tag": tag, "asked": state.get("asked"), "build_hash": about["build_hash"], "files": sorted(about["files"]), "supplied": about.get("supplied", []), "includes": about.get("includes", []), "same_as": same, "needs": needs, **trial(u, about)}
        for f in about.get("findings", []):  # what only shows in the finished zip
            for info in state["units"]:
                if info["id"] == u.id and not any(x["message"] == f["message"] for x in info["findings"]):
                    info["findings"].insert(0, {**f, "rule": "built"})
    state["errors"] = sum(f["level"] == "ERROR" for i in state["units"] for f in i["findings"])
    if all(state["builds"].get(i["id"], {}).get("ready") for i in state["units"] if i.get("zip")):
        set_labels(pr, [TESTED], [])  # people have tried exactly these files, and it was enough
    put_comment(pr, cid, state)


def trial(u, about):
    """What the testing repo knows about the file that was just built. By GitHub's checksum: what a build's page says about itself proves nothing"""
    main = about["files"].get(u.outputs()[0])
    seen = portal.results(u.id, sha256=main["sha256"]) if main and u.kind != "includes" else None
    return {"thread": seen["url"], "ready": seen["ready"], "people": seen["people"]} if seen else {}


def runtime_builds():
    """Runtimes that are only test builds so far, so a port that needs one can be tried: {name: {tag}}"""
    out = {}
    for r in newest(pages(f"repos/{REPO}/releases")):
        facts = hidden(r["body"], "build")
        if r["prerelease"] and facts.get("unit", "").startswith("runtimes/"):
            out.setdefault(facts["unit"].split("/")[1], {"tag": r["tag_name"]})
    return out


# --- a porter's own ports repo ----------------------------------------------------------------------------------------

def cmd_plan_ports(a):
    """Which ports in a ports repo have changed since their last test build. The checkout has no files yet: some of these repos are 8 GB."""
    git = lambda *x: builder.run("git", "-C", a.dir, *x, quiet=True)
    trees = {}
    for l in git("ls-tree", "HEAD", *[f"{k}/" for k in KINDS]).splitlines():
        _, what, tree, path = l.split(None, 3)
        if what == "tree" and re.match(r"^(ports|runtimes|includes)/[a-z0-9][a-z0-9._+-]*$", path):
            trees[path] = tree
        elif what == "tree":
            print(f"::error::{path} can't be a port's name: small letters, digits, dots, dashes and underscores only")
    last = {}
    for r in newest(pages(f"repos/{REPO}/releases")):
        facts = hidden(r["body"], "build")
        if facts.get("unit"):
            last.setdefault(facts["unit"], facts)
    changed = [i for i, t in trees.items() if a.all or last.get(i, {}).get("tree") != t]
    if changed:
        git("sparse-checkout", "set", "--no-cone", *[f"/{i}/" for i in changed])
        git("checkout", "-q", "HEAD")
    todo, bad = [], []
    for u in every(a.dir):
        if u.id not in changed:
            continue
        found = checker.problems(u, HERE)
        errors = [f for f in found if f[0] == "ERROR"]
        for level, file, message, fix in found:
            print(f"::{'error' if level == 'ERROR' else 'warning'} file={u.id}/{file}::{message}. {fix}")
        if errors:
            bad.append(u.id)
            summary(f"### ❌ {u.id}\n" + "\n".join(f"- **{f}** {m}. {x}" for _, f, m, x in errors))
        elif a.all or last.get(u.id, {}).get("build_hash") != u.build_hash():
            todo.append(u)
    ids = [u.id for u in todo][:200]
    output(matrix=ids, any="true" if ids else "false", compile=to_compile(todo[:200]))
    print("to build:", ids or "nothing has changed")
    if len(todo) > 200:
        summary(f"\n{len(todo) - 200} more are waiting: start this workflow again when it's done.")
    if bad:
        summary("\nFix these, push again, and the build carries on. The other ports aren't held up.")


def cmd_publish_ports(a):
    """Each build gets its own release and link in the porter's repo. There's never a ports.json here: only PortMaster-Core makes one."""
    mine = builder.run("git", "-C", a.dir, "ls-tree", "--name-only", "HEAD", "runtimes/", quiet=True).split()
    for i, folder in gather(a.builds).items():
        kind, name = i.split("/")
        u, about = KINDS[kind](name, a.dir), json.loads((folder / f"{name}.build.json").read_text())
        tag = f"{u.name}-build-{a.run}"
        tree = builder.run("git", "-C", a.dir, "rev-parse", f"HEAD:{u.id}", quiet=True).strip()
        facts = {"unit": u.id, "commit": a.sha, "tree": tree, "build_hash": about["build_hash"], "files_hash": about["files_hash"], "files": sorted(about["files"])}
        base = f"{SERVER}/{REPO}/releases/download/{tag}"
        checks = about.get("checks", {})
        lines = [f"**Test build of {u.name}.** Share this page, or the link to the file:", "", *[f"    {base}/{n}" for n in sorted(about["files"])], "",
                 "To install it, put the file in PortMaster's `autoinstall` folder and open PortMaster." if u.kind != "includes" else
                 "This is an include: ports can use it once PortMaster has it. Send it with the link below."]
        for r in about.get("runtimes") or []:
            r = r[:-9] if r.endswith(".squashfs") else r
            if f"runtimes/{r}" in mine:
                lines += ["", f"It needs the runtime **{r}**, also on this repo's releases page: put that in `autoinstall` too."]
        if checks:
            lines += ["", f"**Checks:** {checker.words([{'level': 'ERROR'}] * checks['ERROR'] + [{'level': 'WARN'}] * checks['WARN'])}", *finding_lines(about.get("findings", []), "the port")]
        lines += ["", f"**Want others to try it?** [Put it up for testing]({portal.button('Test ' + u.name, f'/test {SERVER}/{REPO}/releases/tag/{tag}')})", "", f"**Tested and happy with it?** [Send it to PortMaster]({send_link(a.core, u, tag)})", "", hide(facts, "build")]
        gh("release", "create", tag, "-R", REPO, "--prerelease", "--latest=false", "--target", a.sha, "--title", f"{u.name}, build {a.run}", "--notes", "\n".join(lines), *[folder / n for n in about["files"]], folder / f"{u.name}.build.json")
        summary(f"### 📦 {u.name}\n[Test build {a.run}]({SERVER}/{REPO}/releases/tag/{tag})")


def send_link(core, u, tag):
    return f"{SERVER}/{core}/issues/new?template=send.yml&title=Send+{quote(u.name)}&link={SERVER}/{REPO}/releases/tag/{tag}"


def split_page(core, folder):
    owner, _, name = core.partition("/")
    return f"https://{owner.lower()}.github.io/{name}/split.html?to={REPO}/{quote(folder)}"


def left_to_do(u, core):
    """What a porter still has to do before there's a zip, with a link to do it: [text]"""
    at = f"{SERVER}/{REPO}"
    out = []
    for level, file, message, fix in checker.problems(u, HERE):
        if level != "ERROR":
            continue
        there = (u.path / file).is_file()
        link = f"[Open it]({at}/edit/main/{u.id}/{quote(file)})" if there else f"[Add it here]({at}/upload/main/{quote(str(pathlib.PurePosixPath(u.id, file).parent))})"
        if there and "FILL THIS IN" in message:
            text = (u.path / file).read_text("utf-8", "replace")
            asks = [re.sub(r"\\(.)", r"\\1", t.strip(" .|")) for t in re.findall(r'FILL THIS IN: ((?:[^"<\\\n]|\\.)+)', text)]
            out.append(f"**{plain(file)}** needs you to fill in " + ("; ".join(plain(t) for t in asks[:4]) if asks else "what says FILL THIS IN") + f". {link}")
            continue
        out.append(f"**{plain(file)}** {plain(message)}. {plain(fix)} {link}")
    if u.kind == "ports" and not u.compiled and not u.recipe():
        main = u.path / u.name
        mine = [p for p in main.rglob("*") if p.is_file() and p.name != ".gitkeep" and p.suffix != ".gptk"] if main.is_dir() else []
        if not mine:
            out.append(f"**The game** isn't there yet. Its files go in `{u.name}/`, and their licenses in `{u.name}/licenses/`. [Put them here]({at}/upload/main/{u.id}/{u.name}). "
                       f"Is one over 25 MB? [Split it first]({split_page(core, f'{u.id}/{u.name}')})")
    return out


def cmd_tell(a):
    """In a porter's own repo: keeps the conversation about each port up to date. Those start with the buttons on our web page ("New My Game", "Get fallout2").
    One comment says what's left to do, or where the test zip is. A new comment, and so an email, only when that changes from one to the other."""
    issues = [i for i in pages(f"repos/{REPO}/issues?state=open") if "pull_request" not in i]
    if a.issue:
        issues = [i for i in issues if str(i["number"]) == a.issue]
    releases = None
    for i in issues:
        said = [c for c in pages(f"repos/{REPO}/issues/{i['number']}/comments") if c["user"]["login"] == "github-actions[bot]" and hidden(c["body"], "port")]
        was = hidden(said[-1]["body"], "port") if said else {}
        name = a.unit or was.get("unit")
        if name and (pathlib.Path(a.dir) / ".git").is_dir():  # only this port's files: some of these repos are big
            subprocess.run(["git", "-C", a.dir, "sparse-checkout", "add", name], capture_output=True)
        if not name or not unit(name, a.dir).exists:
            continue
        u = unit(name, a.dir)
        title = plain(u.info()["attr"]["title"] if u.kind == "ports" else u.info()["name"])
        todo = left_to_do(u, a.core)
        if releases is None:
            releases = newest(pages(f"repos/{REPO}/releases"))
        ready = next((r for r in releases if hidden(r["body"], "build").get("unit") == u.id), None)
        fresh = ready and hidden(ready["body"], "build").get("build_hash") == u.build_hash() if not todo else False
        if todo:
            state = "todo"
            body = [f"### {title}: {len(todo)} thing{'' if len(todo) == 1 else 's'} left", "", *[f"- [ ] {t}" for t in todo], "",
                    "This list updates itself a minute after every change. When it's empty, GitHub makes a test zip and the link appears here."]
        elif fresh:
            state = "ready"
            files = " and ".join(f"[{x['name']}]({x['browser_download_url']})" for x in ready["assets"] if not x["name"].endswith(".json"))
            wrong = re.search(r"^\*\*Checks:\*\* (\d+ errors?)\b", ready["body"].replace("\r", ""), re.M)  # what only shows in the finished zip
            body = [f"### {title}: your test zip is ready", "", f"📦 {files}, from [this page]({ready['html_url']})", "",
                    *([f"⚠️ **The checks found {wrong[1]}.** [What's wrong, and how to fix it]({ready['html_url']}). You can try the zip already, but PortMaster can't take it like this.", ""] if wrong else []),
                    "1. **Try it.** Put the file in PortMaster's `autoinstall` folder and open PortMaster.",
                    f"2. **Let others try it.** [Put it up for testing]({portal.button('Test ' + title, '/test ' + ready['html_url'])}), and people see it on the [Test page]({portal.SITE}/testing.html). PortMaster takes it when it ran on at least {tested.ENOUGH[0]} firmwares. Every change you make gets a new zip and a new link, so everybody knows which one they tested.",
                    f"3. **Happy with it?** [Send it to PortMaster]({send_link(a.core, u, ready['tag_name'])}). The crew takes it from there."]
        else:
            state = "making"
            body = [f"### {title}: GitHub is making the zip", "", f"It takes a minute, or longer if it's compiled. [Watch it]({SERVER}/{REPO}/actions). The link appears here."]
        text = "\n".join([*body, "", hide({"unit": u.id, "state": state}, "port")])
        loud = {"todo": was.get("state") != "todo", "ready": was.get("state") != "ready", "making": not was}[state]
        if said and not (loud and state != "making"):
            api(f"repos/{REPO}/issues/comments/{said[-1]['id']}", "PATCH", body=text)
        else:
            api(f"repos/{REPO}/issues/{i['number']}/comments", "POST", body=text)
        print(i["number"], u.id, state)


# --- sending ----------------------------------------------------------------------------------------------------------

def resolve(link):
    """What someone pasted: a test build's page or file, a folder in a ports repo, or any zip on a GitHub release"""
    link = link.strip().strip("<>").split("?")[0].rstrip("/")
    m = re.match(r"^https://github\.com/([\w.-]+/[\w.-]+)(?:/(.*))?\Z", link, re.A)
    if not m:
        raise Problem("that isn't a github.com link")
    repo, rest = m[1].removesuffix(".git"), m[2] or ""
    r = re.match(r"^releases/(?:tag|download)/([^/]+)(?:/([^/]+))?$", rest)
    if r:
        rel = api(f"repos/{repo}/releases/tags/{r[1]}", ok404=True)
        if not rel:
            raise Problem(f"there's no release {r[1]} in {repo}, or it isn't public")
        facts = hidden(rel["body"], "build")
        if facts.get("commit") and facts.get("unit"):
            return {"repo": f"https://github.com/{repo}", "commit": facts["commit"], "unit": facts["unit"], "files": facts.get("files_hash")}
        zips = [x for x in rel["assets"] if x["name"].endswith(".zip") and (not r[2] or x["name"] == r[2])]
        if len(zips) != 1:
            raise Problem(f"link to the zip itself: that release has {len(zips)} zips")
        return {"zip": zips[0]["browser_download_url"], "sha256": (zips[0].get("digest") or "").removeprefix("sha256:")}
    f = re.match(r"^(?:tree|blob)/([^/]+)/((?:ports|runtimes|includes)/[^/]+)", rest)
    if f:
        head = api(f"repos/{repo}/commits/{f[1]}", ok404=True)
        if not head:
            raise Problem(f"can't see {f[1]} in {repo}")
        return {"repo": f"https://github.com/{repo}", "commit": head["sha"], "unit": f[2]}
    raise Problem("link to a test build, or to the port's folder in your ports repo")


def cmd_what(a):
    """What the form or an /update comment asks for"""
    body, by, crew = os.environ["BODY"].replace("\r", ""), os.environ["BY"], os.environ.get("ROLE") in ("OWNER", "MEMBER", "COLLABORATOR")
    if not os.environ.get("IS_PR"):
        m = re.search(r"### Link to your port\s+(\S+)", body)
        if not m:
            raise Problem("there's no link in the form")
        output(link=m[1], by=by, branch="", crew=""); return
    pr = pr_info(os.environ["ISSUE"])
    sent = hidden(pr["body"], "sent")
    if not sent or pr["author"] != "github-actions[bot]":
        raise Problem("this pull request wasn't opened by the form: push to its branch instead")
    if sent["by"] != by and not crew:
        raise Problem(f"only {sent['by']} or the crew can update this one")
    m = re.match(r"^/update\s+(https://\S+)", body)
    if m:
        link = m[1]
    elif sent.get("repo"):
        head = api(f"repos/{sent['repo']}")["default_branch"]
        link = f"https://github.com/{sent['repo']}/tree/{head}/{sent['unit']}"
    else:
        raise Problem("add the link to the new zip: `/update https://github.com/...`")
    output(link=link, by=sent["by"], branch=pr["branch"], crew="yes" if crew else "")


def cmd_send(a):
    """Read-only: gets the port and merges it into a checkout of this repo. Writes sent.json for cmd_open."""
    want = resolve(a.link)
    base = pathlib.Path(a.dir)
    if "zip" in want and not want["sha256"]:
        import urllib.request
        import hashlib
        with urllib.request.urlopen(want["zip"], timeout=120) as r:
            want["sha256"] = hashlib.sha256(r.read(builder.BIG)).hexdigest()
    if "zip" in want:
        u, clash, notes = send.bring_in(base, {"zip": want["zip"], "sha256": want["sha256"]}, owners=[a.by])
    else:
        if not SHA1.match(str(want["commit"])):
            raise Problem("that test build doesn't say which commit it's of")
        kind, name = unit(str(want["unit"]), base).id.split("/")
        u, clash, notes = send.bring_in(base, {"repo": want["repo"], "commit": want["commit"]}, kind, name, owners=[a.by])
    form = os.environ.get("BODY", "")
    seen = portal.results(u.id, want["files"]) if want.get("files") and u.kind != "includes" else None
    ticked = tested.both(tested.ticks(form), seen["ticks"] if seen else [[], []])
    if "### Link to your port" in form and u.kind != "includes" and listing.needs_zip(u, records()[0]) and (why := tested.not_enough(ticked)):
        raise Problem(why)  # an /update comes here without a form: that pull request waits for the `tested` label anyway
    out = pathlib.Path(a.out)
    shutil.rmtree(out, ignore_errors=True)
    shutil.copytree(u.path, out / "unit")
    title = u.info()["attr"]["title"] if u.kind == "ports" else u.info()["name"]
    (out / "sent.json").write_text(json.dumps({"unit": u.id, "title": title, "clash": clash, "notes": notes, "by": a.by, "repo": want.get("repo", "").replace("https://github.com/", ""), "new": not unit(u.id, HERE).exists, "ticked": ticked, "thread": seen["url"] if seen else ""}))
    print("brought in", u.id, "clashes:", clash)


def cmd_open(a):
    """Commits what cmd_send made to send/<name> and opens or updates its pull request"""
    sent = json.loads((pathlib.Path(a.sent) / "sent.json").read_text())
    u = unit(sent["unit"], HERE)
    by = sent["by"]
    user = api(f"users/{by}")
    branch = f"send/{u.name}"
    git = lambda *x: builder.run("git", "-C", HERE, *x, quiet=True)
    if a.branch and a.branch != branch:
        raise Problem("that pull request wasn't opened by the form")
    there = bool(git("ls-remote", "--heads", "origin", branch).strip())
    open_pr = [p for p in api(f"repos/{REPO}/pulls?state=open&head={REPO.split('/')[0]}:{branch}") or []]
    if open_pr and hidden(open_pr[0]["body"], "sent").get("by") != by and not a.crew:
        raise Problem(f"{u.name} already has a pull request from somebody else: #{open_pr[0]['number']}. Talk to them there.")
    git("fetch", "-q", "origin", "main", *([f"+{branch}:refs/remotes/origin/{branch}"] if there and open_pr else []))
    new, clash = pathlib.Path(a.sent) / "unit", list(sent["clash"])
    if there and open_pr:
        # Always on top of main as it is now, so a pull request never gets stuck behind somebody else's
        fork = git("merge-base", "origin/main", f"origin/{branch}").strip()
        same = lambda x, y: not git("diff", "--name-only", x, y, "--", u.id).strip()
        temp = pathlib.Path(tempfile.mkdtemp())
        git("checkout", "-q", "-B", branch, f"origin/{branch}")
        if not subprocess.run(["diff", "-rq", str(new), str(u.path)], capture_output=True).stdout and same(fork, "origin/main"):
            output(pr=str(open_pr[0]["number"])); return  # nothing new, but maybe their runtime is in now: just check it again
        if not same(fork, "origin/main"):
            for rev, d in ((fork, "before"), ("origin/main", "main")):
                git("checkout", "-q", rev)
                shutil.copytree(u.path, temp / d) if u.exists else (temp / d).mkdir()
            clash += send.catch_up(temp / "before", temp / "main", new, temp / "result")
            new = temp / "result"
    git("checkout", "-q", "-B", branch, "origin/main")
    if u.exists:
        shutil.rmtree(u.path)
    shutil.copytree(new, u.path)
    git("add", "-A", "-f", "--", u.id)
    if not git("status", "--porcelain", "--", u.id).strip():
        raise Problem("that's exactly what PortMaster has already, so there's nothing to send")
    message = f"{'Add' if sent['new'] else 'Update'} {sent['title']}"
    who = f"{user['id']}+{user['login']}@users.noreply.github.com"
    builder.run("git", "-C", HERE, "-c", "user.name=github-actions[bot]", "-c", "user.email=41898282+github-actions[bot]@users.noreply.github.com", "commit", "-qm", message, f"--author={user['login']} <{who}>", quiet=True)
    git("push", "-q", "--force", "origin", f"HEAD:refs/heads/{branch}")
    form = os.environ.get("BODY", "")
    ticked = sent["ticked"] if u.kind != "includes" else [[], []]
    if open_pr:
        number = open_pr[0]["number"]
        if any(ticked):  # what they ticked, or what people reported, is about this version
            api(f"repos/{REPO}/pulls/{number}", "PATCH", body=tested.put(open_pr[0]["body"] or "", u.build_hash(), ticked))
    else:
        said = re.search(r"### What's new, and how did testing go\?\s+(.*?)(?=\n### |\Z)", form.replace("\r", ""), re.S)
        said = plain(said[1].strip(), lines=True)[:8000] if said and said[1].strip() != "_No response_" else ""
        said = "**What's new, and how testing went**\n\n" + (said or f"@{by} didn't say. Please add it in a comment.")
        said += f"\n\n🧪 [Who tried it on what]({sent['thread']})" if sent["thread"] else ""
        body = f"{said}\n\nSent by @{by}" + (f" in #{a.issue}" if a.issue else "") + ".\n\n" + hide({"by": by, "repo": sent["repo"], "unit": u.id}, "sent")
        body = tested.put(body, u.build_hash(), ticked) if any(ticked) else body  # the first check adds the boxes if they're needed
        number = api(f"repos/{REPO}/pulls", "POST", title=message, head=branch, base="main", body=body, maintainer_can_modify=True)["number"]
        if not sent["repo"]:
            api(f"repos/{REPO}/issues/{number}/labels", "POST", labels=["from a zip"])
    note = f"Your port is in #{number}. Everything else happens there: the checks, testing and the crew's questions."
    say = list(sent["notes"])
    if clash:
        say.append("Somebody here and the porter changed the same lines, and the porter's were used. Please check: " + ", ".join(f"`{plain(n)}`" for n in sorted(set(clash))))
    for text in say:
        api(f"repos/{REPO}/issues/{number}/comments", "POST", body=text)
    if a.issue:
        api(f"repos/{REPO}/issues/{a.issue}/comments", "POST", body=note)
        api(f"repos/{REPO}/issues/{a.issue}", "PATCH", state="closed")
    output(pr=str(number))


WRONG = "What went wrong:"  # in the log it comes after what was going well


def cmd_sorry(a):
    """Tells somebody why their port wasn't taken in. In one comment: every box they tick after that tries again"""
    why = plain(pathlib.Path(a.file).read_text().split(WRONG)[-1].strip()[-1500:], lines=True) or "something broke on our side. The crew can see the log."
    body = f"**Not sent yet:** {why}\n\n" + ("Fix it and comment `/update` again." if a.update else "Then edit your message above, or tick its boxes: it's tried again by itself.") + "\n\n" + hide({"issue": a.issue}, "sorry")
    old = None if a.update else next((c for c in pages(f"repos/{REPO}/issues/{a.issue}/comments") if c["user"]["login"] == "github-actions[bot]" and hidden(c["body"], "sorry")), None)
    if old:
        api(f"repos/{REPO}/issues/comments/{old['id']}", "PATCH", body=body)
    else:
        api(f"repos/{REPO}/issues/{a.issue}/comments", "POST", body=body)


# --- releasing --------------------------------------------------------------------------------------------------------

def cmd_release(a):
    """Ships the zips tested in everything merged since the last release, and publishes ports.json: the only place that makes one.
    Started by hand. Without --really it only says what it would do."""
    known, before = records()
    waiting = {u.id: u for u in every(HERE) if listing.needs_zip(u, known)}
    temp = pathlib.Path(os.environ.get("RUNNER_TEMP", "/tmp")) / "release"
    shutil.rmtree(temp, ignore_errors=True)
    built, used = {}, []
    for r in newest(pages(f"repos/{REPO}/releases")):
        facts = hidden(r["body"], "build")
        u = waiting.get(facts.get("unit"))
        if not (r["prerelease"] and r["author"]["login"] == "github-actions[bot]" and u and u.id not in built and facts.get("pr") and facts.get("build_hash") == u.build_hash()):
            continue
        pr = api(f"repos/{REPO}/pulls/{facts['pr']}")
        if not pr["merged"] or TESTED not in [l["name"] for l in pr["labels"]]:
            continue
        folder = temp / r["tag_name"]
        gh("release", "download", r["tag_name"], "-R", REPO, "-D", folder)
        about = take_build(folder, u)
        if {n: f["sha256"] for n, f in about["files"].items()} != facts.get("sha256", {}):
            print(f"::warning::the zip on {r['tag_name']} isn't the one that was tested, so {u.id} isn't released"); continue
        built[u.id] = (folder, about)
        used.append((r["tag_name"], facts["pr"], u.name))
    when = now()
    tag = when.strftime("%Y-%m-%d_%H%M%S")
    had = set(known)
    done = listing.make(HERE, known, built, tag, f"{SERVER}/{REPO}/releases/download", when.strftime("%Y-%m-%d"), temp / "out")
    for i in done["waiting"]:
        print(f"::warning::{i} has no tested zip, so people keep the version they have")
    if before == json.loads((temp / "out/ports.json").read_text()):
        summary("Nothing for players has changed since the last release, so there's nothing to do."); return
    lines = ([f"**New zips:** {', '.join(done['zips'])}"] if done["zips"] else ["**No new zips.** Only text or pictures changed, so nobody is asked to update."])
    if done["waiting"]:
        lines.append(f"**Not released, no tested zip:** {', '.join(done['waiting'])}")
    if not a.really:
        summary("\n\n".join(["### This is what would be released", *lines, "Start it again with the box ticked to release it."])); return
    gh("release", "create", tag, "-R", REPO, "--latest", "--title", tag, "--notes", "\n\n".join(lines), *sorted((temp / "out").iterdir()))
    summary("\n\n".join([f"### [Released {tag}]({SERVER}/{REPO}/releases/tag/{tag})", *lines]))
    for r in newest(pages(f"repos/{REPO}/releases")):  # test builds of pull requests that were closed without merging
        facts = hidden(r["body"], "build")
        if r["prerelease"] and facts.get("pr"):
            pr = api(f"repos/{REPO}/pulls/{facts['pr']}")
            if pr["state"] == "closed" and not pr["merged"]:
                gh("release", "delete", r["tag_name"], "-R", REPO, "--cleanup-tag", "--yes")
    units = {u.name: u for u in waiting.values()}
    titles = {n: plain(u.info()["attr"]["title"] if u.kind == "ports" else u.info()["name"]) for n, u in units.items()}
    was = {n for n, u in units.items() if u.outputs()[0] in had}
    for _, number, name in used:
        api(f"repos/{REPO}/issues/{number}/comments", "POST", body=f"🚀 {titles[name]} is [{'updated' if name in was else 'released'}]({SERVER}/{REPO}/releases/tag/{tag}) and available on PortMaster.")
        for r in newest(pages(f"repos/{REPO}/releases")):  # and any earlier tries
            facts = hidden(r["body"], "build")
            if r["prerelease"] and facts.get("pr") == number and facts.get("unit", "").endswith("/" + name):
                gh("release", "delete", r["tag_name"], "-R", REPO, "--cleanup-tag", "--yes")


def main():
    p = argparse.ArgumentParser()
    s = p.add_subparsers(dest="cmd", required=True)
    for name, *args in (("pr", "--pr", "--sha"), ("check", "--pr", "--pr-dir", "--out"), ("report", "--pr", "--report"), ("build-failed", "--pr", "--sha"), ("compile", "unit", "arch", "--dir", "--out"), ("copy", "--pr", "--pr-dir", "--sha", "--units"), ("hush", "--pr"), ("land", "--before", "--after"), ("tell", "--dir", "--issue", "--unit", "--core"), ("build", "unit", "--dir", "--out", "--commit"),
                        ("publish-pr", "--pr", "--pr-dir", "--builds", "--sha", "--run"), ("plan-ports", "--dir"), ("publish-ports", "--dir", "--builds", "--sha", "--run", "--core"),
                        ("what",), ("send", "--link", "--by", "--dir", "--out"), ("open", "--sent", "--issue", "--link", "--branch", "--crew"), ("sorry", "--issue", "--file", "--update"), ("release",)):
        q = s.add_parser(name)
        if name == "release":
            q.add_argument("--really", action="store_true")
        if name == "plan-ports":
            q.add_argument("--all", action="store_true")
        for x in args:
            q.add_argument(x, default=None) if x.startswith("-") else q.add_argument(x)
    a = p.parse_args()
    try:
        globals()["cmd_" + a.cmd.replace("-", "_")](a)
    except Problem as e:
        print(f"::error::{str(e).splitlines()[0]}")
        sys.exit(f"{WRONG}\n{e}")


if __name__ == "__main__":
    main()
