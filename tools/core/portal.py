"""Ports in testing, on GitHub: every port is an issue in its own repo (testing.json says which), and only the robot writes those. People press
a button on the web page, which opens a filled in issue there, or write the same words in a comment:

  /test LINK                         put a test build up for testing, or a newer one
  /works  /issues  /broken           how it ran. Below it: device, firmware, screen and what happened
  /confirm 3 (or all)   /drop 3 why  for the porter: that report is right, or it isn't
  /wip  /done  /close  /open         for the porter: still working on it, not any more, stop testing, start again
  /set muOS broken|unsupported|clear why     for the crew

python3 -m core.portal does everything that was asked. It looks at all that's open and not at one event, so nothing gets lost when a lot happens at
once. Then it looks for newer builds, of the ports and of their runtimes, and for ports where nothing happens any more."""
import datetime
import json
import pathlib
import re
import sys
import tempfile
from urllib.parse import quote, urlencode

from . import build as builder, intro
from .gh import SERVER, api, gh, hidden, hide, newest, pages, plain
from .tested import CATALOG, FIRMWARES, SCREENS
from .thread import DEVICES, MARKS, RESULTS, SAYS, Thread
from .unit import KINDS, Problem, unit

HOME, CORE, BOT = CATALOG["repo"], "kloptops/PortMaster-Core", "github-actions[bot]"
SITE = "https://{}.github.io/{}".format(*CORE.split("/"))
LABEL, READY, WIP, SILENT = "testing", "ready", "work in progress", "quiet"
KEY = "thread"
DONE = "rocket"   # our reaction on a comment that we've dealt with


# --- what somebody asks -----------------------------------------------------------------------------------------------

def ask(text):
    """(command, what's behind it, {field: value}, the rest) or None if it isn't a command"""
    lines = (text or "").replace("\r", "").strip().split("\n")
    m = re.match(r"^/([a-z]+)\b[ \t]*(.*)$", lines[0].strip()) if lines else None
    if not m:
        return None
    fields, rest = {}, lines[1:]
    while rest:
        f = re.match(r"^(port|device|firmware|screen|build)\s*:\s*(.*)$", rest[0].strip(), re.I)
        if not f and rest[0].strip():
            break
        if f:
            fields[f[1].lower()] = f[2].strip()
        rest = rest[1:]
        if not f and fields:
            break
    notes = re.split(r"^---\s*$", "\n".join(rest), maxsplit=1, flags=re.M)[0]  # below that line the button explains itself
    return m[1], m[2].strip(), fields, notes.strip()


def look(link):
    """What there is to know about a test build: {unit, title, repo, commit, tag, files, zip, size, needs, errors, findings, facts}"""
    link = link.strip().strip("<>").split("?")[0]
    m = re.match(r"^https://github\.com/([\w.-]+/[\w.-]+)/releases/(?:tag|download)/([\w.+-]+)(?:/([^/\s]+))?$", link, re.A)
    if not m:
        raise Problem("link to the page of a test build, like https://github.com/you/my-ports/releases/tag/mygame-build-7")
    repo, tag = m[1], m[2]
    rel = api(f"repos/{repo}/releases/tags/{tag}", ok404=True)
    if not rel:
        raise Problem(f"there's no release {tag} in {repo}, or it isn't public")
    if hidden(rel["body"], "build").get("unit"):
        return from_build(repo, rel)
    return from_zip(repo, rel, m[3])


def from_build(repo, rel):
    facts, asset = hidden(rel["body"], "build"), lambda end: next((x for x in rel["assets"] if x["name"].endswith(end)), None)
    note, name = asset(".build.json"), facts["unit"].split("/")[-1]
    about = json.loads(gh("api", f"repos/{repo}/releases/assets/{note['id']}", "-H", "Accept: application/octet-stream")) if note else {}
    zipped = asset(f"{name}.zip") or asset(f"{name}.squashfs") or asset(".squashfs")
    if not zipped or facts["unit"].split("/")[0] not in ("ports", "runtimes"):
        raise Problem("there's nothing to install in that build")
    needs = runtimes(repo, [x.removesuffix(".squashfs") for x in about.get("runtimes") or []])
    with tempfile.TemporaryDirectory() as t:
        u = texts(repo, facts["commit"], facts["unit"], t)
        title, f = named(u), intro.facts(u)
    # a runtime that PortMaster doesn't have yet is sent first. That's no reason not to test
    wrong = [f"{x['file']}: {x['message']}"[:300] for x in about.get("findings", []) if x["level"] == "ERROR" and not x["message"].startswith("needs the runtime")]
    return {"unit": facts["unit"], "title": title, "repo": repo, "commit": facts["commit"], "tag": rel["tag_name"], "link": rel["html_url"], "files": facts["files_hash"], "facts": f,
            "zip": zipped["browser_download_url"], "size": zipped["size"], "sha256": (zipped.get("digest") or "").removeprefix("sha256:"), "needs": needs, "errors": len(wrong), "findings": wrong[:8]}


