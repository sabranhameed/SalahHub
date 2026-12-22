"""Offline prayer time calculation for Salah Hub.

Standard astronomical method (sun declination + equation of time), with
fixed-angle methods (ISNA, MWL, etc.), Standard or Hanafi Asr, and
high-latitude adjustments for northern cities.

A masjid timetable (timetable.csv) can override the calculated times;
see load_timetable() and times_for_date().
"""

import csv
import datetime as dt
import math
import os

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover
    ZoneInfo = None

PRAYERS = ["fajr", "dhuhr", "asr", "maghrib", "isha"]

METHODS = {
    # name: (fajr angle, isha angle or None, isha minutes after maghrib or None,
    #        fajr minutes before sunrise or None)
    "isna": (15.0, 15.0, None, None),
    "mwl": (18.0, 17.0, None, None),
    "egypt": (19.5, 17.5, None, None),
    "karachi": (18.0, 18.0, None, None),
    "makkah": (18.5, None, 90, None),
    "fcna13": (13.0, 13.0, None, None),
    "dubai": (18.2, 18.2, None, None),
    "kuwait": (18.0, 17.5, None, None),
    "qatar": (18.0, None, 90, None),
    "singapore": (20.0, 18.0, None, None),
    "turkey": (18.0, 17.0, None, None),
    "france": (12.0, 12.0, None, None),
    "russia": (16.0, 15.0, None, None),
    # Fajr 90 min before sunrise, Isha 90 min after Maghrib (a timetable style
    # some masjids use in winter).
    "fixed90": (15.0, None, 90, 90),
}


def _sin(d):
    return math.sin(math.radians(d))


def _cos(d):
    return math.cos(math.radians(d))


def _tan(d):
    return math.tan(math.radians(d))


def _asin(x):
    return math.degrees(math.asin(x))


def _acos(x):
    return math.degrees(math.acos(x))


def _atan2(y, x):
    return math.degrees(math.atan2(y, x))


def _acot(x):
    return math.degrees(math.atan(1.0 / x))


def _fix(a, b):
    a = a - b * math.floor(a / b)
    return a + b if a < 0 else a


def _julian(year, month, day):
    if month <= 2:
        year -= 1
        month += 12
    a = math.floor(year / 100)
    b = 2 - a + math.floor(a / 4)
    return (math.floor(365.25 * (year + 4716)) + math.floor(30.6001 * (month + 1))
            + day + b - 1524.5)


def _sun_position(jd):
    d = jd - 2451545.0
    g = _fix(357.529 + 0.98560028 * d, 360)
    q = _fix(280.459 + 0.98564736 * d, 360)
    l = _fix(q + 1.915 * _sin(g) + 0.020 * _sin(2 * g), 360)
    e = 23.439 - 0.00000036 * d
    ra = _fix(_atan2(_cos(e) * _sin(l), _cos(l)) / 15.0, 24)
    decl = _asin(_sin(e) * _sin(l))
    eqt = q / 15.0 - ra
    return decl, eqt


