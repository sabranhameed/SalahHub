#!/bin/bash
# Salah Hub installer for macOS (run on the Mac mini).
# Copies Salah Hub to ~/SalahHub and starts it in the background at every login.
set -euo pipefail

LABEL="local.salahhub"
SRC="$(cd "$(dirname "$0")" && pwd)"
DEST="$HOME/SalahHub"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"

say() { printf "\n\033[1;32m==>\033[0m %s\n" "$*"; }
fail() { printf "\n\033[1;31mError:\033[0m %s\n" "$*"; exit 1; }

[ "$(uname)" = "Darwin" ] || fail "This installer is for macOS."

# 1. Python 3 (comes with Apple's free Command Line Tools)
PY=""
for p in /opt/homebrew/bin/python3 /usr/local/bin/python3 /usr/bin/python3; do
  if [ -x "$p" ]; then
    if [ "$p" = "/usr/bin/python3" ] && ! xcode-select -p >/dev/null 2>&1; then
      continue
    fi
    if "$p" -c 'import sys, zoneinfo; assert sys.version_info >= (3, 9)' 2>/dev/null; then
      PY="$p"; break
    fi
  fi
done
if [ -z "$PY" ]; then
  say "Python 3 is needed. Opening Apple's Command Line Tools installer..."
  xcode-select --install 2>/dev/null || true
  fail "Finish the Command Line Tools install in the window that opened, then run ./install.sh again."
fi
say "Using $PY"

# 2. Copy files (keeps your settings, audio and timetable on reinstall)
mkdir -p "$DEST/logs" "$DEST/media/quran"
if [ "$SRC" != "$DEST" ]; then
  say "Copying Salah Hub to $DEST"
  rsync -a --exclude 'config.json' --exclude 'state.json' --exclude 'logs/' \
        --exclude 'media/' --exclude 'timetable.csv' "$SRC/" "$DEST/"
  rsync -a --ignore-existing "$SRC/media/" "$DEST/media/"
  if [ -f "$SRC/timetable.csv" ] && [ ! -f "$DEST/timetable.csv" ]; then
    cp "$SRC/timetable.csv" "$DEST/timetable.csv"
  fi
fi
chmod +x "$DEST/install.sh" "$DEST/uninstall.sh" 2>/dev/null || true

# 3. First-time settings with a random PIN for the iPhone page
if [ ! -f "$DEST/config.json" ]; then
  (cd "$DEST" && "$PY" - <<'EOF'
import json, secrets, salahhub
cfg = dict(salahhub.DEFAULT_CONFIG)
cfg["pin"] = "%04d" % secrets.randbelow(10000)
with open("config.json", "w") as f:
    json.dump(cfg, f, indent=2)
EOF
  )
fi
PIN="$(cd "$DEST" && "$PY" -c 'import json; print(json.load(open("config.json")).get("pin",""))')"
PORT="$(cd "$DEST" && "$PY" -c 'import json; print(json.load(open("config.json")).get("port",8787))')"

# 4. Wake before prayers: let this user run ONLY "pmset schedule wake/cancel wake"
#    as admin without a password, so Salah Hub can schedule wakes by itself.
SUDOERS=/etc/sudoers.d/salahhub
if sudo -n /usr/bin/pmset schedule cancel wake "01/01/30 00:00:00" SalahHub >/dev/null 2>&1 \
   || [ -f "$SUDOERS" ]; then
  say "Wake before prayers: already allowed"
else
  ANSWER=y
  if [ -t 0 ]; then
    printf "\nLet Salah Hub wake this Mac before prayers if it's asleep?\n"
    printf "macOS will ask for your Mac password once. [Y/n] "
    read -r ANSWER || true
  fi
  case "${ANSWER:-y}" in
    [Nn]*) say "Skipped wake before prayers (run ./install.sh again any time to turn it on)" ;;
    *)
      TMP="$(mktemp)"
      printf '%s ALL=(root) NOPASSWD: /usr/bin/pmset schedule wake *, /usr/bin/pmset schedule cancel wake *\n' \
        "$(id -un)" > "$TMP"
      if /usr/sbin/visudo -cf "$TMP" >/dev/null 2>&1 && \
         sudo /usr/bin/install -m 0440 -o root -g wheel "$TMP" "$SUDOERS"; then
        say "Wake before prayers: allowed"
      else
        say "Couldn't turn on wake before prayers (password not accepted?). Everything else still works."
      fi
      rm -f "$TMP"
      ;;
  esac
fi

# 5. Background service (LaunchAgent); caffeinate stops the Mac idling to sleep
say "Installing background service"
mkdir -p "$HOME/Library/LaunchAgents"
cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key>
  <array>
    <string>/usr/bin/caffeinate</string>
    <string>-i</string>
    <string>$PY</string>
    <string>$DEST/salahhub.py</string>
  </array>
  <key>WorkingDirectory</key><string>$DEST</string>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>15</integer>
  <key>StandardOutPath</key><string>$DEST/logs/service.log</string>
  <key>StandardErrorPath</key><string>$DEST/logs/service.log</string>
</dict>
</plist>
EOF
launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
sleep 1
launchctl bootstrap "gui/$(id -u)" "$PLIST"
launchctl enable "gui/$(id -u)/$LABEL" 2>/dev/null || true

HOST="$(scutil --get LocalHostName 2>/dev/null || hostname -s)"
sleep 3
if curl -s -o /dev/null "http://localhost:$PORT/"; then STATUS="running"; else STATUS="starting (check logs/service.log if the page doesn't open)"; fi

cat <<EOF

────────────────────────────────────────────
  Salah Hub is $STATUS

  On your iPhone (same Wi-Fi), open Safari:
     http://$HOST.local:$PORT
  PIN: $PIN

  Then tap Share → Add to Home Screen.
────────────────────────────────────────────

Then, on the iPhone page, choose your masjid or your city.

Next steps on this Mac mini:
  • If macOS asks to let "python3" or "caffeinate" control "Music", click OK.
    (Or allow it later in System Settings → Privacy & Security → Automation.)
  • If the firewall asks about incoming connections, click Allow.
  • Put your adhan audio in $DEST/media as adhan.mp3 (and adhan_fajr.mp3).
  • Put Quran recitations in $DEST/media/quran
  • Choose your HomePod on the iPhone page under "Speaker & volume".
EOF
open "http://localhost:$PORT" 2>/dev/null || true
