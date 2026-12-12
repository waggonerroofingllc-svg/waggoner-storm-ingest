"""Build the per-property event list for the last N years."""
import datetime as dt, logging, time
from shapely.geometry import Point
from .common import *   # noqa
from . import data

log = logging.getLogger("sreport")
RADIUS_MI = 10.0
MIN_MESH_EVENT_IN = 0.75     # MESH at/above this counts as hail activity (within 10 mi for days that had nearby reports/warnings)
RADAR_ONLY_3MI_IN = 0.75     # radar-only day: list if MESH >= 0.75" within 3 mi of the property, or
RADAR_ONLY_POINT_IN = 0.50   # radar-only day: list if MESH >= 0.50" at the property

def build(lat, lon, years=3, today=None, progress=print, full_mesh_scan=True):
    today = today or dt.datetime.now(UTC)
    spc_today = spc_day_of_utc(today)
    d1 = spc_today
    d0 = dt.date(today.astimezone(CT).year - years, today.astimezone(CT).month, min(today.astimezone(CT).day, 28))
    t0 = time.time(); timing = {}
    inside = lambda la, lo: config.LAT0 + .15 <= la <= config.LAT1 - .15 and config.LON0 + .15 <= lo <= config.LON1 - .15
    if not inside(lat, lon):
        raise RuntimeError(f"Property ({lat:.4f},{lon:.4f}) is outside the Houston-area data coverage bbox {config.BBOX}")

    spc = data.load_spc(d0, d1); timing["spc_s"] = round(time.time() - t0, 1); t1 = time.time()
    warns = data.load_warnings(d0, d1); timing["warnings_s"] = round(time.time() - t1, 1)
    progress(f"  loaded SPC for {len(spc)} days and {len(warns)} warnings in {timing['spc_s'] + timing['warnings_s']:.0f}s")

    circle = circle_polygon(lat, lon, RADIUS_MI)
    pt = Point(lon, lat)
    # --- per-day near-property SPC reports
    days = {}
    for day, rec in spc.items():
        near = []
        for kind in ("hail", "wind"):
            for r in rec[kind]:
                dist = haversine_mi(lat, lon, r["lat"], r["lon"])
                if dist <= RADIUS_MI:
                    t = dt.datetime.fromisoformat(r["time"])
                    near.append({**r, "kind": kind, "dist_mi": round(dist, 1), "dir": compass(bearing_deg(lat, lon, r["lat"], r["lon"])),
                                 "time_dt": t})
        if near: days.setdefault(day, {})["reports"] = sorted(near, key=lambda x: x["dist_mi"])
    # --- warnings near / containing
    near_w = 0
    for w in warns:
        if not (d0 <= w["spc_day"] <= d1): continue
        w["contains"] = w["_shape"].contains(pt)
        if w["contains"] or w["_shape"].intersects(circle):
            near_w += 1
            days.setdefault(w["spc_day"], {}).setdefault("warnings", []).append(w)
    progress(f"  scan-first: {len(days)} candidate days with an SPC report or NWS warning within {RADIUS_MI:.0f} mi")

    if full_mesh_scan:
        cur = d0
        while cur <= d1:
            days.setdefault(cur, {}); cur += dt.timedelta(days=1)
        progress(f"  full MESH scan requested: {len(days)} days (cached grids are reused)")
    # --- MESH for candidate days only
    t2 = time.time(); events = []
    for i, day in enumerate(sorted(days)):
        g, info = data.load_mesh(day)
        mesh = data.analyze_mesh(g, lat, lon) if g is not None else None
        d = days[day]
        reports = d.get("reports", []); wl = d.get("warnings", [])
        contained = [w for w in wl if w["contains"]]
        hail_r = [r for r in reports if r["kind"] == "hail"]; wind_r = [r for r in reports if r["kind"] == "wind"]
        radar_only = not (reports or contained)
        if radar_only:
            # days with no SPC report within 10 mi and no warning polygon containing the address (incl. every day only reached by the full MESH scan)
            if not (mesh and (mesh["max_3"] >= RADAR_ONLY_3MI_IN or mesh["point"] >= RADAR_ONLY_POINT_IN)): continue
        # days with a report or a containing warning are always listed
        radar_only_listed = radar_only
        # event-level facts
        wind_known = [r for r in wind_r if r.get("speed_mph")]
        ev = {"spc_day": day, "mesh": mesh, "mesh_info": info, "reports": reports, "warnings_near": wl, "warnings_contained": contained,
              "hail_reports": hail_r, "wind_reports": wind_r,
              "max_hail_report_10": max((r["size_in"] for r in hail_r), default=None),
              "max_hail_report_3": max((r["size_in"] for r in hail_r if r["dist_mi"] <= 3), default=None),
              "max_wind_report_10": max((r["speed_mph"] for r in wind_known), default=None),
              "max_wind_report_3": max((r["speed_mph"] for r in wind_known if r["dist_mi"] <= 3), default=None),
              "nearest_report": reports[0] if reports else None, "radar_only": radar_only_listed}
        times = [r["time_dt"] for r in reports] + [w["issued_dt"] for w in (contained or wl)]
        ev["first_time"] = min(times) if times else None          # None = radar-only event (no SPC report / warning)
        ev["local_date"] = ev["first_time"].astimezone(CT).date() if times else day
        hail = (mesh["max_1"] >= MIN_MESH_EVENT_IN if mesh else False) or bool(hail_r) or radar_only_listed
        wind = bool(wind_r)
        ev["type"] = "Hail + Wind" if hail and wind else "Hail" if hail else "Wind" if wind else "NWS warning only"
        # significance score (documented in the methodology section)
        sh = max([ (mesh or {}).get("point", 0), 0.9 * (mesh or {}).get("max_1", 0), ev["max_hail_report_3"] or 0 ])
        sw = (ev["max_wind_report_3"] or 0) / 58.0
        ev["score"] = round(max(sh, sw) + (0.05 if contained else 0), 3)
        events.append(ev)
        if (i + 1) % 10 == 0: progress(f"  MESH {i + 1}/{len(days)} days processed")
    timing["mesh_s"] = round(time.time() - t2, 1)
    events.sort(key=lambda e: (e["local_date"], e["spc_day"]), reverse=True)
    return {"events": events, "d0": d0, "d1": d1, "timing": timing, "full_mesh_scan": full_mesh_scan, "counts": {"days_scanned": len(spc), "candidate_days": len(days), "warnings_in_area": len(warns)}}