class Calculator:
    def __init__(self, lat, lng, tz_name, method="isna", asr="standard",
                 high_lat="angle_based", elevation=0.0):
        self.lat = float(lat)
        self.lng = float(lng)
        self.tz_name = tz_name
        self.tz = ZoneInfo(tz_name) if ZoneInfo else None
        if method not in METHODS:
            raise ValueError("Unknown method %r" % method)
        self.method = method
        self.asr_factor = 2 if asr == "hanafi" else 1
        self.high_lat = high_lat
        self.elevation = float(elevation or 0)

    # --- core astronomy (times in hours, computed on self._jd) ---
    def _mid_day(self, t):
        _, eqt = _sun_position(self._jd + t)
        return _fix(12 - eqt, 24)

    def _sun_angle_time(self, angle, t, ccw=False):
        decl, _ = _sun_position(self._jd + t)
        noon = self._mid_day(t)
        x = (-_sin(angle) - _sin(decl) * _sin(self.lat)) / (_cos(decl) * _cos(self.lat))
        if x < -1 or x > 1:
            return float("nan")
        h = _acos(x) / 15.0
        return noon - h if ccw else noon + h

    def _asr_time(self, t):
        decl, _ = _sun_position(self._jd + t)
        angle = -_acot(self.asr_factor + _tan(abs(self.lat - decl)))
        return self._sun_angle_time(angle, t)

    def _raw_times(self, d):
        self._jd = _julian(d.year, d.month, d.day) - self.lng / (15.0 * 24.0)
        fajr_angle, isha_angle, isha_min, fajr_min = METHODS[self.method]
        rise_angle = 0.833 + 0.0347 * math.sqrt(self.elevation)
        times = {"fajr": 5, "sunrise": 6, "dhuhr": 12, "asr": 13,
                 "sunset": 18, "isha": 18}
        for _ in range(2):  # iterate for precision
            p = {k: v / 24.0 for k, v in times.items()}
            times = {
                "fajr": self._sun_angle_time(fajr_angle, p["fajr"], ccw=True),
                "sunrise": self._sun_angle_time(rise_angle, p["sunrise"], ccw=True),
                "dhuhr": self._mid_day(p["dhuhr"]),
                "asr": self._asr_time(p["asr"]),
                "sunset": self._sun_angle_time(rise_angle, p["sunset"]),
                "isha": (self._sun_angle_time(isha_angle, p["isha"])
                         if isha_angle is not None else float("nan")),
            }
        times["maghrib"] = times["sunset"]
        if isha_min is not None:
            times["isha"] = times["maghrib"] + isha_min / 60.0
        if fajr_min is not None:
            times["fajr"] = times["sunrise"] - fajr_min / 60.0
        return times

    def _tz_hours(self, d):
        if self.tz is None:
            return -7.0
        noon = dt.datetime(d.year, d.month, d.day, 12, tzinfo=self.tz)
        return noon.utcoffset().total_seconds() / 3600.0

    def _adjust_high_lat(self, t):
        if self.high_lat == "none":
            return t
        night = _fix(t["sunrise"] - t["sunset"], 24)
        fajr_angle, isha_angle, _, fajr_min = METHODS[self.method]
        if self.high_lat == "one_seventh":
            fp = ip = 1.0 / 7.0
        elif self.high_lat == "middle_of_night":
            fp = ip = 0.5
        else:  # angle_based
            fp = fajr_angle / 60.0
            ip = (isha_angle or 18.0) / 60.0
        fajr_limit = t["sunrise"] - fp * night
        if fajr_min is None and (math.isnan(t["fajr"]) or _fix(t["sunrise"] - t["fajr"], 24) > fp * night):
            t["fajr"] = fajr_limit
        if isha_angle is not None:
            isha_limit = t["sunset"] + ip * night
            if math.isnan(t["isha"]) or _fix(t["isha"] - t["sunset"], 24) > ip * night:
                t["isha"] = isha_limit
        return t

    def times(self, d):
        """Return {name: datetime} for date d (sunrise included, local tz)."""
        raw = self._raw_times(d)
        shift = self._tz_hours(d) - self.lng / 15.0
        t = {k: v + shift for k, v in raw.items()}
        t = self._adjust_high_lat(t)
        out = {}
        base = dt.datetime(d.year, d.month, d.day, tzinfo=self.tz)
        for name in ["fajr", "sunrise", "dhuhr", "asr", "maghrib", "isha"]:
            hours = t[name]
            minutes = int(math.floor(hours * 60 + 0.5))
            out[name] = base + dt.timedelta(minutes=minutes)
        return out


METHOD_LABELS = {
    "isna": "ISNA (North America)",
    "mwl": "Muslim World League",
    "egypt": "Egyptian General Authority",
    "karachi": "University of Islamic Sciences, Karachi",
    "makkah": "Umm al-Qura, Makkah",
    "dubai": "Dubai",
    "kuwait": "Kuwait",
    "qatar": "Qatar",
    "singapore": "Singapore / Malaysia / Indonesia",
    "turkey": "Turkey (Diyanet)",
    "france": "France (UOIF, 12\u00b0)",
    "russia": "Russia",
    "fcna13": "13\u00b0 Fajr and Isha",
    "fixed90": "Fajr and Isha 90 min from sunrise/sunset",
}


