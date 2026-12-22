"""Wakes the Mac before prayer times using macOS's built-in `pmset schedule`.

Scheduling a wake needs admin rights. install.sh adds a sudoers rule that lets
this user run only these two commands without a password:
    /usr/bin/pmset schedule wake "<date>" SalahHub
    /usr/bin/pmset schedule cancel wake "<date>" SalahHub
"""

import datetime as dt
import logging
import os
import subprocess

log = logging.getLogger("salahhub.waker")
PMSET = "/usr/bin/pmset"
OWNER = "SalahHub"
FMT = "%m/%d/%y %H:%M:%S"  # pmset's date format, in the Mac's local time


def available():
    return os.path.exists(PMSET)


def _run(args):
    res = subprocess.run(["/usr/bin/sudo", "-n", PMSET] + args,
                         capture_output=True, text=True, timeout=20)
    if res.returncode != 0:
        msg = (res.stderr or res.stdout).strip()
        if "password" in msg.lower() or "sudo" in msg.lower():
            raise PermissionError("Not allowed to schedule wakes yet. Run install.sh "
                                  "again and allow 'wake before prayers'.")
        raise RuntimeError(msg or "pmset failed")


def stamp(when):
    """Datetime -> pmset date string in the Mac's own local time."""
    return when.astimezone().strftime(FMT)


def schedule(when):
    _run(["schedule", "wake", stamp(when), OWNER])


def cancel(stamp_text):
    _run(["schedule", "cancel", "wake", stamp_text, OWNER])


def plan(event_times, now, lead_minutes=3, horizon_hours=36, merge_minutes=20):
    """Wake times wanted: lead_minutes before each event within the horizon.

    Events closer together than merge_minutes share one wake (the Mac stays
    awake after waking, so later events in the group are covered).
    """
    wanted = []
    end = now + dt.timedelta(hours=horizon_hours)
    for t in sorted(event_times):
        w = (t - dt.timedelta(minutes=lead_minutes)).replace(second=0, microsecond=0)
        if w <= now + dt.timedelta(minutes=1) or t > end:
            continue
        if wanted and (w - wanted[-1]) < dt.timedelta(minutes=merge_minutes):
            continue
        wanted.append(w)
    return wanted


def sync(wanted, already, now):
    """Bring the Mac's schedule in line with `wanted`.

    already: list of pmset date strings this app scheduled before.
    Returns the new list of scheduled strings. Raises PermissionError if the
    sudoers rule is missing.
    """
    want = {stamp(w): w for w in wanted}
    keep = []
    for s in already:
        try:
            when = dt.datetime.strptime(s, FMT).astimezone()
        except ValueError:
            continue
        if when <= now:
            continue  # already passed; macOS drops it itself
        if s in want:
            keep.append(s)
        else:
            try:
                cancel(s)
            except RuntimeError as e:
                log.info("Could not cancel old wake %s: %s", s, e)
    for s, w in sorted(want.items(), key=lambda kv: kv[1]):
        if s not in keep:
            schedule(w)
            keep.append(s)
    return sorted(keep, key=lambda s: dt.datetime.strptime(s, FMT))
