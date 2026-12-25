# Your first port

You need a GitHub account and a port that runs on your device. You don't need to know git.

## 1. Get your own ports repo (once)

Open [PortMaster-Port](https://github.com/kloptops/PortMaster-Port) and press **Use this template**, then **Create a new repository**. Make it public.

One repo holds all your ports, however many you make. For real examples, look at [these ports](https://github.com/kloptops/PortMaster-Ports).

## 2. Put your port in it

Your port is one folder:

```
ports/
  mygame/
    My Game.sh           starts the game
    port.json            what PortMaster shows
    README.md            thanks, and the controls
    gameinfo.xml         the same for the device's own menu
    screenshot.jpg       640x480
    cover.jpg            640x480
    mygame/              the game itself, with its licenses in mygame/licenses/
```

**In the browser:** open your repo, press **Add file**, then **Upload files**, and drag the `ports` folder in. Press **Commit changes**.
(Files over 25 MB don't go this way: use the next one.)

**On your computer:** this makes those files for you and checks them.

```shell
./port new mygame "My Game"     # makes the folder, with everything to fill in
./port check                    # what's missing?
./port share                    # puts it on GitHub
```

It needs [git](https://git-scm.com) and [Python](https://python.org), and once, so GitHub knows you: install
[GitHub's own tool](https://cli.github.com) and run `gh auth login`. On Windows, type `python port` instead of `./port`.

## 3. Get the test zip

A few minutes later there's a zip on your repo's **Releases** page. It has its own link: post it on Discord and let people try it. Every change you
make gets a new zip with a new link, so everybody knows which one they tested.

No zip? Look at the **Actions** tab: a red cross says what to fix.

## 4. Send it

On the test zip's page, press **Send it to PortMaster**. Say what you tested it on and press **Create**.

That's all. A pull request appears by itself. One comment there always says what happens next, and for whom.

## The texts

- **`desc` and `inst`** are what devices show: plain text. **`desc_md` and `inst_md`** are what the website shows, with **bold**, lists and links. Leave those out if
  they'd say the same.
- **`gameinfo.xml`** fills in the device's own menu. It needs one `<game>` for each script, with the script's exact name.
- **`availability`:** `full` everything is in the port, `demo` a demo is, `free` the player adds files that are free, `paid` files they bought.

`./port check` tells you what's wrong, before anybody else sees it.

## If they ask for changes

Change it in your repo, wait for the new test zip, then write `/update` as a comment on the pull request.

If somebody from the crew fixed something themselves, that stays. To get it into your repo as well: `./port pull mygame`.

## A new version, later

The same: change it, test the new zip, send it.

## Working on a port that's there already

Yours, somebody else's or an old one: you get all of it, whoever made it.

- **In the browser:** find it in [the list of ports](https://kloptops.github.io/PortMaster-Core/) and press **Put it in my repo**. Or in your repo: **Actions**, **Get a port**,
  **Run workflow**, and type its name. A minute later it's in `ports/`.
- **On your computer:** `./port pull fallout2`, or `./port pull "Fallout 2"`.

Change it, test the new zip, send it. To change several files in the browser, press the `.` key in your repo: that opens an editor. The pull request says that the port comes from you now,
and the crew decides. Ask the person who made it first, if you can.

---

## More

**I have a finished zip and no repo.** Attach it to a release in any GitHub repo of yours, and send the link to that.

**I only want to fix a text or a picture.** Edit it right here on GitHub: open the file, press the pencil, then "Propose changes".

**Compiling it from source.** Put a recipe beside the port's folder and GitHub compiles it, for free, with nothing to install:

```toml
# ports/mygame/build.toml
glibc = "2.31"                      # 2.31 also runs on older firmware; leave it out for 2.35
packages = ["libfreetype-dev"]      # what it needs, by its Ubuntu name

[source.mygame]
git = "https://github.com/them/mygame.git"
rev = "04a6b5e7bf0dcaf6c3dc431f7a0bc3b5783c79cb"    # always a full commit, never "latest"
```

```bash
# ports/mygame/build.sh: runs once for each architecture in port.json
cmake -S "$SRC/mygame" -B "$BUILD/mygame"       # $SRC has the sources from build.toml
cmake --build "$BUILD/mygame"
$STRIP -o "$PORT/mygame.$ARCH" "$BUILD/mygame/mygame"    # what goes in $PORT ships
```

While it compiles there's no network: everything it needs is in `build.toml`. Some CMake projects download libraries by themselves: pin those as a `[source.NAME]`
too, and add `-DFETCHCONTENT_SOURCE_DIR_NAME="$SRC/name"`, like [Fallout 1](https://github.com/kloptops/PortMaster-Ports/tree/main/ports/fallout1). If the language's own tool has to download things that a lock file pins, say so:
`online = "cargo gets the crates in Cargo.lock"`.

**Go, Rust, Pascal, .NET, or anything that won't cross-compile:** add `native = true`. It's then compiled in a plain Debian 11 (`glibc = "2.31"`) or Ubuntu 22.04 on a real ARM
machine, so the commands from your own notes usually work as they are. `packages` are installed with apt. Newer compilers go in `[source.*]`, like Go's own tar.gz.

**It only compiles with Clang:** add `compiler = "clang"`. **It's only 32-bit:** put `"armhf"` in port.json's `arch`. `$CC`, CMake and the rest are set up for both.

Helpers in `build.sh`: `ship_libs PROGRAM` puts the libraries it needs, and firmware doesn't have, in the port's `libs.$ARCH/`. `try_it PROGRAM` runs something you just built.

Your own changes to the source go in `patches/mygame/*.patch`. PortMaster then compiles it too, so players don't have to trust anybody's binary.
See `ports/fallout2` for a real one.

**A GameMaker port, or anything else that needs gmloader.** Don't put a copy in your port. Say which version you want in `build.toml`, and its files are added when the
zip is made:

```toml
# ports/mygame/build.toml
include = ["gmloadernext-2026.06.26"]
```

A version never changes, so your port keeps the one you tested until you change that line. What there is: [includes/](includes).

**A runtime,** shared by several ports, is the same recipe in `runtimes/NAME/`, plus a `runtime.json`. See `runtimes/gemrb_0.9.5`. Send it before the ports that need it.

**A game that's in a repo already.** Don't copy it into yours. Say where it is, and it's fetched when the zip is made:

```toml
# ports/widelands/build.toml
[get.data]
git = "https://github.com/widelands/widelands.git"
rev = "1cbe8aa45b3b3e5626b36257944184aad6af5da5"    # v1.3.1, always a full commit
folder = "data"                                      # only this folder; leave it out for everything
to = "widelands/data.tar.gz"                         # .tar.gz and .zip pack it; anything else is a folder
```

**Git LFS doesn't work here.** It keeps only a note about the file in your repo. Use `[files]` instead, see "Really big files".

**Files in a zip.** That's fine, and quicker to install when there are thousands. Use an ordinary zip or tar.gz without a password: the bot lists the programs in it, and
reviewers will ask about one nobody can open.

**Really big files.** GitHub refuses files over 100 MB. Attach them to a release and list them in `build.toml`:

```toml
[files]
"mygame/data.pak" = { url = "https://github.com/you/your-ports/releases/download/data-1/data.pak", sha256 = "..." }
```

**What may be ported** hasn't changed: no paid game data, no leaked code, and a license for everything.
