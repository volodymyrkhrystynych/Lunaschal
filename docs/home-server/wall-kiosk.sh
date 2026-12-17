#!/bin/sh
# Wall dashboard kiosk on the Surface. Install as ~/dashboard/kiosk.sh and start
# it from Hyprland's Lua config so a reboot brings the wall back:
#
#   hl.on("hyprland.start", function ()
#     hl.exec_cmd(os.getenv("HOME") .. "/dashboard/kiosk.sh")
#   end)
#
# To start it in a running session from SSH:
#   XDG_RUNTIME_DIR=/run/user/$(id -u) \
#   HYPRLAND_INSTANCE_SIGNATURE=$(ls /run/user/$(id -u)/hypr/) \
#   hyprctl dispatch "hl.dsp.exec_cmd(\"$HOME/dashboard/kiosk.sh\")"
#
# The live page is served by Luna at /wall and reads GET /api/wall with
# WALL_TOKEN, which must match the server's. Both come from
# ~/.config/lunaschal/wall.env (chmod 600):
#
#   WALL_URL=https://<server>:5000/wall
#   WALL_TOKEN=<the same value as WALL_TOKEN in that server's .env>
#
# The token goes in the URL fragment, which Chromium never sends to the server.
# Without that file the kiosk falls back to the static page beside this script.
#
# TZ is set here as well as system-wide: the page's night mode reads the
# browser's clock, and the Surface once ran on UTC.
export TZ=America/Toronto
CONF="$HOME/.config/lunaschal/wall.env"
if [ -r "$CONF" ]; then
  . "$CONF"
  PAGE="$WALL_URL#token=$WALL_TOKEN"
else
  PAGE="file://$HOME/dashboard/live.html"
fi
exec chromium --user-data-dir="$HOME/.config/dashboard-chromium" --ozone-platform=wayland \
  --kiosk --no-first-run --noerrdialogs --disable-session-crashed-bubble \
  --app="$PAGE"
