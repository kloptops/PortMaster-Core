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


GAMEDIR="/$directory/ports/fallout1"
BINARY="fallout-ce.${DEVICE_ARCH}"

cd "$GAMEDIR"

> "$GAMEDIR/log.txt" && exec > >(tee "$GAMEDIR/log.txt") 2>&1

# Unpack the GOG installer on the first run
if [ -z "$(find . -maxdepth 1 -iname master.dat)" ] || [ -z "$(find . -maxdepth 1 -iname critter.dat)" ]; then
  if [ ! -f "$controlfolder/utils/patcher.txt" ]; then
    pm_message "This port requires the latest PortMaster to run, please go to https://portmaster.games/ for more info."
    sleep 5
    pm_finish
    exit 1
  fi

  export controlfolder DEVICE_ARCH ESUDO
  export PATCHER_FILE="$GAMEDIR/tools/patchscript"
  export PATCHER_GAME="Fallout"
  export PATCHER_TIME="1 to 5 minutes"
  $ESUDO chmod a+x "$PATCHER_FILE"
  source "$controlfolder/utils/patcher.txt"

  # Still no game: the patcher failed or had nothing to unpack
  if [ -z "$(find . -maxdepth 1 -iname master.dat)" ]; then
    pm_message "Fallout is not installed yet: copy the GOG installer to ports/fallout1 and start again (log: patchlog.txt)."
    sleep 5
    pm_finish
    exit 1
  fi
fi

# The game needs at least 640x480, so render that high (or wide) in the shape of the screen
WIDTH=$((480 * DISPLAY_WIDTH / DISPLAY_HEIGHT / 2 * 2))
HEIGHT=480
if [ $WIDTH -lt 640 ]; then
  WIDTH=640
  # Square and tall screens: keep the width and add height
  HEIGHT=$((640 * DISPLAY_HEIGHT / DISPLAY_WIDTH / 2 * 2))
fi
printf '[MAIN]\nSCR_WIDTH=%s\nSCR_HEIGHT=%s\nWINDOWED=0\n' $WIDTH $HEIGHT > f1_res.ini

# Larger text for small screens. Without the fonts folder, the game's own font is used.
DATA="$(find . -maxdepth 1 -type d -iname data | head -n 1)"
DATA="${DATA:-./data}"
mkdir -p "$DATA"
rm -f "$DATA/font6.aaf" "$DATA/font7.aaf"
# The game looks for fonts in its data folder
[ -d fonts ] && cp fonts/*.aaf "$DATA/"

# Pointer speed follows the screen; without sticks, the d-pad moves the pointer
sed -i -E "s/^(deadzone_scale|dpad_mouse_step) = .*/\1 = $((5 * WIDTH / 480))/" "$GAMEDIR/fallout1.ini"
# nosticks.ini goes on top of the normal controls
[ "$ANALOG_STICKS" = "0" ] && NOSTICKS="-c $GAMEDIR/nosticks.ini"

export SDL_GAMECONTROLLERCONFIG="$sdl_controllerconfig"

# On-screen keyboard: opens with any text field. The keys are the ones fallout1.ini gives the d-pad, X, Y and Start.
export OMNI_AUTO_OPEN=1 OMNI_POINTER=1 OMNI_MODE=instant OMNI_EVENT_MODE=key OMNI_LAYOUT=phone OMNI_HEIGHT=0.45
export OMNI_UP_KEY=s OMNI_DOWN_KEY=p OMNI_LEFT_KEY=b OMNI_RIGHT_KEY=n OMNI_CHARSET_KEY=i OMNI_SHIFT_KEY=c OMNI_DISMISS_KEY=Escape
export OMNI_PANEL_COLOR=3B3B2C OMNI_KEY_COLOR=0E170D OMNI_CLOSE_COLOR=0E170D OMNI_FOCUS_COLOR=35D41C OMNI_TEXT_COLOR=3CF01C OMNI_FOCUS_TEXT_COLOR=071206
# Raised keys in the game's style, with its own font
export OMNI_BEVEL=0.9 OMNI_WINDOW_ROUNDING=4 OMNI_KEY_ROUNDING=3 OMNI_OPACITY=1 OMNI_FONT="$GAMEDIR/keyboard.ttf" OMNI_FONT_SIZE=$((DISPLAY_HEIGHT / 22))

$ESUDO chmod a+x "$GAMEDIR/$BINARY"
# Process names are cut at 15 characters, so quitting needs the name without the architecture
$GPTOKEYB2 "fallout-ce" -c "$GAMEDIR/fallout1.ini" $NOSTICKS &
pm_platform_helper "$GAMEDIR/$BINARY"
LD_PRELOAD="$GAMEDIR/libs.${DEVICE_ARCH}/libomni_osk.so${LD_PRELOAD:+:$LD_PRELOAD}" "./$BINARY"

pm_finish
