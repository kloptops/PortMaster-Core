# Reviewing

Every pull request has one comment from the robot. Its first line says where things stand and whose turn it is.

| It says | You |
|---|---|
| ❌ things to fix | Nothing. The porter fixes them |
| ⏳ waiting for the `build` label | Read the changes. Nothing looks hostile? Add the label. GitHub builds the zip in about a minute, or longer if it compiles |
| ⏳ waiting for testing | Install the zip from the comment. When it's good on enough devices, add the `tested` label |
| ⏳ waiting for approvals | Approve it if you agree: Files changed, **Review changes**, **Approve** |
| ✅ ready to merge | Merge. It goes out with the next release |

- **Comment and suggest as always.** Press the ± button on a line. You can also push a fix to the branch: it stays when the porter sends the next version.
- **Everything that changed is in "Files changed",** compared with what PortMaster has now. It doesn't matter if it comes from another person or another repo.
- **`files.txt` has a line for every file you can't read,** like programs, fonts and archives. `a.zip > b.so` is `b.so` inside `a.zip`. A line that changed is a file that changed.
- **Files you can't read here** (pictures inside the game, big files) are in our data repo once `build` is on: "Every file that changes" in the comment goes there. Comment on the
  pull request here, not there.
- **Start with "Look at these first"** in the comment: new owners, programs nobody else ships, archives nobody can open, and lines that go online or change the device.
- **Before adding `build`,** read `build.sh` and the patches if there are any. They run on GitHub's computers with no access to anything of ours,
  but testers will install what they make.
- **`tested` means that exact zip.** If the script or the game changes, both labels come off by themselves. A new description or picture doesn't touch them.
- **How long it takes:** each port is built on its own machine at the same time, so five heavy ones take as long as the slowest. A fix that doesn't touch the recipe reuses the programs compiled before.
- **Want the zip made again?** Take the `build` label off and put it back.
- **`listing only`** needs no zip and no testing: read it and merge.
- **An include** (`includes/`, like gmloader) is used by many ports, so a version that's in never changes. A newer one goes beside it, and ports move to it when they're tested.
- **"Somebody else's change got in first"** means both changed the same port. `/update` puts the two together on top of what's here now.
- **No comment from the robot?** On somebody's first pull request GitHub waits for you: press "Approve and run workflows" at the bottom. Ports sent with the form don't need it.
- **Two of you have to approve it,** whatever it is. (Switched off while one person tries this out: `ENOUGH` in `tools/core/ci.py`.) If you sent the port yourself, yours doesn't count. If what ships changes after you approved, approve it again; a better
  text doesn't matter. "Request changes" holds it up until you approve it, or somebody dismisses that.
- **Old ports** were made before some of the rules. In a port added before 26 January 2024, what was wrong already is only a note. Newer ones get cleaned up by
  whoever changes them next. (`CLEAN_SINCE` in `tools/core/unit.py` is that day.)
- **A change of only texts and pictures** is judged on those files alone, and can be about a thousand ports at once: no new zips, so nobody is asked to update.

## What if there's something bad in it?

Nobody can promise there isn't, but it has to get past all of this:

- A program can't come in quietly. Each one is a line in `files.txt`, also inside archives, and the comment names the ones no other port ships.
- The bot makes the list again from the porter's repo and compares. A list that leaves something out is an error.
- Scripts are here to be read. The comment points at lines that go online, hide a command, change the device or delete things outside the port.
- Ask for a recipe when a program is new. Then we compile it, from source anybody can read.
- What was tested is what ships. Nobody can swap it afterwards.

A program we didn't compile can still do anything. If you don't know the porter and nobody can say where a program came from, don't merge it.

## Releasing

Merging releases nothing by itself. When it's time: **Actions**, **Release**, **Run workflow**. First leave the box off: it lists what would go out. Then run it again
with the box ticked. It takes everything merged since the last release, and ships the same zips that were tested.

A port that was merged without a tested zip isn't lost. Players keep the version they had until there is one, and the list says so.

## A legacy port needs a fix

A text, a picture or the script can be changed right here. Changing the game's files means somebody has to adopt it: `./port pull NAME` puts the whole port in their
ports repo, and they send it like any other.
