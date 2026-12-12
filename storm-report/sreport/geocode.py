"""US Census geocoder (free, no key)."""
import hashlib, json, os, requests
from .common import CACHE

URL = "https://geocoding.geo.census.gov/geocoder/locations/onelineaddress"

def geocode(address):
    key = hashlib.sha1(address.lower().strip().encode()).hexdigest()[:16]
    cp = os.path.join(CACHE, "geocode", key + ".json")
    if os.path.exists(cp):
        return json.load(open(cp))
    last = None
    for bench in ("Public_AR_Current", "Public_AR_ACS2023"):
        for attempt in range(3):
            try:
                r = requests.get(URL, params={"address": address, "benchmark": bench, "format": "json"}, timeout=40,
                                 headers={"User-Agent": "waggoner-storm-report/1.0 (contact: tyler@waggonerroofing.com)"})
                r.raise_for_status()
                m = r.json()["result"]["addressMatches"]
                if m:
                    res = {"lat": m[0]["coordinates"]["y"], "lon": m[0]["coordinates"]["x"], "matched": m[0]["matchedAddress"],
                           "source": "US Census Geocoder (" + bench + ")", "query": address}
                    json.dump(res, open(cp, "w")); return res
                last = "no match"; break
            except Exception as e:
                last = str(e)
    raise RuntimeError(f"Census geocoder could not match '{address}' ({last}). Pass --lat/--lon to override.")