def runtimes(repo, names):
    """The newest test builds of runtimes in a ports repo: [{name, url}]. One that isn't there is in PortMaster already."""
    out, mine = [], newest(pages(f"repos/{repo}/releases")) if names else []
    for r in names:
        there = next((x for x in mine if hidden(x["body"], "build").get("unit") == f"runtimes/{r}"), None)
        if there:
            file = next((x["browser_download_url"] for x in there["assets"] if x["name"] == f"{r}.squashfs"), there["html_url"])  # the one for handhelds
            out.append({"name": r, "url": file})
    return out


def from_zip(repo, rel, name):
    """A zip that wasn't made in a ports repo"""
    zips = [x for x in rel["assets"] if x["name"].endswith(".zip") and (not name or x["name"] == name)]
    if len(zips) != 1:
        raise Problem(f"link to the zip itself: that release has {len(zips)} zips")
    digest = (zips[0].get("digest") or "").removeprefix("sha256:")
    if not digest:
        raise Problem("GitHub doesn't know that file's checksum: attach it to the release again")
    with tempfile.TemporaryDirectory() as t:
        t = pathlib.Path(t)
        u = builder.unpack_port(zips[0]["browser_download_url"], digest, t / "zip", t / "cache")
        about = builder.build(u, t / "out")
        return {"unit": u.id, "title": named(u), "repo": repo, "commit": "", "tag": rel["tag_name"], "link": zips[0]["browser_download_url"], "files": about["files_hash"],
                "facts": {**intro.facts(u), "pictures": []}, "zip": zips[0]["browser_download_url"], "size": zips[0]["size"], "sha256": digest, "needs": [], "errors": 0, "findings": []}


def named(u):
    return str(u.info()["attr"]["title"] if u.kind == "ports" else u.info()["name"])


def texts(repo, commit, name, folder):
    """The port with only its texts, and the names of its pictures: enough to introduce it, and some ports are a gigabyte"""
    u = unit(name, folder)
    u.path.mkdir(parents=True)
    for f in api(f"repos/{repo}/contents/{quote(u.id)}?ref={commit}") or []:
        if f["type"] != "file" or "/" in f["name"]:
            continue
        text = f["name"].lower() in ("port.json", "runtime.json", "readme.md") and f["size"] < 200000
        (u.path / f["name"]).write_text(gh("api", f"repos/{repo}/contents/{quote(u.id)}/{quote(f['name'])}?ref={commit}", "-H", "Accept: application/vnd.github.raw") if text else "", "utf-8")
    return u


# --- the thread as people see it --------------------------------------------------------------------------------------

def button(title, body):
    """A link that opens a filled in issue: the person presses the green button, and we read it"""
    return f"{SERVER}/{HOME}/issues/new?" + urlencode({"title": title, "body": body + "\n\n---\nPress the green button. The robot does the rest and closes this."}, quote_via=quote)


def to_core(s):
    """PortMaster's own form, filled in. It finds this thread by itself, so nobody ticks the same boxes twice."""
    name = s["unit"].split("/")[-1]
    return f"{SERVER}/{CORE}/issues/new?" + urlencode({"template": "send.yml", "title": f"Send {name}", "link": s["build"]["link"], "notes": f"Tested in {SERVER}/{HOME}/issues/{s['number']}"}, quote_via=quote)


