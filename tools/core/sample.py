"""Made up threads for the testing pages, so people can see what it's like before there's anything real. The names and reports are invented, but
the rules that work out the result are the real ones (thread.py)."""
import datetime

from .gh import hide
from .thread import Thread

RAW = "https://raw.githubusercontent.com/kloptops/PortMaster-Ports/main"


class Story:
    def __init__(self, number, name, title, about, by, picture="screenshot.jpg", build=1):
        self.day, self.talk, self.minutes = 0, [], 0
        self.t = Thread.new(f"ports/{name}", title, by, f"{by}/my-ports", self.now(), about)
        self.t.s.update(number=number, picture=f"{RAW}/ports/{name}/{picture}")
        self.build(build)

    def now(self):  # days from 0: the page turns them into days before today
        return (datetime.datetime(2000, 1, 1, 9) + datetime.timedelta(days=self.day, minutes=self.minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")

    def after(self, days=0, minutes=25):
        self.day, self.minutes = self.day + days, self.minutes + minutes
        self.t.now = self.now()
        return self

    def build(self, n, files=None, errors=0):
        s = self.t.s
        name, page = s["unit"].split("/")[1], f"https://github.com/{s['repo']}/releases"
        self.t.build(s["by"], f"{page}/tag/{name}-build-{n}", files or f"files {n}", tag=f"{name}-build-{n}", zip=f"{page}/download/{name}-build-{n}/{name}.zip", size=231000 + n * 7000, commit="", errors=errors,
                     needs=[{"name": "gemrb_0.9.6", "url": page}] if "GemRB" in s["about"] else [], findings=["port.json: isn't filled in completely"] if errors else [])
        return self

    def report(self, who, device, firmware, screen, result="works", notes="", ok=False):
        r = self.t.report(who, device, firmware, screen, result, notes)
        if ok:
            self.after(minutes=40)
            self.t.confirm(self.t.s["by"], r["id"])
        return self

    def says(self, who, words):
        self.talk.append({"user": {"login": who}, "body": words, "created_at": self.now()})
        return self

    def issue(self):
        self.t.settle()
        s = self.t.s
        return {"number": s["number"], "title": s["title"], "state": "open" if s["open"] else "closed", "user": {"login": "github-actions[bot]"}, "body": hide(s, "thread"), "talk": self.talk}


def threads():
    a = Story(12, "baldursgate", "Baldur's Gate", "Your foster father is murdered on the road from Candlekeep, and someone wants you dead too. Runs on GemRB.", "porter-ann")
    a.after(0, 50).report("porter-ann", "Anbernic RG35XX (2024)", "ROCKNIX (Panfrost)", "640x480", notes="Played to the Friendly Arm Inn. 60 fps.")
    a.after(1).says("tester-bo", "Does it need the Enhanced Edition, or the old CDs?").after(0, 12).says("porter-ann", "The old one. GOG gives you both when you buy the Enhanced Edition.")
    a.after(0, 90).report("tester-bo", "Anbernic RG CubeXX", "muOS", "720x720", "issues", "Runs fine, but the text in the journal is tiny.", ok=True)
    a.after(1).report("tester-cy", "Anbernic RG353V", "dArkOS", "640x480", notes="Character made, first fight won. Quick save works.")

    b = Story(9, "icewinddale", "Icewind Dale", "Lead six adventurers into the frozen north. Runs on GemRB.", "porter-ann", build=3)
    b.after(0, 30).report("porter-ann", "Anbernic RG35XX (2024)", "ROCKNIX (Panfrost)", "640x480").after(1).report("tester-cy", "Anbernic RG351V", "AmberELEC", "640x480", "broken", "Black screen after the first movie. Log is in the comments.", ok=True)
    b.after(0, 20).says("tester-cy", "It stops at `failed to open /dev/dri/card0`.").after(1).says("porter-ann", "Found it, thanks! Build 2 is coming.").after(0, 60).build(4)
    b.after(1).report("tester-cy", "Anbernic RG351V", "AmberELEC", "640x480", notes="Fixed!", ok=True).after(0, 200).report("tester-dee", "Powkiddy X55", "ROCKNIX (Libmali)", "1280x720", notes="An hour in Easthaven.", ok=True)
    b.after(0, 40).report("tester-bo", "Anbernic RG CubeXX", "Knulli", "720x720", ok=True).after(0, 15).report("porter-ann", "Anbernic RG353V", "dArkOS", "640x480")

    c = Story(14, "fallout2", "Fallout 2", "It's been 80 long years since your ancestors trod across the wastelands. Bring your own copy of the game.", "porter-eli", build=7)
    c.after(0, 10).report("porter-eli", "Retroid Pocket 6", "ROCKNIX (Adreno)", "1920x1080", notes="The save menu still needs work.")
    c.t.work_in_progress("porter-eli", True)

    d = Story(5, "planescapetorment", "Planescape: Torment", "What can change the nature of a man? Runs on GemRB.", "porter-ann", build=2)
    d.after(0, 70).report("tester-dee", "Retroid Pocket 5", "ROCKNIX (Adreno)", "1920x1080", ok=True).after(2).report("tester-bo", "Anbernic RG35XX H", "Knulli", "640x480", "issues", "Stutters when a lot of rats are on screen.", ok=True)
    d.t.set("crew-fay", "480x320", "unsupported", "The text can't be read on a screen that small.")
    return [s.issue() for s in (a, c, b, d)]
