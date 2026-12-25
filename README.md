# PortMaster-Core

Every PortMaster port, in a repo small enough to clone. **This is a proof of concept.**

| I want to... | |
|---|---|
| **send a port, or a new version of one** | [Fill in the form](../../issues/new?template=send.yml): it only asks for a link. New to this? Start with [Your first port](CONTRIBUTING.md) |
| **fix a description, a picture or a script** | Open the file here in [ports/](ports), press the pencil, press "Propose changes" |
| **review ports** | [REVIEWING.md](REVIEWING.md) |

## How it fits together

```
 a porter's own repo                 PortMaster-Core (here)               players
 ───────────────────                 ──────────────────────               ───────
 ports/mygame/                       ports/mygame/
   My Game.sh          "send"          everything a person can read ────►  ports.json
   port.json          ───────►         files.txt: a list of the rest
   README, pictures                    source.toml: "the whole port is
   mygame/  (the game)                   there, at this commit"
   build.sh (the recipe)                    │
        │                                   ▼
        ▼                            the crew looks, GitHub builds it
   test zips with a link             from that commit, testers try it  ─►  mygame.zip
```

- **Porters keep the whole port in their own repo.** Pushing makes a test zip with its own link.
- **One pull request shows everything that changed in a port,** whoever sends it and from whichever repo. What a person can read is here as it is. Every
  other file is a line in `files.txt`, and so are the programs and scripts inside archives. `source.toml` pins the whole port to one exact commit.
- **PortMaster keeps its own copy of every port,** whole, in a data repo ([data.toml](data.toml)). The bot makes it when the crew asks for a zip, and builds from that. So a
  porter's repo can change or disappear, and nothing we ship depends on it. Texts fixed here are copied there too.
- **The bot writes all of that,** so nobody has to know which file goes where.
- **The crew decides when to release.** Merging releases nothing by itself: a release takes everything merged since the last one.
- **What ships is built here,** from that commit, and it's the same zip that was tested. If the port has a recipe, that means compiled from source.
- **Changing a description or a picture never makes a new zip,** so nobody is told to update for a typo.
- **Only this repo makes `ports.json`.** Porters' repos make zips to test, and forks of this one release nothing.

Ports that haven't moved yet are *legacy* entries: their `source.toml` points at PortMaster-New, and players keep the zip they have.
They stop being legacy when somebody sends a new version.

## For people working on the tools

Python 3.8 or newer, nothing to install. `PYTHONPATH=tools python3 -m unittest discover -s tests`

| | |
|---|---|
| `tools/core/unit.py` | what a port is, what's wrong with it, and its build hash (does a change need a new zip?) |
| `tools/core/details.py` | the texts in `port.json`, and `gameinfo.xml` |
| `tools/core/build.py` | fetching, compiling with [Boatyard](https://github.com/kloptops/boatyard), and the zip |
| `tools/core/layout.py` | how a port looks here, `files.txt`, and what a reviewer should look at first |
| `tools/core/send.py` | bringing a port in, keeping what reviewers changed |
| `tools/core/data.py`, `data.toml` | PortMaster's own copies of the ports, in a few repos |
| `tools/core/listing.py` | `ports.json`, the picture zips and `records.json` |
| `tools/core/check.py` | our layout checks, then [pmcheck](https://github.com/PortsMaster/pmcheck) at the commit in `tools/pmcheck.version` |
| `tools/core/ci.py` | what the workflows run |
| `tools/core/porter.py` | `./port` in a ports repo |
| `tools/core/index.py`, `web/` | the web page that lists every port |
| `tools/core/backup.py` | keeps copies of porters' repos, in case one disappears |
| `tools/core/legacy.py` | adds entries for ports that are still in PortMaster-New |

`tools/core/tomli` is [tomli](https://github.com/hukkin/tomli) (MIT).
