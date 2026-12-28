"""One port in testing: its builds, who tried it on what, and if that's enough. Only the rules, nothing here talks to GitHub (portal.py does).

A report counts when the porter has confirmed it, for the build it was about. A new build with the same files keeps them; a changed one starts
again, and the old reports stay to look at."""
import datetime
import re

from .gh import plain
from .tested import CATALOG, FIRMWARES, SCREENS
from .unit import Problem

RESULTS = {"works": "✅", "issues": "⚠️", "broken": "❌"}
MARKS = {**RESULTS, "waiting": "⏳", "unsupported": "➖", None: "⬜"}
SAYS = {"works": "works", "issues": "works, with problems", "broken": "doesn't work", "waiting": "waiting for the porter", "unsupported": "not supported", None: "not tested"}
DEVICES = {name: (screen, firmwares) for name, screen, firmwares in CATALOG["devices"]}
ENOUGH, QUIET, CLOSE = CATALOG["enough"], CATALOG["quiet"], CATALOG["close"]


def screen_for(size):
    """The screen in the catalog that a size like 1920x1080 counts for"""
    if size in SCREENS:
        return size
    try:
        w, h = map(int, size.lower().replace("×", "x").split("x"))
    except ValueError:
        return None
    return SCREENS[-1] if w * h > 640 * 480 else None


def known(word, names):
    """The name from the catalog that somebody means: "rocknix panfrost" is ROCKNIX (Panfrost)"""
    key = lambda s: "".join(c for c in s.lower() if c.isalnum())
    hit = [n for n in names if key(n) == key(word)] or [n for n in names if key(word) and key(n).startswith(key(word))]
    return hit[0] if len(hit) == 1 else None


