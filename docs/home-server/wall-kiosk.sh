#!/bin/sh
# Wall dashboard kiosk on the Surface. Install as ~/dashboard/kiosk.sh, beside
# the page (live.html) and radar-base.jpg, and start it from Hyprland's Lua
# config so a reboot brings the wall back:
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
# TZ is set here as well as system-wide: the page's night mode reads the
# browser's clock, and the Surface once ran on UTC.
export TZ=America/Toronto
exec chromium --user-data-dir="$HOME/.config/dashboard-chromium" --ozone-platform=wayland \
  --kiosk --no-first-run --noerrdialogs --disable-session-crashed-bubble \
  --app=file://$HOME/dashboard/live.html
