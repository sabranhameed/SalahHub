#!/usr/bin/env python3
"""Salah Hub: adhan, reminders and Quran on your HomePod, run from a Mac mini.

Runs in the background (installed as a LaunchAgent by install.sh). Serves a
control page for your iPhone on http://<mac-name>.local:8787
"""

import copy
import datetime as dt
import hmac
import json
import logging
import logging.handlers
import os
import re
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)

import directory  # noqa: E402
import masjid_sync  # noqa: E402
import praytimes  # noqa: E402
import waker  # noqa: E402
from player import Player  # noqa: E402

CONFIG_PATH = os.path.join(BASE, "config.json")
STATE_PATH = os.path.join(BASE, "state.json")
DIRECTORY_CACHE = os.path.join(BASE, "masjid_directory.json")
LOG_DIR = os.path.join(BASE, "logs")
MEDIA_DIR = os.path.join(BASE, "media")
QURAN_DIR = os.path.join(MEDIA_DIR, "quran")
WEB_DIR = os.path.join(BASE, "web")
AUDIO_EXT = (".mp3", ".m4a", ".aac", ".wav", ".aif", ".aiff")
FIRE_WINDOW = 120  # seconds after an event during which it may still fire
NAMES = {"fajr": "Fajr", "sunrise": "Sunrise", "dhuhr": "Dhuhr", "asr": "Asr",
         "maghrib": "Maghrib", "isha": "Isha"}
DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]

DEFAULT_CONFIG = {
    # Where prayer times come from: "masjid" (a masjid's published times),
    # "city" (calculated for a place) or "timetable" (your own uploaded CSV).
    # Empty until you pick one on the iPhone page.
    "source": "",
    "masjid": {"name": "", "place": "", "url": ""},
    "location": {"name": "", "lat": None, "lng": None, "tz": ""},
    # Calculation settings. In "city" mode they give the times; in the other modes
    # they fill days the timetable doesn't cover, and auto_tune fits them to it.
    "method": "isna",
    "asr": "standard",
    "high_lat": "angle_based",
    "offsets": {"fajr": 0, "dhuhr": 0, "asr": 0, "maghrib": 0, "isha": 0},
    "auto_tune": True,
    "timetable_file": "timetable.csv",
    "wake": {"enabled": True, "lead_minutes": 3},
    "masjid_sync": {"enabled": True, "every_hours": 12},
    "speakers": [],
    "enabled": {"fajr": True, "dhuhr": True, "asr": True, "maghrib": True, "isha": True},
    "volumes": {"adhan": 55, "fajr": 35, "reminder": 30, "quran": 40},
    "reminder": {"enabled": True, "minutes": 10},
    "files": {"adhan": "media/adhan.mp3", "fajr": "media/adhan_fajr.mp3",
              "reminder": "media/chime.wav"},
    "quran_schedule": [
        {"name": "Surah Al-Kahf", "enabled": True, "days": ["fri"], "at": "09:00",
         "file": "media/quran/18-al-kahf.mp3"}
    ],
    "paused_until": "",
    "pin": "",
    "port": 8787,
}

log = logging.getLogger("salahhub")


def system_tz():
    """The Mac's own time zone name, e.g. America/Edmonton."""
    tz = os.environ.get("TZ", "")
    if "/" not in tz:
        tz = ""
        try:
            real = os.path.realpath("/etc/localtime")
            if "zoneinfo/" in real:
                tz = real.split("zoneinfo/", 1)[1]
        except OSError:
            pass
    try:
        praytimes.ZoneInfo(tz)
        return tz
    except Exception:
        return "UTC"


def _migrate(c):
    """Settings from earlier versions, which were set up for one masjid."""
    if isinstance(c.get("masjid"), str):
        url = (c.get("masjid_sync") or {}).get("url") or ""
        c["masjid"] = {"name": c["masjid"], "url": url,
                       "place": (c.get("location") or {}).get("name", "")}
        if url and not c.get("source"):
            c["source"] = "masjid"
    (c.get("masjid_sync") or {}).pop("url", None)
    return c


# --- config & state --------------------------------------------------------