class Thread:
    """`s` is everything there is to know, as plain data: it's kept in the GitHub issue, and the web page reads it"""

    def __init__(self, state, now):
        self.s, self.now = state, now
        for k, v in (("reports", []), ("crew", {}), ("log", []), ("builds", 0), ("wip", False), ("open", True)):
            self.s.setdefault(k, v)

    @classmethod
    def new(cls, unit, title, by, repo, now, about=""):
        return cls({"unit": unit, "title": title[:100], "by": by, "repo": repo, "about": about[:400], "since": now}, now)

    def log(self, what, who, **more):
        self.s["log"] = [*self.s["log"], {"at": self.now, "what": what, "who": who, **more}][-80:]
        self.s["active"] = self.now

    # --- what people do -----------------------------------------------------------------------------------------------

    def build(self, who, link, files_hash, **more):
        """A test zip: the first one, or a newer one. Returns False if it's the one that's here already."""
        old = self.s.get("build") or {}
        if old.get("link") == link:
            return False
        same = old.get("files") == files_hash
        theirs = re.search(r"-build-(\d{1,6})$", more.get("tag") or "")  # the number on the porter's own page, if it goes on from ours
        self.s["builds"] = max(self.s["builds"] + 1, int(theirs[1]) if theirs else 0)
        self.s["build"] = {"n": self.s["builds"], "link": link, "files": files_hash, "at": self.now, **more}
        for r in self.s["reports"]:
            if same and r["build"] == old["n"]:
                r["build"] = self.s["builds"]
        fresh = [r for r in self.s["reports"] if r["build"] == self.s["builds"]]
        self.s["reports"] = [r for r in self.s["reports"] if r not in fresh][-40:] + fresh
        if not same:
            self.s["crew"] = {k: v for k, v in self.s["crew"].items() if v["result"] == "unsupported"}
        self.log("build" if old else "new", who, n=self.s["builds"], **({"same": True} if same else {}))
        return True

    def report(self, who, device, firmware, screen, result, notes=""):
        """Returns the report. The same person, device and firmware again replaces the older one."""
        if not self.s["open"]:
            raise Problem("this port isn't being tested any more")
        fw, size = known(firmware, FIRMWARES), screen_for(screen.strip())
        if not fw:
            raise Problem(f"'{plain(firmware)[:40]}' isn't one of: {', '.join(FIRMWARES)}")
        if not size:
            raise Problem(f"'{plain(screen)[:20]}' isn't a screen size that counts. It's one of {', '.join(SCREENS)}, or the exact size, like 1920x1080")
        if not device.strip():
            raise Problem("say which device it was")
        n = self.s["build"]["n"]
        self.s["reports"] = [r for r in self.s["reports"] if not (r["by"].lower() == who.lower() and r["build"] == n and (r["device"], r["firmware"]) == (device.strip()[:60], fw))]
        r = {"id": self.s.get("last", 0) + 1, "by": who, "device": device.strip()[:60], "firmware": fw, "screen": screen.strip()[:20], "counts": size, "result": result,
             "notes": notes.strip()[:600], "build": n, "at": self.now, "ok": who.lower() == self.s["by"].lower()}
        self.s["last"] = r["id"]
        self.s["reports"].append(r)
        self.log("report", who, id=r["id"], device=r["device"], firmware=fw, screen=r["screen"], result=result, notes=r["notes"][:300])
        return r

    def find(self, number):
        r = next((r for r in self.s["reports"] if str(r["id"]) == str(number).lstrip("#")), None)
        if not r:
            raise Problem(f"there's no report {plain(number)[:10]} here")
        return r

    def confirm(self, who, number):
        which = [r for r in self.waiting()] if str(number).lower() == "all" else [self.find(number)]
        for r in which:
            if not r["ok"]:
                r["ok"] = True
                self.log("confirm", who, id=r["id"], tester=r["by"], firmware=r["firmware"], device=r["device"])
        return which

    def drop(self, who, number, why=""):
        r = self.find(number)
        self.s["reports"].remove(r)
        self.log("drop", who, id=r["id"], tester=r["by"], why=why[:300])
        return r

    def set(self, who, column, result, why):
        """The crew decides about one firmware or screen"""
        name = known(column, FIRMWARES) or known(column, SCREENS)
        if not name:
            raise Problem(f"'{plain(column)[:40]}' isn't a firmware or a screen")
        if result == "clear":
            self.s["crew"].pop(name, None)
        elif not why.strip():
            raise Problem("say why: everybody can read it")
        else:
            self.s["crew"][name] = {"result": result, "why": why.strip()[:300], "by": who}
        self.log("set", who, column=name, result=result, why=why.strip()[:300])
        return name

    def work_in_progress(self, who, on):
        if self.s["wip"] != on:
            self.s["wip"] = on
            self.log("wip" if on else "unwip", who)

    def close(self, who, why=""):
        if self.s["open"]:
            self.s["open"] = False
            self.log("close", who, why=why[:300])

    def reopen(self, who):
        if not self.s["open"]:
            self.s["open"] = True
            self.log("reopen", who)

    # --- what it adds up to -------------------------------------------------------------------------------------------

    def current(self):
        return [r for r in self.s["reports"] if r["build"] == self.s["build"]["n"]]

    def waiting(self):
        return [r for r in self.current() if not r["ok"]]

    def cell(self, name):
        """What there is to say about one firmware or screen. The worst report counts: one device where it breaks is worth knowing."""
        if name in self.s["crew"]:
            return self.s["crew"][name]["result"]
        about = [r for r in self.current() if name in (r["firmware"], r["counts"])]
        sure = [r["result"] for r in about if r["ok"]]
        return next((x for x in ("broken", "issues", "works") if x in sure), "waiting" if about else None)

    def cells(self):
        return {n: self.cell(n) for n in [*FIRMWARES, *SCREENS]}

    def missing(self):
        """What has to happen before it can be sent to PortMaster. Empty: it's ready."""
        c, out = self.cells(), []
        runs = lambda names: [n for n in names if c[n] in ("works", "issues")]
        left = ENOUGH["firmwares"] - len(runs(FIRMWARES))
        if self.s["build"].get("errors"):
            n = self.s["build"]["errors"]
            out.append(f"the checks found {n} thing{'' if n == 1 else 's'} to fix")
        if left > 0:
            out.append(f"it has to run on {left} more firmware{'' if left == 1 else 's'}")
        if len(runs(SCREENS)) < ENOUGH["screens"]:
            out.append("it has to run on a screen size from the list")
        people = {r["by"].lower() for r in self.current() if r["ok"]}
        if len(people | {self.s["by"].lower()}) < ENOUGH["people"]:
            out.append("somebody else than the porter has to try it")
        broken = [n for n in FIRMWARES if c[n] == "broken"]
        if broken:
            out.append(f"it doesn't work on {', '.join(broken)}")
        if self.waiting():
            n = len(self.waiting())
            out.append(f"{n} report{' is' if n == 1 else 's are'} waiting for the porter")
        if self.s["wip"]:
            out.append("the porter is still working on it")
        return out

    def settle(self):
        """Works out the result and remembers it, for the web page. True if it has just become ready."""
        was = self.s.get("ready", False)
        self.s["cells"], self.s["missing"] = {k: v for k, v in self.cells().items() if v}, self.missing()
        self.s["ready"] = not self.s["missing"] and self.s["open"]
        if self.s["ready"] and not was:
            self.log("ready", "")
        return self.s["ready"] and not was

    def quiet_days(self):
        then = datetime.datetime.fromisoformat(self.s.get("active", self.s["since"]).replace("Z", "+00:00"))
        return (datetime.datetime.fromisoformat(self.now.replace("Z", "+00:00")) - then).days
