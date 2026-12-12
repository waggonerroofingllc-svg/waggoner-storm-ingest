"""Data layer: SPC reports, NWS warnings, MRMS MESH. Scan-first: only days with SPC reports or warnings near the property get a MESH download.
All remote fetches go through the ingest pipeline's polite http.get (per-host rate limit, Retry-After backoff). Everything is cached on disk."""
import csv, datetime as dt, io, json, logging, os, shutil, sys, time
from concurrent.futures import ThreadPoolExecutor
import numpy as np
from shapely.geometry import shape, Point
from .common import *   # noqa

log = logging.getLogger("sreport")
SPC_BASE = config.SPC_BASE

# ----------------------------------------------------------------- SPC reports
def _parse_spc_csv(text, kind, day, url):
    """Tolerant parser: some rows have an unquoted comma inside Location, which shifts columns (the ingest parser skips those)."""
    start, end = mrms.spc_day_window(day)
    out, bad = [], 0
    rows = list(csv.reader(io.StringIO(text)))
    for row in rows[1:]:
        try:
            if len(row) < 8: bad += 1; continue
            idx = None
            for i in range(5, len(row) - 1):
                try: float(row[i]); float(row[i + 1]); idx = i; break
                except ValueError: continue
            if idx is None: bad += 1; continue
            lat, lon = float(row[idx]), float(row[idx + 1])
            if not (config.LAT0 <= lat <= config.LAT1 and config.LON0 <= lon <= config.LON1): continue
            hhmm = row[0].zfill(4)
            d = day + dt.timedelta(days=1) if int(hhmm) < 1200 else day
            t = dt.datetime(d.year, d.month, d.day, int(hhmm[:2]), int(hhmm[2:]), tzinfo=UTC)
            rec = {"time": t.isoformat(), "location": ",".join(row[2:idx - 2]).strip(), "county": row[idx - 2].strip(), "state": row[idx - 1].strip(),
                   "lat": lat, "lon": lon, "remarks": ",".join(row[idx + 2:]).strip(), "url": url}
            if kind == "hail": rec["size_in"] = round(int(row[1]) / 100, 2)
            else:
                sp = row[1].strip(); rec["speed_mph"] = int(sp) if sp.isdigit() else None
            out.append(rec)
        except Exception:
            bad += 1
    return out, bad

def _spc_cache_path(day): return os.path.join(CACHE, "spc", f"{day}.json")

def spc_day(day):
    """{'hail': [...], 'wind': [...], 'urls': {...}} for one SPC day (cached; recent days refreshed hourly)."""
    cp = _spc_cache_path(day)
    recent = day >= dt.date.today() - dt.timedelta(days=4)
    if os.path.exists(cp):
        c = json.load(open(cp))
        if not recent or time.time() - c.get("fetched_epoch", 0) < 3600: return c
    out = {"day": str(day), "hail": [], "wind": [], "urls": {}, "bad_rows": 0, "fetched_epoch": time.time()}
    for kind in ("hail", "wind"):
        url = f"{SPC_BASE}/{day:%y%m%d}_rpts_filtered_{kind}.csv"
        out["urls"][kind] = url
        r = http.get(url, allow_404=True)
        if r.status_code == 404: out.setdefault("missing", []).append(kind); continue
        recs, bad = _parse_spc_csv(r.text, kind, day, url)
        out[kind] = recs; out["bad_rows"] += bad
    json.dump(out, open(cp, "w"))
    return out

def _ingest_scan_empty_days():
    """Days the ingest worker's own scan already found empty for the whole service bbox (read-only use of its cache)."""
    try:
        d = json.load(open(os.path.join(INGEST, "cache", "scan", "spc_reports.json")))
        return {k for k, v in d.items() if v.get("hail") == 0 and v.get("wind") == 0}
    except Exception:
        return set()

def load_spc(d0, d1, workers=4):
    empty = _ingest_scan_empty_days()
    todo, days = [], []
    cur = d0
    while cur <= d1:
        days.append(cur)
        cp = _spc_cache_path(cur)
        if not os.path.exists(cp) or cur >= dt.date.today() - dt.timedelta(days=4):
            if str(cur) in empty and cur < dt.date.today() - dt.timedelta(days=4):
                json.dump({"day": str(cur), "hail": [], "wind": [], "urls": {}, "bad_rows": 0, "source": "ingest-scan-empty", "fetched_epoch": time.time()}, open(cp, "w"))
            else: todo.append(cur)
        cur += dt.timedelta(days=1)
    log.info("SPC: %d days, %d to fetch (rest cached / known empty)", len(days), len(todo))
    done = 0
    with ThreadPoolExecutor(workers) as ex:
        for _ in ex.map(spc_day, todo):
            done += 1
            if done % 100 == 0: log.info("  SPC fetched %d/%d", done, len(todo))
    return {d: spc_day(d) for d in days}

# ----------------------------------------------------------------- NWS warnings
def _month_bounds(y, m):
    s = dt.datetime(y, m, 1, tzinfo=UTC)
    e = dt.datetime(y + (m == 12), (m % 12) + 1, 1, tzinfo=UTC)
    return s, e