def text(s, f):
    """The issue. s: the thread's state, f: what introduces the port"""
    b, c = s["build"], s["cells"]
    page = f"{SITE}/testing.html#{s['number']}"
    if not s["open"]:
        top = "### This port isn't being tested any more"
    elif s["ready"]:
        top = f"### ✅ Ready for PortMaster\n\n@{s['by']}, it's tested enough: **[send it]({to_core(s)})**."
    else:
        top = "### 🧪 Help test this\n\n" + "Before it can go to PortMaster: " + "; ".join(s["missing"]) + "."
    needs = "".join(f"\n   - It also needs the runtime [{plain(n['name'])}]({n['url']}): put both in `autoinstall`" for n in b.get("needs", []))
    out = [top, "", f"1. **Get [{b['zip'].rsplit('/', 1)[-1]}]({b['zip']})**, build {b['n']}, {b['size'] / 1048576:.1f} MB. Put it in PortMaster's `autoinstall` folder and open PortMaster.{needs}",
           f"2. **[Say how it ran]({page})**", "", "Questions and longer stories: in a comment below.", ""]
    line = lambda n: f"| {MARKS[c.get(n)]} | {n} | {SAYS[c.get(n)]}" + (f": {plain(s['crew'][n]['why'])} ({plain(s['crew'][n]['by'])})" if n in s["crew"] else "") + " |"
    out += ["| | | |", "|---|---|---|", *map(line, FIRMWARES), "| | | |", *map(line, SCREENS), ""]
    if b.get("findings"):
        out += ["**The checks found:**", "", *[f"- {plain(x)}" for x in b["findings"]], ""]
    now = [r for r in s["reports"] if r["build"] == b["n"]]
    row = lambda r: f"| {r['id']} | {RESULTS[r['result']]} | {plain(r['by'])} | {plain(r['device'])}, {r['firmware']}, {plain(r['screen'])} | {plain(r['notes']) or ' '} | {'' if r['ok'] else '⏳'} |".replace("\n", " ")
    cell = lambda r: {**r, "notes": r["notes"].replace("|", "/"), "device": r["device"].replace("|", "/"), "screen": r["screen"].replace("|", "/")}
    if now:
        out += [f"**Reports about build {b['n']}**", "", "| | | | | | |", "|---|---|---|---|---|---|", *[row(cell(r)) for r in now[-60:]], ""]
    if any(not r["ok"] for r in now):
        out += [f"@{s['by']}, ⏳ is for you: [these reports are right]({button('Confirm reports: ' + s['title'], '/confirm all' + chr(10) + 'port: #' + str(s['number']))}), or write `/confirm 3` or `/drop 3 why` in a comment.", ""]
    if f:
        out += [intro.text(s["unit"], f, b.get("commit") or "HEAD", b["link"], repo=s["repo"]), ""]
    return "\n".join([*out, f"<sub>Put up by @{s['by']} from [{s['repo']}]({SERVER}/{s['repo']}). The robot writes this text.</sub>", "", hide(s, KEY)])


# --- GitHub -----------------------------------------------------------------------------------------------------------

