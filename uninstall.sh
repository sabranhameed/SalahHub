#!/bin/bash
# Stops Salah Hub, removes its background service, cancels the wakes it
# scheduled and removes its wake permission. Your ~/SalahHub folder
# (settings, audio, timetable) is left in place.
LABEL="local.salahhub"
launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
rm -f "$HOME/Library/LaunchAgents/$LABEL.plist"

STATE="$HOME/SalahHub/state.json"
if [ -f "$STATE" ]; then
  python3 -c 'import json,sys; [print(w) for w in json.load(open(sys.argv[1])).get("wakes", [])]' "$STATE" 2>/dev/null |
  while IFS= read -r w; do
    sudo -n /usr/bin/pmset schedule cancel wake "$w" SalahHub >/dev/null 2>&1 || true
  done
fi
if [ -f /etc/sudoers.d/salahhub ]; then
  echo "Removing Salah Hub's wake permission (macOS may ask for your password)..."
  sudo rm -f /etc/sudoers.d/salahhub
fi
echo "Salah Hub stopped and removed from startup. Your ~/SalahHub folder was kept."