def warnings_month(y, m):
    s, e = _month_bounds(y, m)
    cp = os.path.join(CACHE, "warnings", f"{y}-{m:02d}.json")
    final = e <= dt.datetime.now(UTC) - dt.timedelta(days=3)
    if os.path.exists(cp):
        c = json.load(open(cp))
        if final or time.time() - c["fetched_epoch"] < 3600: return c["warnings"]
    feats, url = nws.warnings_between(s, e)
    tags = nws._tags_csv(s, e) if feats else {}
    out, seen = [], set()
    for p, g in feats:
        pid = p["product_id"]
        if pid in seen: continue
        seen.add(pid)
        t = tags.get(pid, {})
        out.append({"product_id": pid, "wfo": p["wfo"], "event_id": p["eventid"], "phenomena": p["phenomena"], "significance": p["significance"],
                    "issued": p["utc_issue"], "expires": p["utc_expire"], "label": p.get("event_label"),
                    "max_wind_mph": t.get("max_wind_mph"), "max_hail_in": t.get("max_hail_in"), "tornado_tag": t.get("tornado_tag"),
                    "geometry": json.loads(json.dumps(g.__geo_interface__)), "url": url})
    json.dump({"fetched_epoch": time.time(), "warnings": out}, open(cp, "w"))
    return out

def load_warnings(d0, d1):
    cur = dt.date(d0.year, d0.month, 1)
    allw, seen = [], set()
    while cur <= d1:
        for w in warnings_month(cur.year, cur.month):
            if w["product_id"] in seen: continue
            seen.add(w["product_id"]); w["_shape"] = shape(w["geometry"]); allw.append(w)
        cur = (cur.replace(day=28) + dt.timedelta(days=4)).replace(day=1)
    for w in allw:
        w["issued_dt"] = dt.datetime.fromisoformat(w["issued"].replace("Z", "+00:00"))
        w["expires_dt"] = dt.datetime.fromisoformat(w["expires"].replace("Z", "+00:00"))
        w["spc_day"] = spc_day_of_utc(w["issued_dt"])
    return allw

# ----------------------------------------------------------------- MESH
def mesh_source_url(day):
    end = dt.datetime.combine(day + dt.timedelta(days=1), dt.time(12), tzinfo=UTC)
    return f"{config.MRMS_ARCHIVE_BASE}/{end:%Y/%m/%d}/mrms/ncep/MESH_Max_1440min/MESH_Max_1440min_00.50_{end:%Y%m%d-%H%M%S}.grib2.gz"

def load_mesh(day):
    """Returns (Grid or None, info dict). Re-uses the ingest worker's cached grids (read-only) when present."""
    end = dt.datetime.combine(day + dt.timedelta(days=1), dt.time(12), tzinfo=UTC)
    now = dt.datetime.now(UTC)
    name = f"MESH_Max_1440min_00.50_{end:%Y%m%d-%H%M%S}.npz"
    info = {"source_url": mesh_source_url(day), "product": "MRMS MESH_Max_1440min", "provisional": False}
    mine = os.path.join(CACHE, "mesh", name)
    theirs = os.path.join(INGEST, "cache", "mesh", name)
    if not os.path.exists(mine) and os.path.exists(theirs):
        shutil.copy(theirs, mine)
    if end > now:                       # SPC day still in progress: provisional hourly-max composite
        try:
            res = mrms.current_day_grid(day, now)
            info.update(provisional=True, product=res.product, source_url=res.urls[-1] if res.urls else info["source_url"])
            return res.grid, info
        except Exception as e:
            info["error"] = f"provisional grid unavailable: {e}"; return None, info
    try:
        res = mrms.final_grid(day, source="archive" if end < now - dt.timedelta(days=2) else "auto")
    except Exception as e:
        info["error"] = str(e)[:200]; return None, info
    if res is None:
        info["error"] = "MESH file not found in NOAA/Iowa State archive"; return None, info
    info["source_url"] = res.urls[0] if res.urls else info["source_url"]
    info["valid_utc"] = res.grid.valid.isoformat()
    return res.grid, info

def analyze_mesh(grid, lat0, lon0, radii=(1, 3, 10)):
    la = grid.lat[:, None]; lo = grid.lon[None, :]
    dy = (la - lat0) * 69.09
    dx = (lo - lon0) * 69.17 * math.cos(math.radians(lat0))
    d = np.hypot(dx, dy)
    covered = grid.lat.min() <= lat0 <= grid.lat.max() and grid.lon.min() <= lon0 <= grid.lon.max()
    iy = int(np.abs(grid.lat - lat0).argmin()); ix = int(np.abs(grid.lon - lon0).argmin())
    res = {"covered": bool(covered), "point": round(float(grid.inch[iy, ix]), 2)}
    for R in radii:
        m = d <= R
        res[f"max_{R}"] = round(float(max(grid.inch[m].max() if m.any() else 0.0, res["point"])), 2)
    m = d <= max(radii)
    if m.any():
        sub = np.where(m, grid.inch, -1.0)
        j = np.unravel_index(sub.argmax(), sub.shape)
        res["max_10_at"] = {"lat": float(grid.lat[j[0]]), "lon": float(grid.lon[j[1]]), "dist_mi": round(float(d[j]), 1),
                            "dir": compass(bearing_deg(lat0, lon0, float(grid.lat[j[0]]), float(grid.lon[j[1]]))) if d[j] > 0.3 else "at property"}
    return res
