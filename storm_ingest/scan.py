"""Scan-first backfill: find which SPC days in a date range had anything in the bbox before downloading any MESH grid.
A day is a candidate when it has (a) an SPC hail or wind report in the bbox, or (b) an SV/TO warning polygon touching the bbox.
Results are cached on disk (cache/scan/*.json) so scans resume and re-runs are free."""
import datetime as dt, json, logging, os
from concurrent.futures import ThreadPoolExecutor
from . import config, nws, spc

log = logging.getLogger("storm.scan")

def _path(name):
    d = os.path.join(config.CACHE_DIR, "scan"); os.makedirs(d, exist_ok=True)
    return os.path.join(d, name)

def _load(name):
    try: return json.load(open(_path(name)))
    except (OSError, ValueError): return {}

def _scan_one(day):
    h, _ = spc.reports(day, "hail"); w, _ = spc.reports(day, "wind")
    return str(day), {"hail": len(h), "wind": len(w), "max_hail_in": max((x["size_in"] for x in h), default=None)}

def scan(d0, d1, *, workers=4, rescan_recent_days=3):
    """Returns {"days": {YYYY-MM-DD: {...}}, "candidates": [dates]}"""
    reports = _load("spc_reports.json")
    todo = []
    cur = d0
    cutoff = dt.date.today() - dt.timedelta(days=rescan_recent_days)
    while cur <= d1:
        if str(cur) not in reports or cur >= cutoff: todo.append(cur)
        cur += dt.timedelta(days=1)
    log.info("SPC scan: %d days cached, %d to fetch", (d1 - d0).days + 1 - len(todo), len(todo))
    done = 0
    with ThreadPoolExecutor(workers) as ex:
        for k, v in ex.map(_scan_one, todo):
            reports[k] = v; done += 1
            if done % 100 == 0:
                json.dump(reports, open(_path("spc_reports.json"), "w")); log.info("SPC scan %d/%d", done, len(todo))
    json.dump(reports, open(_path("spc_reports.json"), "w"))

    wcache = _load("warning_days.json")                      # {"YYYY-MM": [days]} for completed months
    wdays = set()
    cur = dt.date(d0.year, d0.month, 1)
    while cur <= d1:
        key = cur.strftime("%Y-%m")
        nxt = (cur.replace(day=28) + dt.timedelta(days=4)).replace(day=1)
        full_month_in_past = nxt <= dt.date.today() - dt.timedelta(days=3)
        if key in wcache and full_month_in_past:
            wdays |= {dt.date.fromisoformat(x) for x in wcache[key]}
        else:
            lo, hi = max(cur, d0 - dt.timedelta(days=1)), min(nxt - dt.timedelta(days=1), d1 + dt.timedelta(days=1))
            got = nws.warning_days(lo, hi)
            wdays |= got
            if full_month_in_past and cur >= d0.replace(day=1) and nxt - dt.timedelta(days=1) <= d1:
                wcache[key] = sorted(str(x) for x in got); json.dump(wcache, open(_path("warning_days.json"), "w"))
        cur = nxt
    days = {}
    for k, v in reports.items():
        t = dt.date.fromisoformat(k)
        if d0 <= t <= d1: days[k] = dict(v)
    for t in wdays:
        if d0 <= t <= d1: days.setdefault(str(t), {"hail": 0, "wind": 0, "max_hail_in": None})["warnings"] = True
    cands = sorted(dt.date.fromisoformat(k) for k, v in days.items() if v["hail"] or v["wind"] or v.get("warnings"))
    return {"days": days, "candidates": cands}
