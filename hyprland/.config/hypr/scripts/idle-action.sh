#!/usr/bin/env bash
# Long-idle action for hypridle: on AC power only blank the screens so
# running programs keep going; on battery suspend to save power.
set -euo pipefail

if [[ "$(cat /sys/class/power_supply/AC/online)" == 1 ]]; then
    hyprctl dispatch 'hl.dsp.dpms({ action = "disable" })'
else
    systemctl suspend
fi
