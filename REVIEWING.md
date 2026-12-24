# Reviewing

Every pull request has one comment from the robot. Its first line says where things stand and whose turn it is.

| It says | You |
|---|---|
| ❌ things to fix | Nothing. The porter fixes them |
| ⏳ waiting for the `build` label | Read the changes. Nothing looks hostile? Add the label. GitHub builds the zip in about a minute, or longer if it compiles |
| ⏳ waiting for testing | Install the zip from the comment. When it's good on enough devices, add the `tested` label |
| ✅ ready to approve | Approve and merge. Players have it a few minutes later |

- **Comment and suggest as always.** Press the ± button on a line. You can also push a fix to the branch: it stays when the porter sends the next version.
- **The game's own files** and the recipe are in the porter's repo. The comment links to them, and to what changed since last time.
- **Before adding `build`,** read `build.sh` and the patches if there are any. They run on GitHub's computers with no access to anything of ours,
  but testers will install what they make.
- **`tested` means that exact zip.** If the script or the game changes, both labels come off by themselves. A new description or picture doesn't touch them.
- **Want the zip made again?** Take the `build` label off and put it back.
- **`listing only`** needs no zip and no testing: read it and merge.
- **An include** (`includes/`, like gmloader) is used by many ports, so a version that's in never changes. A newer one goes beside it, and ports move to it when they're tested.
- **New ports, new runtimes, new includes and a change of owner** need two of you.

## Merging

Merge one at a time or ten: each merge publishes what's ready. A port that was merged without a tested zip isn't lost. Players keep the version they had until
there is one.

## A legacy port needs a fix

A text, a picture or the script can be changed right here. Changing the game's files means somebody has to adopt it: `./port pull NAME` puts the whole port in their
ports repo, and they send it like any other.