def now():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Portal:
    def __init__(self):
        self.issues = pages(f"repos/{HOME}/issues?state=open")
        self.threads, self.facts = {}, {}

    # threads are only what the robot wrote itself: anybody can put anything in an issue of their own
    def state(self, issue):
        s = hidden(issue["body"], KEY) if issue["user"]["login"] == BOT and "pull_request" not in issue else {}
        return s if s.get("unit") else None

    def thread(self, number):
        number = int(re.sub(r"\D", "", str(number)) or 0)
        if number not in self.threads:
            issue = next((i for i in self.issues if i["number"] == number), None) or (number and api(f"repos/{HOME}/issues/{number}", ok404=True))
            s = self.state(issue) if issue else None
            if not s:
                raise Problem("that isn't a port in testing")
            self.threads[number] = Thread(s, now())
            self.facts[number] = {"kept": issue["body"]}
        self.threads[number].now = now()
        return self.threads[number]

    def of(self, name):
        """The number of the thread about a port, open ones first"""
        for n, t in self.threads.items():
            if t.s["unit"] == name:
                return n
        for state in ("open", "all"):
            for i in self.issues if state == "open" else pages(f"repos/{HOME}/issues?state=all&labels={LABEL}"):
                if (self.state(i) or {}).get("unit") == name:
                    return i["number"]

    def save(self, t):
        ready = t.settle()
        n, s = t.s["number"], t.s
        f = self.facts.get(n, {})
        old = f.get("kept", "")
        same = "" if f.get("new") or intro.START not in old else old[old.index(intro.START):old.index(intro.END) + len(intro.END)] + "\n\n"  # the introduction stays as it was
        body = self.fit(t, lambda: text(s, f.get("new")).replace("<sub>Put up by", same + "<sub>Put up by", 1))
        labels = [LABEL, *([READY] if s["ready"] else []), *([WIP] if s["wip"] else [])]
        api(f"repos/{HOME}/issues/{n}", "PATCH", title=s["title"], body=body, labels=labels, state="open" if s["open"] else "closed")
        if ready:
            self.say(n, f"🎉 @{s['by']}, **{plain(s['title'])} is tested enough.** [Send it to PortMaster]({to_core(s)}): the form is filled in, and it finds these tests by itself.")
        self.facts[n] = {"kept": body}

    def fit(self, t, write):
        """GitHub's limit is 65536 characters: old news goes first, then old reports, then long stories. Those are in the comments too."""
        s = t.s
        cut = lambda n: [{**r, "notes": r["notes"][:n]} for r in s["reports"]]
        for smaller in (lambda: None, lambda: s.update(log=[{**l, "notes": ""} if "notes" in l else l for l in s["log"]][-40:]),
                        lambda: s.update(reports=[r for r in s["reports"] if r["build"] == s["build"]["n"]]), lambda: s.update(reports=cut(200)),
                        lambda: s.update(reports=cut(40), log=s["log"][-15:]), lambda: s.update(reports=[r for r in s["reports"] if r["ok"]][-60:] or s["reports"][-60:])):
            smaller()
            body = write()
            if len(body) < 65000:
                return body
        raise Problem("that thread is full")

    def say(self, number, words):
        api(f"repos/{HOME}/issues/{number}/comments", "POST", body=words)

    # --- one thing that's asked ---------------------------------------------------------------------------------------

    def do(self, who, crew, words, here=None):
        """Returns what to answer. here: the thread it was written in, if it was a comment"""
        command, arg, fields, notes = ask(words)
        if command == "test":
            return self.put_up(who, crew, arg or fields.get("port", ""))
        t = self.thread(fields.get("port") or here or 0)
        n, s = t.s["number"], t.s
        mine = who.lower() == s["by"].lower() or crew
        link = f"[{plain(s['title'])}]({SERVER}/{HOME}/issues/{n})"

        def need(ok, whose):
            if not ok:
                raise Problem(f"only {whose} can do that")

        if command in RESULTS:
            if fields.get("build", str(s["build"]["n"])) != str(s["build"]["n"]):
                raise Problem(f"there's a newer build by now: {s['build']['n']}. Please try that one")
            device = fields.get("device", "")
            r = t.report(who, device, fields.get("firmware", ""), fields.get("screen") or DEVICES.get(device, ("",))[0], command, f"{arg}\n{notes}".strip())
            self.save(t)
            quoted = "".join(f"\n> {l}" for l in plain(r["notes"], lines=True).split("\n")) if r["notes"] else ""
            self.say(n, f"{RESULTS[command]} **{plain(who)}**: {SAYS[command]} on {plain(r['device'])}, {r['firmware']}, {plain(r['screen'])}" + (f"\n{quoted}" if quoted else "") +
                     ("" if r["ok"] else f"\n\n@{s['by']}, is that right? Write `/confirm {r['id']}` or `/drop {r['id']} why`."))
            return f"Thank you! It's in {link}."
        if command == "confirm":
            need(mine, f"{s['by']} or the crew")
            done = t.confirm(who, arg or "all"); self.save(t)
            return f"{len(done)} report{'' if len(done) == 1 else 's'} confirmed in {link}."
        if command == "drop":
            number, _, why = arg.partition(" ")
            need(mine or t.find(number)["by"].lower() == who.lower(), f"{s['by']}, the crew or whoever wrote it")
            t.drop(who, number, why or notes); self.save(t)
            return f"That report is gone from {link}."
        if command == "set":
            need(crew, "the crew")
            m = re.match(r"^(.+?)\s+(works|issues|broken|unsupported|clear)\b\s*(.*)$", arg)
            if not m:
                raise Problem("write it like this: `/set muOS unsupported it needs two sticks`")
            t.set(who, m[1], m[2], m[3] or notes); self.save(t)
            return f"Done in {link}."
        if command in ("wip", "done", "close", "open"):
            need(mine, f"{s['by']} or the crew")
            {"wip": lambda: t.work_in_progress(who, True), "done": lambda: t.work_in_progress(who, False), "close": lambda: t.close(who, arg or notes), "open": lambda: t.reopen(who)}[command]()
            self.save(t)
            return f"Done in {link}."
        raise Problem(f"I don't know /{command}")

    def put_up(self, who, crew, link):
        got = look(link)
        owner = got["repo"].split("/")[0]
        shared = owner.lower() != who.lower() and (api(f"users/{owner}", ok404=True) or {}).get("type") == "Organization"
        if not crew and owner.lower() != who.lower() and not shared:
            raise Problem(f"that's from {owner}'s repo, so {owner} has to put it up")
        n = self.of(got["unit"])
        if n:
            t = self.thread(n)
            if not crew and t.s["by"].lower() != who.lower() and t.s["repo"] != got["repo"]:
                raise Problem(f"{t.s['by']} is testing that port already, in {SERVER}/{HOME}/issues/{n}. Talk to them there")
            t.reopen(who)
        else:
            t = Thread.new(got["unit"], got["title"], who if owner.lower() == who.lower() or shared else owner, got["repo"], now(), got["facts"].get("about", ""))
            t.s["number"] = n = api(f"repos/{HOME}/issues", "POST", title=got["title"], body="The robot is writing this.", labels=[LABEL])["number"]
            self.threads[n] = t
        if not self.newer(t, who, got):
            self.save(t)
            return f"That build is up already: {SERVER}/{HOME}/issues/{n}"
        return f"**{plain(t.s['title'])}** is up for testing: {SITE}/testing.html#{n}\n\nGive people that link. You get a message here on GitHub for every report."

    def newer(self, t, who, got):
        """Another build in a thread. False if it's the one that's there"""
        s = t.s
        first = not s.get("build")
        if not t.build(who, got["link"], got["files"], **{k: got[k] for k in ("tag", "zip", "size", "sha256", "commit", "needs", "errors", "findings")}):
            return False
        s["title"], s["repo"], s["about"] = got["title"][:100], got["repo"], " ".join(got["facts"].get("about", "").split())[:400]
        s["picture"] = next((f"{SERVER}/{got['repo']}/raw/{got['commit']}/{got['unit']}/{quote(p)}" for p in got["facts"].get("pictures", [])), "")
        s["picture"] = s["picture"].replace(f"{SERVER}/{got['repo']}/raw/", f"https://raw.githubusercontent.com/{got['repo']}/")
        self.facts[s["number"]] = {"new": got["facts"]}
        self.save(t)
        if not first:
            names = sorted({r["by"] for r in s["reports"]} - {s["by"]})
            self.say(s["number"], f"📦 **Build {s['build']['n']} is up:** [{got['zip'].rsplit('/', 1)[-1]}]({got['zip']})\n\n" + ("It has the same files, so the reports still count." if any(r["build"] == s["build"]["n"] for r in s["reports"]) else
                     "The game or its script changed, so it has to be tried again." + (f" {' '.join('@' + n for n in names[:10])}, can you?" if names else "")))
        return True

    # --- everything that's asked --------------------------------------------------------------------------------------

    def refresh(self):
        """Newer builds first: a report can be about one that the thread doesn't know yet"""
        for i in list(self.issues):
            if s := self.state(i):
                try:
                    self.look_for_newer(self.thread(i["number"]))
                except Problem as e:  # a repo that's gone doesn't stop the others
                    print(f"::warning::{s['unit']}: {str(e).splitlines()[0]}")

    def run(self):
        self.refresh()
        for i in sorted(self.issues, key=lambda i: i["number"]):
            if "pull_request" in i or self.state(i) or not ask(i["body"]):
                continue
            ok, answer = self.answer(i["user"]["login"], i["author_association"], i["body"])
            self.say(i["number"], answer)
            api(f"repos/{HOME}/issues/{i['number']}", "PATCH", state="closed", state_reason="completed" if ok else "not_planned")
        since = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
        for c in pages(f"repos/{HOME}/issues/comments?since={since}&sort=created&direction=asc"):
            here = int(c["issue_url"].rsplit("/", 1)[-1])
            if c["user"]["login"] == BOT or c["reactions"].get(DONE) or not ask(c["body"]):
                continue
            ok, answer = self.answer(c["user"]["login"], c["author_association"], c["body"], here)
            api(f"repos/{HOME}/issues/comments/{c['id']}/reactions", "POST", content=DONE)
            if not ok:
                self.say(here, answer)

    def answer(self, who, role, words, here=None):
        try:
            said = self.do(who, role in ("OWNER", "MEMBER", "COLLABORATOR"), words, here)
            print(f"{who}: {words.splitlines()[0][:80]}")
            return True, said
        except Problem as e:
            print(f"{who}: {words.splitlines()[0][:80]}: {e}")
            return False, f"@{who}, **that didn't work:** {plain(e, lines=True)[:1500]}"

    def sweep(self):
        for i in list(self.issues):
            s = self.state(i)
            if not s:
                continue
            try:
                t = self.thread(i["number"])
                days = t.quiet_days()
                if days >= CATALOG["close"]:
                    t.close("", f"nothing happened for {days} days")
                    self.save(t)
                    self.say(i["number"], f"Nothing happened here for {days} days, so this is closed. @{t.s['by']}, write `/open` to go on.")
                elif days >= CATALOG["quiet"] and SILENT not in [l["name"] for l in i["labels"]]:
                    api(f"repos/{HOME}/issues/{i['number']}/labels", "POST", labels=[SILENT])
            except Problem as e:
                print(f"::warning::{s['unit']}: {str(e).splitlines()[0]}")

    def look_for_newer(self, t):
        s = t.s
        if not s["build"].get("commit"):
            return
        latest = next((r for r in newest(api(f"repos/{s['repo']}/releases?per_page=60")) if hidden(r["body"], "build").get("unit") == s["unit"]), None)
        if latest and latest["html_url"] != s["build"]["link"]:
            self.newer(t, s["by"], look(latest["html_url"]))
            return
        needs = runtimes(s["repo"], [n["name"] for n in s["build"].get("needs", [])])
        if needs and needs != s["build"]["needs"]:
            s["build"]["needs"] = needs
            t.log("runtime", s["by"], names=[n["name"] for n in needs])
            self.save(t)
            self.say(s["number"], "🔧 **There's a newer build of the runtime:** " + ", ".join(f"[{plain(n['name'])}]({n['url']})" for n in needs) + ". Please use that one from now on. The port itself is the same.")


