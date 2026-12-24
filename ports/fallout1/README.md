## Notes

Thanks to [Alex Batalov](https://github.com/alexbatalov) and the contributors of [Fallout Community Edition](https://github.com/alexbatalov/fallout1-ce), and
[BinaryCounter](https://github.com/binarycounter/OmniOSK) for the on-screen keyboard, and
[zakirullin](https://github.com/zakirullin) for the idea of larger fonts for handhelds, and
[Vitális Sándor](https://github.com/Sasabmeg/fallout-classic-dialog-font) for the Fallout Classic Dialog font.

Buy Fallout on GOG, download the offline installer for Windows (setup_fallout_...exe) and copy it to `ports/fallout1`. It's unpacked on the first start. Or copy `master.dat`, `critter.dat` and `data` there from an installed game.

Saves are in `ports/fallout1/data/savegame`. Saves and files from older versions of this port keep working.

Conversations, messages and floating text use a larger version of the game's font. For the original size, or to play in a
language that isn't Western European, delete `ports/fallout1/fonts`.

## Controls

| Button | Action |
|--|--|
| Left stick | Pointer (d-pad on devices without sticks) |
| Right stick | Scroll the map |
| A / B | Left click / right click (change the pointer) |
| X / Y | Inventory / character |
| D-pad up / down | Skilldex / Pip-Boy |
| D-pad left / right | Other hand / the weapon's next mode |
| L1 / L2 | Start combat / end turn |
| R1 / R2 | Slow pointer / end combat |
| Start | Menu, cancel |
| Select + A / B | Enter / 0 |
| Select + X / Y | Quick save / quick load |
| Select + L1 / R1 | Save / load |
| Select + L2 / R2 | Center on the player / automap |
| Select + d-pad | Replies 1 to 4 |
| Select + Start | Quit |

The keyboard opens by itself when there's something to type: D-pad or pointer to choose, A to type, B to delete,
Y for shift (twice to lock it), X for symbols, Start to cancel.

## Compile

PortMaster builds this from source. `build.toml` says which sources, `build.sh` how, and `patches/` has our changes.