def _merge(base, extra):
    out = copy.deepcopy(base)
    for k, v in (extra or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def _read_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _write_json(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    os.replace(tmp, path)


class Hub:
    def __init__(self):
        self.lock = threading.RLock()
        self.config = _merge(DEFAULT_CONFIG, _migrate(_read_json(CONFIG_PATH, {})))
        self.state = _read_json(STATE_PATH, {"track_ids": {}, "fired": {}})
        self.state.setdefault("track_ids", {})
        self.state.setdefault("fired", {})
        self.state.setdefault("sync", {})
        self.state.setdefault("wakes", [])
        self.state.setdefault("wake_status", {})
        self.state.setdefault("tuned", {})
        self.directory = directory.MasjidDirectory(DIRECTORY_CACHE)
        self.replan = threading.Event()
        self.resync = threading.Event()
        self.player = Player(self.state["track_ids"])
        self.last_event = None
        self._devices = []
        self._rebuild()

    def ready(self):
        loc = self.config["location"]
        return bool(self.config.get("source")) and loc.get("lat") is not None \
            and loc.get("lng") is not None

    def timetable_path(self):
        return os.path.join(BASE, self.config.get("timetable_file") or "timetable.csv")

    def _rebuild(self):
        c = self.config
        loc = c["location"]
        if not loc.get("tz"):
            loc["tz"] = system_tz()
        lat = loc["lat"] if loc.get("lat") is not None else 0.0
        lng = loc["lng"] if loc.get("lng") is not None else 0.0
        method = c["method"] if c["method"] in praytimes.METHODS else "isna"
        self.calc = praytimes.Calculator(lat, lng, loc["tz"], method, c["asr"], c["high_lat"])
        if c.get("source") in ("masjid", "timetable"):
            self.timetable = praytimes.load_timetable(self.timetable_path())
        else:
            self.timetable = {}
        self._events_cache = {}

    def save(self):
        with self.lock:
            _write_json(CONFIG_PATH, self.config)

    def save_state(self):
        with self.lock:
            _write_json(STATE_PATH, self.state)

    def now(self):
        return dt.datetime.now(self.calc.tz)

    # --- schedule ----------------------------------------------------------
    def times(self, day):
        return praytimes.times_for_date(self.calc, day, self.timetable,
                                        self.config["offsets"])

    def _resolve_at(self, day, at, times):
        at = (at or "").strip().lower()
        m = re.match(r"^(\d{1,2}):(\d{2})$", at)
        if m:
            return dt.datetime(day.year, day.month, day.day, int(m.group(1)),
                               int(m.group(2)), tzinfo=self.calc.tz)
        m = re.match(r"^(fajr|sunrise|dhuhr|asr|maghrib|isha)\s*([+-]\s*\d+)?$", at)
        if m:
            mins = int(m.group(2).replace(" ", "")) if m.group(2) else 0
            return times[m.group(1)] + dt.timedelta(minutes=mins)
        return None

    def events(self, day):
        with self.lock:
            if not self.ready():
                return []
            if day in self._events_cache:
                return self._events_cache[day]
            c = self.config
            times, _ = self.times(day)
            ev = []
            for p in praytimes.PRAYERS:
                if not c["enabled"].get(p, True):
                    continue
                is_fajr = p == "fajr"
                ev.append({"id": "adhan-" + p, "kind": "fajr" if is_fajr else "adhan",
                           "label": NAMES[p] + " adhan", "when": times[p]})
                if c["reminder"].get("enabled") and int(c["reminder"].get("minutes") or 0) > 0:
                    mins = int(c["reminder"]["minutes"])
                    ev.append({"id": "reminder-" + p, "kind": "reminder",
                               "label": "%s in %d min" % (NAMES[p], mins),
                               "when": times[p] - dt.timedelta(minutes=mins)})
            dayname = DAYS[day.weekday()]
            for i, q in enumerate(c.get("quran_schedule") or []):
                if not q.get("enabled", True):
                    continue
                days = [d.lower()[:3] for d in (q.get("days") or DAYS)]
                if dayname not in days:
                    continue
                when = self._resolve_at(day, q.get("at"), times)
                if when is None:
                    log.warning("Quran schedule %r has an unreadable time %r",
                                q.get("name"), q.get("at"))
                    continue
                ev.append({"id": "quran-%d" % i, "kind": "quran",
                           "label": q.get("name") or "Quran", "when": when,
                           "file": q.get("file"), "playlist": q.get("playlist")})
            ev.sort(key=lambda e: e["when"])
            if len(self._events_cache) > 6:
                self._events_cache.clear()
            self._events_cache[day] = ev
            return ev

    def is_paused(self, now):
        until = self.config.get("paused_until") or ""
        if not until:
            return False
        try:
            return now < dt.datetime.fromisoformat(until)
        except ValueError:
            return False

    # --- playback ----------------------------------------------------------
    def _path(self, rel):
        if not rel:
            return None
        p = rel if os.path.isabs(rel) else os.path.join(BASE, rel)
        return p if os.path.exists(p) else None

    def speakers(self):
        c = self.config
        sp = [x for x in (c.get("speakers") or []) if x]
        if not sp and c.get("speaker"):  # settings from the first version
            sp = [c["speaker"]]
        return sp

    def play(self, kind, file=None, playlist=None):
        c = self.config
        speaker = self.speakers()
        if kind == "stop":
            self.player.stop()
            return "stopped"
        if kind == "quran":
            vol = c["volumes"].get("quran", 40)
            if playlist:
                self.player.play_playlist(playlist, speaker, vol)
                return "playing playlist " + playlist
            path = self._path(file)
            if not path:
                raise FileNotFoundError("Quran file not found: %s" % file)
            self.player.play_file(path, speaker, vol)
            return "playing " + os.path.basename(path)
        files = c["files"]
        if kind == "fajr":
            path = self._path(files.get("fajr")) or self._path(files.get("adhan"))
            vol = c["volumes"].get("fajr", 35)
        elif kind == "adhan":
            path = self._path(files.get("adhan"))
            vol = c["volumes"].get("adhan", 55)
        elif kind == "reminder":
            path = self._path(files.get("reminder"))
            vol = c["volumes"].get("reminder", 30)
        else:
            raise ValueError("unknown kind %r" % kind)
        if not path:
            path = self._path(files.get("reminder"))
            log.warning("No %s audio file yet, playing the chime instead", kind)
        if not path:
            raise FileNotFoundError("No audio file for %s" % kind)
        self.player.play_file(path, speaker, vol)
        return "playing " + os.path.basename(path)

    def fire(self, event):
        try:
            msg = self.play(event["kind"], event.get("file"), event.get("playlist"))
            log.info("%s at %s: %s", event["label"], event["when"].strftime("%H:%M"), msg)
            self.last_event = {"label": event["label"], "at": self.now().isoformat(),
                               "ok": True, "message": msg}
            self.save_state()
        except Exception as e:  # keep the scheduler alive no matter what
            log.error("%s failed: %s", event["label"], e)
            self.last_event = {"label": event["label"], "at": self.now().isoformat(),
                               "ok": False, "message": str(e)}

    # --- scheduler loop ----------------------------------------------------
    def tick(self, now=None):
        now = now or self.now()
        fired = self.state["fired"]
        for day in (now.date() - dt.timedelta(days=1), now.date()):
            for ev in self.events(day):
                key = "%s|%s" % (day.isoformat(), ev["id"])
                delta = (now - ev["when"]).total_seconds()
                if 0 <= delta <= FIRE_WINDOW and key not in fired:
                    fired[key] = now.isoformat()
                    self.save_state()
                    if self.is_paused(now):
                        log.info("Paused, skipping %s", ev["label"])
                        continue
                    threading.Thread(target=self.fire, args=(ev,), daemon=True).start()
        # forget fired markers older than 3 days
        cutoff = (now.date() - dt.timedelta(days=3)).isoformat()
        for k in [k for k in fired if k.split("|")[0] < cutoff]:
            del fired[k]

    def run_scheduler(self):
        log.info("Scheduler started")
        while True:
            try:
                self.tick()
            except Exception:
                log.exception("Scheduler error")
            time.sleep(10)

    # --- masjid times download ---------------------------------------------
    def sync_masjid(self):
        url = (self.config.get("masjid") or {}).get("url") or ""
        if self.config.get("source") != "masjid" or not url:
            return {"ok": False, "message": "No masjid chosen"}
        try:
            found, changed, last = masjid_sync.sync(url, self.timetable_path())
            info = {"at": self.now().isoformat(), "ok": True, "days": found,
                    "changed": changed, "through": last,
                    "message": "Got %d days of masjid times (through %s)" % (found, last)}
            with self.lock:
                self._rebuild()
                self.tune()
            log.info(info["message"] + ", %d new or changed", changed)
            if changed:
                self.replan.set()
        except Exception as e:
            info = {"at": self.now().isoformat(), "ok": False, "message": str(e)}
            log.warning("Masjid times download failed: %s", e)
        with self.lock:
            prev = self.state.get("sync") or {}
            if not info["ok"] and prev.get("through"):
                info["through"] = prev["through"]
            self.state["sync"] = info
            self.save_state()
        return info

    def tune(self):
        """Fit the calculation settings to the masjid's published times, so days
        the masjid hasn't published yet are estimated as closely as possible."""
        c = self.config
        if not c.get("auto_tune") or c.get("source") not in ("masjid", "timetable"):
            return None
        today = self.now().date()
        days = [d for d in sorted(self.timetable) if (today - d).days <= 60]
        loc = c["location"]
        res = praytimes.autotune(loc["lat"], loc["lng"], loc["tz"], c["high_lat"],
                                 self.timetable, days)
        if not res:
            return None
        if res["error"] > 10:
            log.warning("Couldn't match the timetable with any calculation method "
                        "(off by about %.0f min); keeping current settings", res["error"])
            self.state["tuned"] = {}
            return None
        changed = (res["method"], res["asr"], res["offsets"]) != \
            (c["method"], c["asr"], c["offsets"])
        c["method"], c["asr"], c["offsets"] = res["method"], res["asr"], dict(res["offsets"])
        self.state["tuned"] = {"method": res["method"], "asr": res["asr"],
                               "error": res["error"], "days": len(days),
                               "at": self.now().isoformat()}
        if changed:
            log.info("Estimates tuned to the timetable: %s, %s Asr, offsets %s "
                     "(about %.1f min average difference)", res["method"], res["asr"],
                     res["offsets"], res["error"])
            self.save()
            self._rebuild()
        return res

    # --- setup ---------------------------------------------------------------
    def setup_masjid(self, url):
        url = (url or "").strip()
        if not re.match(r"^https://thepillarsapp\.com/mosques/[a-z]{2}/[a-z0-9/-]+/?$", url):
            raise ValueError("Pick a masjid from the search results")
        if not url.endswith("/"):
            url += "/"
        page = masjid_sync.fetch(url)
        info = directory.mosque_info(page) or {}
        rows = masjid_sync.parse(page)
        if not rows:
            raise ValueError("This masjid doesn't publish a timetable yet. "
                             "Choose another, or use your city instead.")
        if info.get("lat") is None:
            raise ValueError("This masjid's location isn't listed, so Salah Hub can't "
                             "estimate times for it. Use your city instead.")
        tz = ""
        try:
            tz = directory.timezone_for(info["lat"], info["lng"])
            praytimes.ZoneInfo(tz)
        except Exception as e:
            log.warning("Time zone lookup failed (%s); using this Mac's time zone", e)
            tz = system_tz()
        with self.lock:
            path = self.timetable_path()
            if os.path.exists(path):
                os.replace(path, path + ".previous")
            masjid_sync.merge_into(path, rows)
            c = self.config
            c["source"] = "masjid"
            c["masjid"] = {"name": info.get("name") or "Masjid",
                           "place": info.get("place") or "", "url": url}
            c["location"] = {"name": info.get("place") or "", "lat": info["lat"],
                             "lng": info["lng"], "tz": tz}
            c["offsets"] = {p: 0 for p in praytimes.PRAYERS}
            self.state["sync"] = {"at": self.now().isoformat(), "ok": True,
                                  "days": len(rows), "through": max(rows),
                                  "message": "Got %d days of masjid times" % len(rows)}
            self.state["tuned"] = {}
            self.save()
            self._rebuild()
            self.tune()
            self.save_state()
        log.info("Masjid set to %s (%s)", c["masjid"]["name"], url)
        self.replan.set()

    def setup_city(self, city):
        try:
            lat, lng = float(city["lat"]), float(city["lng"])
            tz = str(city.get("tz") or "")
            praytimes.ZoneInfo(tz)
        except Exception:
            raise ValueError("Pick a city from the search results")
        with self.lock:
            c = self.config
            c["source"] = "city"
            c["location"] = {"name": str(city.get("place") or city.get("name") or "")[:120],
                             "lat": lat, "lng": lng, "tz": tz}
            if city.get("method") in praytimes.METHODS:
                c["method"] = city["method"]
            if city.get("asr") in ("standard", "hanafi"):
                c["asr"] = city["asr"]
            c["offsets"] = {p: 0 for p in praytimes.PRAYERS}
            c["masjid"] = {"name": "", "place": "", "url": ""}
            self.state["tuned"] = {}
            self.save()
            self._rebuild()
            self.save_state()
        log.info("Location set to %s (%s)", c["location"]["name"], tz)
        self.replan.set()

    def setup_timetable(self, text, name=""):
        """Use your own timetable (CSV text). Needs a city chosen first."""
        loc = self.config["location"]
        if loc.get("lat") is None:
            raise ValueError("Choose your city first, then upload the timetable")
        if len(text or "") > 2000000:
            raise ValueError("That file is too large")
        tmp = self.timetable_path() + ".upload"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
        rows = praytimes.load_timetable(tmp)
        if not rows:
            os.remove(tmp)
            raise ValueError("No days found. The first row must be: "
                             "date,fajr,sunrise,dhuhr,asr,maghrib,isha")
        with self.lock:
            path = self.timetable_path()
            if os.path.exists(path):
                os.replace(path, path + ".previous")
            os.replace(tmp, path)
            c = self.config
            c["source"] = "timetable"
            c["masjid"] = {"name": str(name or "My timetable")[:80], "place": loc.get("name", ""),
                           "url": ""}
            c["offsets"] = {p: 0 for p in praytimes.PRAYERS}
            self.save()
            self._rebuild()
            self.tune()
            self.save_state()
        log.info("Own timetable loaded: %d days", len(rows))
        self.replan.set()
        return len(rows)

    # --- waking the Mac before prayers -------------------------------------
    def plan_wakes(self):
        cfg = self.config.get("wake") or {}
        now = self.now()
        if not waker.available():
            status = {"ok": False, "message": "Not available on this computer"}
        else:
            try:
                wanted = []
                if cfg.get("enabled"):
                    times = []
                    for i in range(3):
                        times += [e["when"] for e in self.events(now.date() + dt.timedelta(days=i))]
                    wanted = waker.plan(times, now, int(cfg.get("lead_minutes") or 3))
                with self.lock:
                    self.state["wakes"] = waker.sync(wanted, self.state.get("wakes") or [], now)
                nxt = self.state["wakes"][0] if self.state["wakes"] else ""
                status = {"ok": True, "count": len(self.state["wakes"]), "next": nxt,
                          "message": ("%d wakes scheduled" % len(self.state["wakes"]))
                          if cfg.get("enabled") else "Off"}
            except PermissionError as e:
                status = {"ok": False, "message": str(e)}
            except Exception as e:
                log.warning("Scheduling wakes failed: %s", e)
                status = {"ok": False, "message": str(e)}
        with self.lock:
            prev = dict(self.state.get("wake_status") or {})
            prev.pop("at", None)
            if status != prev and not status["ok"]:
                log.warning("Wake before prayers: %s", status["message"])
            status["at"] = now.isoformat()
            self.state["wake_status"] = status
            self.save_state()
        return status

    def run_waker(self):
        while True:
            try:
                self.plan_wakes()
            except Exception:
                log.exception("Wake planner error")
            self.replan.wait(1800)
            self.replan.clear()
            time.sleep(2)

    def run_sync(self):
        while True:
            cfg = self.config.get("masjid_sync") or {}
            wait = 3600
            if cfg.get("enabled") and self.config.get("source") == "masjid":
                info = self.sync_masjid()
                if info["ok"]:
                    wait = max(1, float(cfg.get("every_hours") or 12)) * 3600
            self.resync.wait(wait)
            self.resync.clear()

    # --- views -------------------------------------------------------------
    def next_event(self, now):
        for day in (now.date(), now.date() + dt.timedelta(days=1)):
            for ev in self.events(day):
                if ev["when"] > now:
                    return ev
        return None

    def devices(self, refresh=False):
        if refresh or not self._devices:
            try:
                self._devices = self.player.devices()
            except Exception as e:
                log.error("Could not list AirPlay speakers: %s", e)
        return self._devices

    def snapshot(self):
        now = self.now()
        today = now.date()
        c = self.config
        setup = {
            "ready": self.ready(),
            "source": c.get("source") or "",
            "masjid": c.get("masjid") or {},
            "location": c["location"],
            "method": c["method"], "asr": c["asr"],
            "method_label": praytimes.METHOD_LABELS.get(c["method"], c["method"]),
            "methods": praytimes.METHOD_LABELS,
            "auto_tune": bool(c.get("auto_tune")),
            "tuned": self.state.get("tuned") or {},
        }
        if not self.ready():
            return {"now": now.isoformat(), "setup": setup, "times": [],
                    "today_events": [], "next_prayer": None, "next_event": None,
                    "speakers": self.speakers(), "volumes": c["volumes"],
                    "reminder": c["reminder"], "offsets": c["offsets"],
                    "quran_schedule": c.get("quran_schedule") or [],
                    "paused": False, "paused_until": "", "sync": {},
                    "sync_enabled": bool((c.get("masjid_sync") or {}).get("enabled")),
                    "wake": {"enabled": bool((c.get("wake") or {}).get("enabled")),
                             "status": self.state.get("wake_status") or {}},
                    "files": {k: bool(self._path(v)) for k, v in c["files"].items()},
                    "dry_run": self.player.dry_run, "last_event": self.last_event,
                    "masjid": "", "location": "", "source": "", "timetable_days": 0,
                    "method": c["method"], "asr": c["asr"]}
        times, source = self.times(today)
        iqama = praytimes.iqama_for_date(today, self.timetable)
        nxt = self.next_event(now)
        prayer_next = None
        for day in (today, today + dt.timedelta(days=1)):
            t, _ = self.times(day)
            for p in praytimes.PRAYERS:
                if t[p] > now:
                    prayer_next = {"name": NAMES[p], "key": p, "at": t[p].isoformat()}
                    break
            if prayer_next:
                break
        files = {k: bool(self._path(v)) for k, v in c["files"].items()}
        return {
            "now": now.isoformat(),
            "setup": setup,
            "masjid": (c.get("masjid") or {}).get("name", ""),
            "location": c["location"]["name"],
            "source": source,
            "timetable_days": len(self.timetable),
            "method": c["method"], "asr": c["asr"],
            "times": [{"key": k, "name": NAMES[k], "at": v.isoformat(),
                       "iqama": iqama.get(k, ""),
                       "enabled": c["enabled"].get(k, True) if k != "sunrise" else None}
                      for k, v in times.items()],
            "sync": self.state.get("sync") or {},
            "wake": {"enabled": bool((c.get("wake") or {}).get("enabled")),
                     "status": self.state.get("wake_status") or {}},
            "sync_enabled": bool((c.get("masjid_sync") or {}).get("enabled")),
            "next_prayer": prayer_next,
            "next_event": ({"label": nxt["label"], "at": nxt["when"].isoformat()}
                           if nxt else None),
            "today_events": [{"label": e["label"], "at": e["when"].isoformat(),
                              "kind": e["kind"]} for e in self.events(today)],
            "speakers": self.speakers(),
            "volumes": c["volumes"],
            "reminder": c["reminder"],
            "offsets": c["offsets"],
            "quran_schedule": c.get("quran_schedule") or [],
            "paused": self.is_paused(now),
            "paused_until": c.get("paused_until") or "",
            "files": files,
            "dry_run": self.player.dry_run,
            "last_event": self.last_event,
        }

    def week(self):
        if not self.ready():
            return []
        today = self.now().date()
        out = []
        for i in range(7):
            d = today + dt.timedelta(days=i)
            t, src = self.times(d)
            out.append({"date": d.isoformat(), "source": src,
                        "times": {k: v.strftime("%H:%M") for k, v in t.items()}})
        return out

    def quran_files(self):
        if not os.path.isdir(QURAN_DIR):
            return []
        return sorted(f for f in os.listdir(QURAN_DIR)
                      if f.lower().endswith(AUDIO_EXT) and not f.startswith("."))

    def update(self, data):
        with self.lock:
            c = self.config
            for p, v in (data.get("enabled") or {}).items():
                if p in praytimes.PRAYERS:
                    c["enabled"][p] = bool(v)
            for k, v in (data.get("volumes") or {}).items():
                if k in c["volumes"]:
                    c["volumes"][k] = max(0, min(100, int(v)))
            for k, v in (data.get("offsets") or {}).items():
                if k in c["offsets"]:
                    c["offsets"][k] = max(-60, min(60, int(v)))
            if "reminder" in data:
                r = data["reminder"] or {}
                if "enabled" in r:
                    c["reminder"]["enabled"] = bool(r["enabled"])
                if "minutes" in r:
                    c["reminder"]["minutes"] = max(0, min(60, int(r["minutes"])))
            if "wake" in data and "enabled" in (data["wake"] or {}):
                c.setdefault("wake", {})["enabled"] = bool(data["wake"]["enabled"])
            if "masjid_sync" in data and "enabled" in (data["masjid_sync"] or {}):
                c.setdefault("masjid_sync", {})["enabled"] = bool(data["masjid_sync"]["enabled"])
            if "speakers" in data and isinstance(data["speakers"], list):
                c["speakers"] = [str(x)[:200] for x in data["speakers"] if x][:10]
                c.pop("speaker", None)
            if "quran_schedule" in data and isinstance(data["quran_schedule"], list):
                clean = []
                for q in data["quran_schedule"][:20]:
                    item = {"name": str(q.get("name") or "Quran")[:80],
                            "enabled": bool(q.get("enabled", True)),
                            "days": [d for d in (q.get("days") or []) if d in DAYS] or DAYS,
                            "at": str(q.get("at") or "")[:20]}
                    if q.get("playlist"):
                        item["playlist"] = str(q["playlist"])[:120]
                    elif q.get("file"):
                        name = os.path.basename(str(q["file"]))
                        item["file"] = "media/quran/" + name
                    clean.append(item)
                c["quran_schedule"] = clean
            if "pause_hours" in data:
                hrs = float(data["pause_hours"] or 0)
                c["paused_until"] = ((self.now() + dt.timedelta(hours=hrs)).isoformat()
                                     if hrs > 0 else "")
            if data.get("method") in praytimes.METHODS:
                c["method"] = data["method"]
            if data.get("asr") in ("standard", "hanafi"):
                c["asr"] = data["asr"]
            if data.get("high_lat") in ("angle_based", "one_seventh", "middle_of_night", "none"):
                c["high_lat"] = data["high_lat"]
            if "auto_tune" in data:
                c["auto_tune"] = bool(data["auto_tune"])
            self.save()
            self._rebuild()
        self.replan.set()


# --- web server ------------------------------------------------------------

HUB = None


class Handler(BaseHTTPRequestHandler):
    server_version = "SalahHub/1.0"

    def log_message(self, fmt, *args):
        pass

    def _send(self, code, body, ctype="application/json"):
        if not isinstance(body, (bytes, bytearray)):
            body = json.dumps(body, default=str).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _authed(self):
        pin = str(HUB.config.get("pin") or "")
        if not pin:
            return True
        given = self.headers.get("X-PIN", "")
        return hmac.compare_digest(given.encode(), pin.encode())

    def _json_body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n > 2500000:
            raise ValueError("body too large")
        raw = self.rfile.read(n) if n else b"{}"
        return json.loads(raw.decode("utf-8") or "{}")

    def do_GET(self):
        path = urlparse(self.path).path
        if path in ("/", "/index.html"):
            with open(os.path.join(WEB_DIR, "index.html"), "rb") as f:
                return self._send(200, f.read(), "text/html; charset=utf-8")
        if path == "/manifest.json":
            with open(os.path.join(WEB_DIR, "manifest.json"), "rb") as f:
                return self._send(200, f.read(), "application/manifest+json")
        if path == "/timetable.example.csv":
            with open(os.path.join(BASE, "timetable.example.csv"), "rb") as f:
                return self._send(200, f.read(), "text/csv; charset=utf-8")
        if path == "/icon.png":
            with open(os.path.join(WEB_DIR, "icon.png"), "rb") as f:
                return self._send(200, f.read(), "image/png")
        if not path.startswith("/api/"):
            return self._send(404, {"error": "not found"})
        if not self._authed():
            return self._send(401, {"error": "pin"})
        try:
            if path == "/api/state":
                return self._send(200, HUB.snapshot())
            if path == "/api/week":
                return self._send(200, HUB.week())
            if path == "/api/quran":
                return self._send(200, HUB.quran_files())
            if path in ("/api/search/masjid", "/api/search/city"):
                q = (parse_qs(urlparse(self.path).query).get("q") or [""])[0][:100]
                if len(q.strip()) < 2:
                    return self._send(200, [])
                if path.endswith("masjid"):
                    return self._send(200, HUB.directory.search(q))
                return self._send(200, directory.search_cities(q))
            if path == "/api/devices":
                return self._send(200, HUB.devices(refresh=True))
        except Exception as e:
            log.exception("GET %s failed", path)
            return self._send(500, {"error": str(e)})
        return self._send(404, {"error": "not found"})

    def do_POST(self):
        path = urlparse(self.path).path
        if not self._authed():
            return self._send(401, {"error": "pin"})
        try:
            data = self._json_body()
            if path == "/api/settings":
                HUB.update(data)
                return self._send(200, HUB.snapshot())
            if path == "/api/play":
                kind = data.get("kind")
                f = data.get("file")
                if kind == "quran" and f:
                    f = "media/quran/" + os.path.basename(f)
                msg = HUB.play(kind, f, data.get("playlist"))
                HUB.save_state()
                return self._send(200, {"ok": True, "message": msg})
            if path == "/api/stop":
                HUB.play("stop")
                return self._send(200, {"ok": True})
            if path == "/api/setup":
                src = data.get("source")
                if src == "masjid":
                    HUB.setup_masjid(data.get("url"))
                elif src == "city":
                    HUB.setup_city(data.get("city") or {})
                elif src == "timetable":
                    n = HUB.setup_timetable(data.get("csv") or "", data.get("name") or "")
                    log.info("Timetable upload: %d days", n)
                else:
                    raise ValueError("Unknown source")
                HUB.resync.set()
                return self._send(200, HUB.snapshot())
            if path == "/api/sync":
                info = HUB.sync_masjid()
                return self._send(200 if info["ok"] else 502, info if info["ok"]
                                  else {"error": info["message"]})
        except FileNotFoundError as e:
            return self._send(404, {"error": str(e)})
        except Exception as e:
            log.exception("POST %s failed", path)
            return self._send(400, {"error": str(e)})
        return self._send(404, {"error": "not found"})


def setup_logging():
    os.makedirs(LOG_DIR, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    fh = logging.handlers.RotatingFileHandler(os.path.join(LOG_DIR, "salahhub.log"),
                                              maxBytes=500000, backupCount=3)
    fh.setFormatter(fmt)
    sh = logging.StreamHandler()
    sh.setFormatter(fmt)
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(fh)
    root.addHandler(sh)


def main():
    global HUB
    setup_logging()
    os.makedirs(QURAN_DIR, exist_ok=True)
    HUB = Hub()
    if not os.path.exists(CONFIG_PATH):
        HUB.save()
    t, src = HUB.times(HUB.now().date())
    log.info("Today's times (%s): %s", src,
             ", ".join("%s %s" % (NAMES[k], v.strftime("%H:%M")) for k, v in t.items()))
    threading.Thread(target=HUB.run_scheduler, daemon=True).start()
    threading.Thread(target=HUB.run_sync, daemon=True).start()
    threading.Thread(target=HUB.run_waker, daemon=True).start()
    threading.Thread(target=HUB.devices, daemon=True).start()  # triggers macOS permission prompt early
    port = int(os.environ.get("SALAHHUB_PORT") or HUB.config.get("port") or 8787)
    server = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    log.info("Control page on port %d", port)
    server.serve_forever()


if __name__ == "__main__":
    main()