def results(unit_id, files_hash=None, sha256=None):
    """For PortMaster-Core: the thread that tested this build, or None: {url, ready, ticks: [firmwares, screens], people}. By files_hash it's what
    the build says about itself, which is good enough to fill in a form. By sha256 it's GitHub's own checksum of the file people installed."""
    try:
        threads = api(f"repos/{HOME}/issues?labels={LABEL}&state=all&per_page=100&sort=updated", ok404=True) or []
    except Problem as e:  # then people tick the boxes themselves, like before
        print(f"::warning::can't see the ports in testing: {str(e).splitlines()[0]}")
        return None
    for i in threads:
        s = hidden(i["body"], KEY) if i["user"]["login"] == BOT else {}
        b = s.get("build", {})
        if s.get("unit") == unit_id and (b.get("sha256") == sha256 if sha256 else files_hash and b.get("files") == files_hash):
            ran = [[n for n in names if s["cells"].get(n) in ("works", "issues")] for names in (FIRMWARES, SCREENS)]
            return {"url": f"{SERVER}/{HOME}/issues/{i['number']}", "ready": bool(s.get("ready")), "ticks": ran, "people": len({r["by"] for r in s["reports"] if r["ok"] and r["build"] == s["build"]["n"]})}
    return None


if __name__ == "__main__":
    try:
        portal = Portal()
        portal.run()
        portal.sweep()
    except Problem as e:
        print(f"::error::{str(e).splitlines()[0]}")
        sys.exit(str(e))
