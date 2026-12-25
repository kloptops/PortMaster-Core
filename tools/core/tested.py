"""What a port was tested on, as ticks: in the "send a port" form by whoever sends it, then in the pull request, where the crew ticks what
testers report. The form (.github/ISSUE_TEMPLATE/send.yml) has the same lists: a test makes sure of that."""
import re

from .gh import hidden, hide

FIRMWARES = ("AmberELEC", "dArkOS", "Knulli", "muOS", "ROCKNIX (Libmali)", "ROCKNIX (Panfrost)", "ROCKNIX (Adreno)")
SCREENS = ("480x320", "640x480", "720x720", "Bigger, like 1280x720")
FIRMWARE, SCREEN = "Which firmwares does it run on?", "On which screens?"  # the questions in the form
ENOUGH = (2, 1)  # how many firmwares and screens before it can be sent
KEY, END = "tests", "<!-- /tests -->"


def ticks(form):
    """The boxes that are ticked in the form. Only the ones we know: anybody can write anything in an issue"""
    out = []
    for question, known in ((FIRMWARE, FIRMWARES), (SCREEN, SCREENS)):
        part = re.search(rf"^### {re.escape(question)}\s*$(.*?)(?=^### |\Z)", form.replace("\r", ""), re.S | re.M)
        there = {m[1].strip() for m in re.finditer(r"^- \[[xX]\] (.+)$", part[1], re.M)} if part else set()
        out.append([k for k in known if k in there])
    return out


def not_enough(form):
    """What to say if it hasn't been tested enough to be sent, else None"""
    firmwares, screens = ticks(form)
    if len(firmwares) >= ENOUGH[0] and len(screens) >= ENOUGH[1]:
        return None
    count = lambda n, what: f"{n} {what}{'' if n == 1 else 's'}"
    return (f"it has to be tested before it's sent: on at least {count(ENOUGH[0], 'firmware')} and {count(ENOUGH[1], 'screen size')}. "
            f"Ticked so far: {', '.join(firmwares + screens) or 'nothing'}.\n\n"
            "Don't have the devices? Give people the link to your test zip, for example on PortMaster's Discord, and tick what they report. "
            "Changes to texts and pictures don't need any of this.")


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
