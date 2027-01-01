#!/bin/bash

XDG_DATA_HOME=${XDG_DATA_HOME:-$HOME/.local/share}

if [ -d "/opt/system/Tools/PortMaster/" ]; then
  controlfolder="/opt/system/Tools/PortMaster"
elif [ -d "/opt/tools/PortMaster/" ]; then
  controlfolder="/opt/tools/PortMaster"
elif [ -d "$XDG_DATA_HOME/PortMaster/" ]; then
  controlfolder="$XDG_DATA_HOME/PortMaster"
else
  controlfolder="/roms/ports/PortMaster"
fi

source $controlfolder/control.txt
[ -f "${controlfolder}/mod_${CFW_NAME}.txt" ] && source "${controlfolder}/mod_${CFW_NAME}.txt"
get_controls

GAMEDIR="/$directory/ports/baldursgate"
CONFDIR="$GAMEDIR/conf"
DATADIR="$GAMEDIR/gamedata"

# conf: settings and saves; gamedata: the game
mkdir -p "$CONFDIR/cache" "$DATADIR"
cd "$GAMEDIR"

> "$GAMEDIR/log.txt" && exec > >(tee "$GAMEDIR/log.txt") 2>&1

# Unpack the GOG installer on the first run
if [ -z "$(find "$DATADIR" -maxdepth 1 -iname chitin.key)" ]; then
  if [ ! -f "$controlfolder/utils/patcher.txt" ]; then
    pm_message "This port requires the latest PortMaster to run, please go to https://portmaster.games/ for more info."
    sleep 5
    pm_finish
    exit 1
  fi

  export controlfolder DEVICE_ARCH ESUDO
  export PATCHER_FILE="$GAMEDIR/tools/patchscript"
  export PATCHER_GAME="Baldur's Gate"
  export PATCHER_TIME="5 to 15 minutes"
  $ESUDO chmod a+x "$PATCHER_FILE"
  source "$controlfolder/utils/patcher.txt"

  # Still no game: the patcher failed or had nothing to unpack
  if [ -z "$(find "$DATADIR" -maxdepth 1 -iname chitin.key)" ]; then
    pm_message "Baldur's Gate is not installed yet: copy the GOG installer to ports/baldursgate/gamedata and start again (log: patchlog.txt)."
    sleep 5
    pm_finish
    exit 1
  fi
fi

# Mount the GemRB runtime
runtime="gemrb_0.9.5"
gemrb_dir="$HOME/gemrb"
if [ ! -f "$controlfolder/libs/${runtime}.squashfs" ]; then
  if [ ! -f "$controlfolder/harbourmaster" ]; then
    pm_message "This port requires the latest PortMaster to run, please go to https://portmaster.games/ for more info."
    sleep 5
    pm_finish
    exit 1
  fi
  $ESUDO $controlfolder/harbourmaster --quiet --no-check runtime_check "${runtime}.squashfs"
fi
$ESUDO mkdir -p "$gemrb_dir"
$ESUDO umount "$gemrb_dir" 2>/dev/null || true
$ESUDO mount "$controlfolder/libs/${runtime}.squashfs" "$gemrb_dir"

# The interface needs at least 640x480, so render that high (or wide) in the shape of the screen
WIDTH=$((480 * DISPLAY_WIDTH / DISPLAY_HEIGHT / 2 * 2))
HEIGHT=480
if [ $WIDTH -lt 640 ]; then
  WIDTH=640
  # Square and tall screens: keep the width and add height
  HEIGHT=$((640 * DISPLAY_HEIGHT / DISPLAY_WIDTH / 2 * 2))
fi

# GemRB reads its paths and screen size from this file
sed -e "s|@GAMEDATA@|$DATADIR|" -e "s|@CONFIG@|$CONFDIR|" -e "s|@GEMRB@|$gemrb_dir|" \
  -e "s|@WIDTH@|$WIDTH|" -e "s|@HEIGHT@|$HEIGHT|" "$GAMEDIR/GemRB.cfg.in" > "$CONFDIR/GemRB.cfg"

# Pointer speed follows the screen; without sticks, the d-pad moves the pointer
sed -i -E "s/^(deadzone_scale|dpad_mouse_step) = .*/\1 = $((5 * DISPLAY_WIDTH / 480))/" "$GAMEDIR/baldursgate.ini"
# nosticks.ini goes on top of the normal controls
[ "$ANALOG_STICKS" = "0" ] && NOSTICKS="-c $GAMEDIR/nosticks.ini"

export SDL_GAMECONTROLLERCONFIG="$sdl_controllerconfig"
export LD_LIBRARY_PATH="$gemrb_dir/libs:$LD_LIBRARY_PATH"
export PYTHONHOME="$gemrb_dir/python"

# On-screen keyboard: opens with any text field. The keys are the ones baldursgate.ini gives the d-pad, X and Y.
export OMNI_AUTO_OPEN=1 OMNI_POINTER=1 OMNI_MODE=instant OMNI_HEIGHT=0.45 OMNI_LAYOUT=phone
export OMNI_UP_KEY=m OMNI_DOWN_KEY=j OMNI_LEFT_KEY=w OMNI_RIGHT_KEY=p OMNI_CHARSET_KEY=i OMNI_SHIFT_KEY=r
export OMNI_PANEL_COLOR=27302C OMNI_KEY_COLOR=3C4843 OMNI_CLOSE_COLOR=3C4843 OMNI_FOCUS_COLOR=8C6426 OMNI_TEXT_COLOR=D9C48C OMNI_FOCUS_TEXT_COLOR=FFF3CF
# Raised keys in the game's style, with its own font
export OMNI_BEVEL=0.9 OMNI_WINDOW_ROUNDING=5 OMNI_KEY_ROUNDING=3 OMNI_OPACITY=1 OMNI_FONT="$GAMEDIR/keyboard.ttf" OMNI_FONT_SIZE=$((DISPLAY_HEIGHT / 22))

$GPTOKEYB2 "gemrb" -c "$GAMEDIR/baldursgate.ini" $NOSTICKS &
pm_platform_helper "$gemrb_dir/gemrb"
LD_PRELOAD="$gemrb_dir/libs/libomni_osk.so${LD_PRELOAD:+:$LD_PRELOAD}" "$gemrb_dir/gemrb" -c "$CONFDIR/GemRB.cfg"

if [[ "$PM_CAN_MOUNT" != "N" ]]; then
  $ESUDO umount "$gemrb_dir"
fi
pm_finish
