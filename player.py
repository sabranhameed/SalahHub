"""Plays audio on a HomePod (or any AirPlay speaker) through the macOS Music app.

Uses osascript with arguments passed as argv (never pasted into the script),
so file names and speaker names can't break or inject AppleScript.
On machines without osascript (e.g. testing on Linux) it runs in dry-run mode.
"""

import logging
import os
import shutil
import subprocess
import threading

log = logging.getLogger("salahhub.player")

PLAY_FILE = r'''
on run argv
    set filePath to item 1 of argv
    set devName to item 2 of argv
    set vol to (item 3 of argv) as integer
    set knownId to item 4 of argv
    set warn to ""
    tell application "Music"
        set devs to {}
        repeat with n in (paragraphs of devName)
            set n to n as text
            if n is not "" then
                try
                    set end of devs to AirPlay device n
                on error
                    set warn to "speaker-not-found"
                end try
            end if
        end repeat
        if (count of devs) > 0 then
            set current AirPlay devices to devs
            repeat with d in devs
                try
                    set sound volume of d to vol
                end try
            end repeat
        end if
        set sound volume to vol
        if not (exists user playlist "Salah Hub") then
            make new user playlist with properties {name:"Salah Hub"}
        end if
        set pl to user playlist "Salah Hub"
        set t to missing value
        if knownId is not "" then
            try
                set t to (first track of pl whose persistent ID is knownId)
            end try
        end if
        if t is missing value then
            set t to add (POSIX file filePath) to pl
        end if
        play t with once
        return (persistent ID of t) & "|" & warn
    end tell
end run
'''

PLAY_PLAYLIST = r'''
on run argv
    set plName to item 1 of argv
    set devName to item 2 of argv
    set vol to (item 3 of argv) as integer
    tell application "Music"
        set devs to {}
        repeat with n in (paragraphs of devName)
            set n to n as text
            if n is not "" then
                try
                    set end of devs to AirPlay device n
                end try
            end if
        end repeat
        if (count of devs) > 0 then
            set current AirPlay devices to devs
            repeat with d in devs
                try
                    set sound volume of d to vol
                end try
            end repeat
        end if
        set sound volume to vol
        play playlist plName
    end tell
    return "ok"
end run
'''

STOP = 'tell application "Music" to stop'

LIST_DEVICES = r'''
tell application "Music"
    set AppleScript's text item delimiters to linefeed
    set n to (name of every AirPlay device) as text
    set AppleScript's text item delimiters to ""
    return n
end tell
'''


class Player:
    def __init__(self, cache):
        """cache: dict persisted by the caller, maps file key -> Music track id."""
        self.cache = cache
        self.lock = threading.Lock()
        self.dry_run = shutil.which("osascript") is None
        if self.dry_run:
            log.warning("osascript not found: running in dry-run mode (no audio)")

    def _run(self, script, *args, timeout=60):
        if self.dry_run:
            log.info("[dry-run] osascript %s", " | ".join(str(a) for a in args))
            return "dry-run|"
        res = subprocess.run(["osascript", "-e", script] + [str(a) for a in args],
                             capture_output=True, text=True, timeout=timeout)
        if res.returncode != 0:
            raise RuntimeError(res.stderr.strip() or "osascript failed")
        return res.stdout.strip()

    @staticmethod
    def _names(speakers):
        if isinstance(speakers, str):
            speakers = [speakers]
        return "\n".join(x for x in (speakers or []) if x)

    def play_file(self, path, speakers, volume):
        path = os.path.abspath(path)
        st = os.stat(path)
        key = "%s|%d|%d" % (path, int(st.st_mtime), st.st_size)
        with self.lock:
            out = self._run(PLAY_FILE, path, self._names(speakers), int(volume),
                            self.cache.get(key, ""))
            pid, _, warn = out.partition("|")
            if pid and pid != "dry-run":
                self.cache[key] = pid
            if warn:
                log.warning("A speaker in %r wasn't found in Music's AirPlay list; "
                            "played on the others (or the current output)", speakers)
            return warn

    def play_playlist(self, name, speakers, volume):
        with self.lock:
            return self._run(PLAY_PLAYLIST, name, self._names(speakers), int(volume))

    def stop(self):
        with self.lock:
            return self._run(STOP)

    def devices(self):
        if self.dry_run:
            return ["Living Room (demo)", "Bedroom (demo)"]
        out = self._run(LIST_DEVICES, timeout=30)
        return [d for d in out.splitlines() if d.strip()]
