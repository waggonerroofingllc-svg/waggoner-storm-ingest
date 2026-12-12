"""Shared setup: paths, imports of the ingest pipeline (read-only), geo helpers."""
import math, os, sys, datetime as dt
from zoneinfo import ZoneInfo

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# in the standalone repo the ingest package (storm_ingest/) sits one level above storm-report/
INGEST = os.path.abspath(os.path.join(ROOT, ".."))
# the report data box (and the cached MESH/SPC/warning data) is the same ~100 mi Houston box as the ingest worker default.
# Cached grids are clipped to this box, so changing it means rebuilding the cache (new cache key + seed asset).
os.environ.setdefault("STORM_BBOX", "-97.05,28.3,-93.7,31.25")
CACHE = os.path.join(ROOT, "cache")
for sub in ("spc", "warnings", "mesh", "tiles", "geocode"):
    os.makedirs(os.path.join(CACHE, sub), exist_ok=True)
# the ingest package reads its config from the environment at import time: point its cache at OUR cache dir
# (the ingest worker's own cache is only ever read, never written) and give it a report-specific User-Agent.
os.environ["STORM_CACHE_DIR"] = CACHE
os.environ.setdefault("STORM_USER_AGENT", "waggoner-storm-report/1.0 (contact: tyler@waggonerroofing.com)")
if INGEST not in sys.path:
    sys.path.insert(0, INGEST)
from storm_ingest import config, http, mrms, nws   # noqa: E402  (reused pipeline modules)

UTC = dt.timezone.utc
CT = ZoneInfo("America/Chicago")
R_MI = 3958.8
COMPASS = ["N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE", "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW"]

def haversine_mi(lat1, lon1, lat2, lon2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 2 * R_MI * math.asin(math.sqrt(a))

def bearing_deg(lat1, lon1, lat2, lon2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dl = math.radians(lon2 - lon1)
    y = math.sin(dl) * math.cos(p2)
    x = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return (math.degrees(math.atan2(y, x)) + 360) % 360

def compass(deg):
    return COMPASS[int((deg + 11.25) // 22.5) % 16]

def spc_day_of_utc(t):
    """SPC convective day (12Z-12Z) containing an aware datetime."""
    return (t.astimezone(UTC) - dt.timedelta(hours=12)).date()

def fmt_ct(t, fmt="%b %d, %Y %I:%M %p"):
    return t.astimezone(CT).strftime(fmt).replace(" 0", " ") + " " + t.astimezone(CT).tzname()

def circle_polygon(lat, lon, radius_mi, n=96):
    from shapely.geometry import Polygon
    pts = []
    dlat = radius_mi / 69.09
    dlon = radius_mi / (69.17 * math.cos(math.radians(lat)))
    for i in range(n):
        a = 2 * math.pi * i / n
        pts.append((lon + dlon * math.sin(a), lat + dlat * math.cos(a)))
    return Polygon(pts)
