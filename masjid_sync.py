"""Downloads the masjid's published prayer times into timetable.csv.

Reads the masjid's page on Pillars (thepillarsapp.com/mosques/...), which publishes
the masjid's own start (athan) and jamaat (iqama) times a few weeks at a time.
Each sync merges new days into timetable.csv, so days already saved are kept
even after they drop off the page. If a sync fails, Salah Hub keeps using the
days it already has, then its calculated times.
"""

import csv
import datetime as dt
import html
import os
import re
import urllib.request

COLUMNS = ["date", "fajr", "sunrise", "dhuhr", "asr", "maghrib", "isha",
           "fajr_iqama", "dhuhr_iqama", "asr_iqama", "maghrib_iqama", "isha_iqama"]
CELLS = ["fajr", "sunrise", "dhuhr", "asr", "maghrib", "isha"]
USER_AGENT = "SalahHub/1.0 (personal home adhan player)"

_ROW = re.compile(r'<tr[^>]*\bdata-date="(\d{4}-\d{2}-\d{2})"[^>]*>(.*?)</tr>', re.S | re.I)
_TD = re.compile(r"<td[^>]*>(.*?)</td>", re.S | re.I)
_SUB = re.compile(r'<span[^>]*class="[^"]*\bsub\b[^"]*"[^>]*>(.*?)</span>', re.S | re.I)
_TIME = re.compile(r"(\d{1,2}):(\d{2})\s*([AaPp][Mm])?")


def _text(fragment):
    return html.unescape(re.sub(r"<[^>]+>", " ", fragment)).strip()


def _to24(name, text):
    """'1:26' in the Dhuhr column -> '13:26'. The page omits AM/PM."""
    m = _TIME.search(text or "")
    if not m:
        return ""
    h, mi, ampm = int(m.group(1)), int(m.group(2)), (m.group(3) or "").lower()
    if ampm == "pm" and h < 12:
        h += 12
    elif ampm == "am" and h == 12:
        h = 0
    elif not ampm:
        if name == "dhuhr" and h < 11:
            h += 12
        elif name in ("asr", "maghrib", "isha") and h < 12:
            h += 12
    if not (0 <= h < 24 and 0 <= mi < 60):
        return ""
    return "%02d:%02d" % (h, mi)


def parse(page):
    """Return {date: row dict} from the page's monthly timetable."""
    out = {}
    for date_s, body in _ROW.findall(page):
        cells = _TD.findall(body)
        if len(cells) != len(CELLS):
            continue
        row = {"date": date_s}
        for name, cell in zip(CELLS, cells):
            sub = _SUB.search(cell)
            iqama = _text(sub.group(1)) if sub else ""
            athan = _text(_SUB.sub("", cell))
            row[name] = _to24(name, athan)
            if name != "sunrise" and iqama:
                if iqama.upper().startswith("J"):
                    row[name + "_iqama"] = "Jumuah " + _to24(name, iqama)
                else:
                    row[name + "_iqama"] = _to24(name, iqama)
        if all(row.get(n) for n in ["fajr", "dhuhr", "asr", "maghrib", "isha"]):
            out[date_s] = row
    return out


def fetch(url, timeout=30):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def merge_into(path, rows, keep_days=400):
    """Merge parsed rows into the CSV at path. Returns number of days added or changed."""
    existing = {}
    if os.path.exists(path):
        with open(path, newline="", encoding="utf-8-sig") as f:
            for r in csv.DictReader(f):
                if r.get("date"):
                    existing[r["date"].strip()] = {k: (v or "").strip() for k, v in r.items() if k}
    changed = 0
    for d, r in rows.items():
        old = existing.get(d, {})
        merged = dict(old)
        merged.update(r)
        if any(old.get(k, "") != merged.get(k, "") for k in COLUMNS):
            changed += 1
        existing[d] = merged
    cutoff = (dt.date.today() - dt.timedelta(days=keep_days)).isoformat()
    tmp = path + ".tmp"
    with open(tmp, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS, extrasaction="ignore")
        w.writeheader()
        for d in sorted(existing):
            if d >= cutoff:
                w.writerow({k: existing[d].get(k, "") for k in COLUMNS})
    os.replace(tmp, path)
    return changed


def sync(url, path):
    """Fetch, parse and merge. Returns (days_found, days_changed, last_date)."""
    rows = parse(fetch(url))
    if not rows:
        raise ValueError("No prayer times found on the page (its layout may have changed)")
    changed = merge_into(path, rows)
    return len(rows), changed, max(rows)


if __name__ == "__main__":  # manual test: python3 masjid_sync.py <url-or-file>
    import sys
    src = sys.argv[1]
    page = open(src, encoding="utf-8").read() if os.path.exists(src) else fetch(src)
    for d, r in sorted(parse(page).items()):
        print(d, " ".join("%s=%s" % (k, r.get(k, "")) for k in COLUMNS[1:]))
