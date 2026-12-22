"""Finding a masjid or a city, for setup.

- Masjids: the Pillars mosque directory (public sitemap; mosques in the US, UK
  and Canada). Each mosque page publishes that mosque's own adhan and iqama
  times, which masjid_sync.py downloads.
- Cities: Open-Meteo's free geocoding service (worldwide), giving coordinates
  and the time zone for calculated prayer times.
"""

import html
import json
import os
import re
import time
import urllib.parse
import urllib.request

USER_AGENT = "SalahHub/1.0 (personal home adhan player)"
SITEMAP_URL = "https://thepillarsapp.com/mosques/sitemap.xml"
GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
CACHE_DAYS = 7

COUNTRY_NAMES = {"us": "USA", "uk": "UK", "ca": "Canada"}

# Suggested calculation method and Asr by country (ISO code), for city setup.
COUNTRY_METHOD = {
    "US": "isna", "CA": "isna", "GB": "mwl", "IE": "mwl",
    "PK": "karachi", "IN": "karachi", "BD": "karachi", "AF": "karachi", "LK": "karachi",
    "SA": "makkah", "YE": "makkah", "BH": "makkah", "OM": "makkah",
    "AE": "dubai", "KW": "kuwait", "QA": "qatar",
    "EG": "egypt", "SY": "egypt", "IQ": "egypt", "LB": "egypt", "JO": "egypt",
    "LY": "egypt", "SD": "egypt", "PS": "egypt", "DZ": "egypt", "MA": "egypt", "TN": "egypt",
    "MY": "singapore", "SG": "singapore", "ID": "singapore", "BN": "singapore",
    "TR": "turkey", "FR": "france", "RU": "russia",
}
HANAFI_COUNTRIES = {"PK", "IN", "BD", "AF", "TR"}


def _get(url, timeout=30):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


_UPPER = {"sw", "se", "nw", "ne", "usa", "uk", "ii", "iii", "icc", "mas", "isb", "ic"}


def _title(slug):
    return " ".join(w.upper() if w in _UPPER else w.capitalize()
                    for w in slug.replace("_", "-").split("-") if w)


def _norm(text):
    return re.sub(r"[^a-z0-9 ]+", " ", (text or "").lower())


def parse_sitemap(xml):
    """Pillars sitemap -> list of mosque dicts."""
    out = []
    for url in re.findall(r"<loc>\s*([^<]+?)\s*</loc>", xml):
        m = re.match(r"https://thepillarsapp\.com/mosques/([a-z]{2})/(.+?)/?$", url)
        if not m:
            continue
        country, rest = m.group(1), m.group(2).strip("/").split("/")
        if len(rest) == 3:      # us/<state>/<city>/<mosque>
            region, city, slug = rest
        elif len(rest) == 2:    # uk|ca/<city>/<mosque>
            region, (city, slug) = "", rest
        else:
            continue
        place = ", ".join(x for x in [_title(city), region.upper(),
                                      COUNTRY_NAMES.get(country, country.upper())] if x)
        out.append({"name": _title(slug), "place": place,
                    "url": url if url.endswith("/") else url + "/"})
    return out


class MasjidDirectory:
    def __init__(self, cache_path):
        self.cache_path = cache_path
        self.items = []
        self.loaded_at = 0

    def _load(self):
        if self.items and time.time() - self.loaded_at < CACHE_DAYS * 86400:
            return
        cached = None
        try:
            with open(self.cache_path, encoding="utf-8") as f:
                cached = json.load(f)
        except (OSError, ValueError):
            pass
        fresh = cached and time.time() - cached.get("at", 0) < CACHE_DAYS * 86400
        if not fresh:
            try:
                items = parse_sitemap(_get(SITEMAP_URL))
                if items:
                    cached = {"at": time.time(), "items": items}
                    tmp = self.cache_path + ".tmp"
                    with open(tmp, "w", encoding="utf-8") as f:
                        json.dump(cached, f)
                    os.replace(tmp, self.cache_path)
            except Exception:
                if not cached:
                    raise
        self.items = cached["items"]
        self.loaded_at = cached["at"]

    def search(self, query, limit=25):
        self._load()
        words = _norm(query).split()
        if not words:
            return []
        scored = []
        for it in self.items:
            name, place = _norm(it["name"]), _norm(it["place"])
            hay = name + " " + place
            if not all(w in hay for w in words):
                continue
            score = sum(3 if w in name.split() else (2 if w in name else 1) for w in words)
            if name.startswith(words[0]):
                score += 2
            scored.append((-score, it["name"], it))
        scored.sort(key=lambda x: (x[0], x[1]))
        return [s[2] for s in scored[:limit]]

    def count(self):
        self._load()
        return len(self.items)


def mosque_info(page):
    """Name, address and coordinates from a Pillars mosque page's structured data."""
    for block in re.findall(r'<script type="application/ld\+json">(.*?)</script>', page, re.S):
        try:
            data = json.loads(block)
        except ValueError:
            continue
        items = data.get("@graph", [data]) if isinstance(data, dict) else data
        for it in items if isinstance(items, list) else []:
            if not isinstance(it, dict) or it.get("@type") != "Mosque":
                continue
            geo = it.get("geo") or {}
            addr = it.get("address") or {}
            place = ", ".join(x for x in [addr.get("addressLocality"),
                                          addr.get("addressRegion"),
                                          addr.get("addressCountry")] if x)
            try:
                lat, lng = float(geo["latitude"]), float(geo["longitude"])
            except (KeyError, TypeError, ValueError):
                lat = lng = None
            return {"name": html.unescape(it.get("name") or ""), "place": place,
                    "country": (addr.get("addressCountry") or "").upper(),
                    "lat": lat, "lng": lng}
    return None


def timezone_for(lat, lng):
    """Time zone name (e.g. Europe/London) for coordinates, via Open-Meteo."""
    q = urllib.parse.urlencode({"latitude": lat, "longitude": lng, "timezone": "auto",
                                "forecast_days": 1, "current": "temperature_2m"})
    data = json.loads(_get("https://api.open-meteo.com/v1/forecast?" + q, timeout=20))
    return data.get("timezone") or ""


def search_cities(query, limit=10):
    q = urllib.parse.urlencode({"name": query.strip(), "count": limit,
                                "language": "en", "format": "json"})
    data = json.loads(_get(GEOCODE_URL + "?" + q))
    out = []
    for r in data.get("results") or []:
        if r.get("latitude") is None or not r.get("timezone"):
            continue
        parts = []
        for x in [r.get("name"), r.get("admin1"), r.get("country")]:
            if x and x not in parts:
                parts.append(x)
        place = ", ".join(parts)
        cc = (r.get("country_code") or "").upper()
        out.append({"name": r.get("name"), "place": place, "country": cc,
                    "lat": round(float(r["latitude"]), 4),
                    "lng": round(float(r["longitude"]), 4),
                    "tz": r["timezone"],
                    "method": COUNTRY_METHOD.get(cc, "mwl"),
                    "asr": "hanafi" if cc in HANAFI_COUNTRIES else "standard"})
    return out