def autotune(lat, lng, tz_name, high_lat, timetable, days, min_days=5):
    """Find the method, Asr and per-prayer offsets that best reproduce a masjid's
    published times. Returns dict(method, asr, offsets, error) or None.

    error is the average minutes off per prayer after offsets are applied.
    """
    days = [d for d in days if d in timetable]
    if len(days) < min_days:
        return None
    best = None
    for method in METHODS:
        for asr in ("standard", "hanafi"):
            calc = Calculator(lat, lng, tz_name, method, asr, high_lat)
            diffs = {p: [] for p in PRAYERS}
            for d in days:
                row = timetable[d]
                t = calc.times(d)
                for p in PRAYERS:
                    if row.get(p):
                        try:
                            pub = _parse_hhmm(d, row[p], calc.tz)
                        except (ValueError, IndexError):
                            continue
                        diffs[p].append((pub - t[p]).total_seconds() / 60.0)
            offsets, err, n = {}, 0.0, 0
            for p, vals in diffs.items():
                if not vals:
                    offsets[p] = 0
                    continue
                vals.sort()
                med = vals[len(vals) // 2]
                off = int(round(max(-30, min(30, med))))
                offsets[p] = off
                err += sum(abs(v - off) for v in vals)
                n += len(vals)
            if not n:
                continue
            score = err / n
            if best is None or score < best["error"] - 1e-9:
                best = {"method": method, "asr": asr, "offsets": offsets,
                        "error": round(score, 2)}
    return best


# --- masjid timetable override -------------------------------------------

def load_timetable(path):
    """CSV with columns date,fajr,sunrise,dhuhr,asr,maghrib,isha (HH:MM, 24h).

    Blank cells fall back to the calculated time. Returns {date: {name: "HH:MM"}}.
    """
    table = {}
    if not path or not os.path.exists(path):
        return table
    with open(path, newline="", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            row = {(k or "").strip().lower(): (v or "").strip() for k, v in row.items()}
            if not row.get("date"):
                continue
            try:
                day = dt.date.fromisoformat(row["date"])
            except ValueError:
                continue
            table[day] = {k: row[k] for k in
                          ["fajr", "sunrise", "dhuhr", "asr", "maghrib", "isha"]
                          + [n + "_iqama" for n in PRAYERS]
                          if row.get(k)}
    return table


def _parse_hhmm(day, text, tz):
    text = text.strip().lower().replace(".", ":")
    pm = text.endswith("pm")
    am = text.endswith("am")
    text = text.replace("am", "").replace("pm", "").strip()
    h, m = [int(x) for x in text.split(":")[:2]]
    if pm and h < 12:
        h += 12
    if am and h == 12:
        h = 0
    return dt.datetime(day.year, day.month, day.day, h, m, tzinfo=tz)


def iqama_for_date(day, timetable):
    """{prayer: "HH:MM" or "J 1:30"} iqama times from the timetable, if any."""
    row = (timetable or {}).get(day) or {}
    return {n: row[n + "_iqama"] for n in PRAYERS if row.get(n + "_iqama")}


def times_for_date(calc, day, timetable=None, offsets=None):
    """Final times: timetable row if present, else calculated + offsets.

    Returns (times dict, source) where source is "masjid" or "calculated".
    """
    times = calc.times(day)
    row = (timetable or {}).get(day)
    if row:
        for name, text in row.items():
            if name.endswith("_iqama"):
                continue
            try:
                times[name] = _parse_hhmm(day, text, calc.tz)
            except (ValueError, IndexError):
                pass
        return times, "masjid"
    for name, mins in (offsets or {}).items():
        if name in times and mins:
            times[name] = times[name] + dt.timedelta(minutes=int(mins))
    return times, "calculated"
