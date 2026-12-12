"""NWS Severe Thunderstorm / Tornado warning polygons (storm-based warnings) via the Iowa Environmental Mesonet VTEC archive.
Geometry: /api/1/vtec/sbw_interval.geojson   Impact tags (max wind / hail / tornado): cgi-bin/request/gis/watchwarn.py?accept=csv"""
import csv, datetime as dt, io, logging
from shapely.geometry import shape, MultiPolygon
from . import config, http
from .mrms import spc_day_window, UTC
from .swaths import BBOX

log = logging.getLogger("storm.nws")

def _wfo_qs(): return "".join(f"&wfo={w}" for w in config.WFOS)

def _tags_csv(start, end):
    """{product_id: {max_wind_mph, max_hail_in, tornado_tag}} for SV/TO warnings issued in [start, end)."""
    q = (f"accept=csv&year1={start.year}&month1={start.month}&day1={start.day}&hour1={start.hour}&minute1={start.minute}"
         f"&year2={end.year}&month2={end.month}&day2={end.day}&hour2={end.hour}&minute2={end.minute}"
         f"&phenomena=SV&phenomena=TO&significance=W{_wfo_qs()}")
    r = http.get(f"{config.IEM_BASE}/cgi-bin/request/gis/watchwarn.py?{q}")
    out = {}
    num = lambda v, cast: cast(v) if v not in (None, "", "UNK") and v.replace(".", "", 1).isdigit() else None
    for row in csv.DictReader(io.StringIO(r.text)):
        pid = row.get("product_id")
        if not pid or pid in out: continue
        out[pid] = {"max_wind_mph": num(row.get("windtag"), lambda s: int(float(s))), "max_hail_in": num(row.get("hailtag"), float),
                    "tornado_tag": (row.get("tornadotag") or None)}
    return out

def warnings_between(start, end, *, clip=True):
    """Issuance polygons of SV/TO warnings issued in [start, end) that touch the service bbox."""
    url = (f"{config.IEM_BASE}/api/1/vtec/sbw_interval.geojson?begints={start:%Y-%m-%dT%H:%M:%SZ}"
           f"&endts={end:%Y-%m-%dT%H:%M:%SZ}&ph=SV&ph=TO&only_new=true{_wfo_qs()}")
    fc = http.get(url).json()
    feats = []
    for f in fc.get("features", []):
        g = shape(f["geometry"])
        if clip and not g.intersects(BBOX): continue
        feats.append((f["properties"], g))
    return feats, url

def warnings(day, known=None):
    start, end = spc_day_window(day)
    feats, url = warnings_between(start, end)
    if not feats: return [], url
    tags = _tags_csv(start, end)
    out, seen = [], set()
    for p, g in feats:
        pid = p["product_id"]
        if pid in seen: continue
        seen.add(pid)
        if g.geom_type == "Polygon": g = MultiPolygon([g])
        t = tags.get(pid, {"max_wind_mph": None, "max_hail_in": None, "tornado_tag": None})
        out.append({"wfo": p["wfo"], "vtec_event_id": p["eventid"], "product_id": pid, "warning_type": p["phenomena"],
                    "significance": p["significance"], "issued_at": dt.datetime.fromisoformat(p["utc_issue"].replace("Z", "+00:00")),
                    "expires_at": dt.datetime.fromisoformat(p["utc_expire"].replace("Z", "+00:00")),
                    "label": p.get("event_label"), "geometry": g, **t})
    return out, url

def warning_days(d0, d1):
    """SPC days in [d0, d1] that have at least one SV/TO warning touching the bbox (monthly bulk requests)."""
    days, cur = set(), dt.date(d0.year, d0.month, 1)
    while cur <= d1:
        nxt = (cur.replace(day=28) + dt.timedelta(days=4)).replace(day=1)
        s = max(dt.datetime(cur.year, cur.month, cur.day, tzinfo=UTC), dt.datetime(d0.year, d0.month, d0.day, tzinfo=UTC) - dt.timedelta(hours=12))
        e = dt.datetime(nxt.year, nxt.month, nxt.day, tzinfo=UTC)
        feats, _ = warnings_between(s, e)
        for p, g in feats:
            t = dt.datetime.fromisoformat(p["utc_issue"].replace("Z", "+00:00"))
            days.add((t - dt.timedelta(hours=12)).date())
        log.info("warning scan %s: %d warnings in bbox", cur.strftime("%Y-%m"), len(feats))
        cur = nxt
    return {d for d in days if d0 <= d <= d1}
