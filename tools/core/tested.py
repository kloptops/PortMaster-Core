"""What a port was tested on, as ticks: in the "send a port" form by whoever sends it, then in the pull request, where the crew ticks what
testers report. The lists are in testing.json. The form
(.github/ISSUE_TEMPLATE/send.yml) has them too: a test makes sure of that."""
import json
import pathlib
import re

from .gh import hidden, hide

CATALOG = json.loads((pathlib.Path(__file__).parent / "testing.json").read_text("utf-8"))
FIRMWARES, SCREENS = ([x["name"] for x in CATALOG[k]] for k in ("firmwares", "screens"))
FIRMWARE, SCREEN = "Which firmwares does it run on?", "On which screens?"  # the questions in the form
ENOUGH = (CATALOG["enough"]["firmwares"], CATALOG["enough"]["screens"])  # before it can be sent
KEY, END = "tests", "<!-- /tests -->"


def ticks(form):
    """The boxes that are ticked in the form. Only the ones we know: anybody can write anything in an issue"""
    out = []
    for question, known in ((FIRMWARE, FIRMWARES), (SCREEN, SCREENS)):
        part = re.search(rf"^### {re.escape(question)}\s*$(.*?)(?=^### |\Z)", form.replace("\r", ""), re.S | re.M)
        there = {m[1].strip() for m in re.finditer(r"^- \[[xX]\] (.+)$", part[1], re.M)} if part else set()
        out.append([k for k in known if k in there])
    return out


def not_enough(ticked):
    """What to say if it hasn't been tested enough to be sent, else None. ticked: [firmwares, screens]"""
    firmwares, screens = ticked
    if len(firmwares) >= ENOUGH[0] and len(screens) >= ENOUGH[1]:
        return None
    count = lambda n, what: f"{n} {what}{'' if n == 1 else 's'}"
    return (f"it has to be tested before it's sent: on at least {count(ENOUGH[0], 'firmware')} and {count(ENOUGH[1], 'screen size')}. "
            f"Ticked so far: {', '.join(firmwares + screens) or 'nothing'}.\n\n"
            "Don't have the devices? [Put your test build up for testing](https://kloptops.github.io/PortMaster-Core/testing.html#put-up): what people report there counts by itself. "
            "Changes to texts and pictures don't need any of this.")


def both(a, b):
    """Ticks from two places, in the order of the lists"""
    return [[k for k in known if k in x or k in y] for known, x, y in zip((FIRMWARES, SCREENS), a, b)]


def matrix(ticked, of):
    line = lambda known, on: "\n".join(f"- [{'x' if k in on else ' '}] {k}" for k in known)
    return "\n".join([hide({"of": of}, KEY), "**Tested on**", "", line(FIRMWARES, ticked[0]), "", "Screens:", "", line(SCREENS, ticked[1]), END])


def put(body, of, ticked=None):
    """The pull request's text with the boxes for the version `of` (a build hash). Ticks for another version go, and without a new zip there's
    nothing to test and no boxes. `ticked`: what the form said, else what's ticked there now stays."""
    there = re.search(rf"<!-- {KEY}: .*?{END}\n*", body, re.S)
    if of and there and not ticked and hidden(body, KEY).get("of") == of:
        return body
    new = matrix(ticked or ((), ()), of) + "\n\n" if of else ""
    return body[:there.start()] + new + body[there.end():] if there else new + body
