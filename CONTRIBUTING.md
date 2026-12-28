# Making and changing ports

**[The guide](https://kloptops.github.io/PortMaster-Core/guide.html) shows the whole way in pictures:** making a port, sending it, what happens then, and changing one that's there. You don't
need git for any of it.

| | |
|---|---|
| **Start a new port** | [Type its name](https://kloptops.github.io/PortMaster-Core/start.html) |
| **Work on a port that's there,** yours or somebody else's | [Find it](https://kloptops.github.io/PortMaster-Core/), press "Put it in my repo" |
| **Fix a text or a picture** | [Find it](https://kloptops.github.io/PortMaster-Core/), press "Fix a text or picture" |
| **Send a finished zip** | [Fill in the form](../../issues/new?template=send.yml) with its link |
| **See what's on the way** | [In the works](https://kloptops.github.io/PortMaster-Core/works.html) |

The rest of this page is reference: for when you need it.

## The texts

- **`desc` and `inst`** are what devices show: plain text. **`desc_md` and `inst_md`** are what the website shows, with **bold**, lists and links. Leave those out if
  they'd say the same.
- **`gameinfo.xml`** fills in the device's own menu. It needs one `<game>` for each script, with the script's exact name.
- **`availability`:** `full` everything is in the port, `demo` a demo is, `free` the player adds files that are free, `paid` files they bought.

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

**A runtime,** shared by several ports, is the same recipe in `runtimes/NAME/`, plus a `runtime.json`. [GemRB](https://github.com/kloptops/PortMaster-Ports/tree/main/runtimes/gemrb_0.9.6) is an example. Send it before the ports that need it.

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

**Really big files.** GitHub refuses files over 100 MB. `./port share` takes care of that: it splits them into parts (`data.pak.part.001`, `.002`...), and tells git to
leave the whole file alone with a `.gitignore`. Keep working on the whole file. The parts are joined again before the zip is made, so players never see them.

In the browser GitHub takes files up to 25 MB. [This page](https://kloptops.github.io/PortMaster-Core/split.html) splits bigger ones on your own computer, and then you upload the
parts. The robot tells you if one is missing, or left from an older version.

You can also attach a file to a release of your repo and list it in `build.toml`:

```toml
[files]
"mygame/data.pak" = { url = "https://github.com/you/your-ports/releases/download/data-1/data.pak", sha256 = "..." }
```

**What may be ported** hasn't changed: no paid game data, no leaked code, and a license for everything.
