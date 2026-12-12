#!/usr/bin/env python3
"""Background pre-fill of the MESH cache for the storm report (default 2021-01-01 .. today, newest day first).
Polite: the ingest pipeline's per-host limiter spaces archive requests (>= 2 s apart, Retry-After backoff on 429/5xx).
Cache layout: storm-report/cache/mesh/*.npz (the ingest module's cache dir is pointed here). Grids the ingest worker already
cached in ingest/cache/mesh are copied in first (read-only use of that folder). Days with no archive file are recorded in
cache/mesh/_missing.json so they are not retried on every run (retried after 7 days)."""
import argparse, datetime as dt, json, os, shutil, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from sreport.common import *   # noqa
from sreport import data

def stamp(day): return f"{day + dt.timedelta(days=1):%Y%m%d}"

def have(day):
    s = stamp(day)
    for d in (os.path.join(CACHE, "mesh"), os.path.join(INGEST, "cache", "mesh")):
        for pre in ("MESH_Max_1440min", "MRMS_Max_1440min", "MRMS_MESH_Max_1440min"):
            p = os.path.join(d, f"{pre}_00.50_{s}-120000.npz")
            if os.path.exists(p) and os.path.getsize(p) > 0:
                mine = os.path.join(CACHE, "mesh", os.path.basename(p))
                if d != os.path.join(CACHE, "mesh") and not os.path.exists(mine):
                    try: shutil.copy(p, mine)
                    except OSError: pass
                return True
    return False

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--from", dest="d0", default="2021-01-01"); ap.add_argument("--to", dest="d1", default=None)
    a = ap.parse_args()
    d0 = dt.date.fromisoformat(a.d0)
    d1 = dt.date.fromisoformat(a.d1) if a.d1 else dt.datetime.now(UTC).date() - dt.timedelta(days=1)
    mp = os.path.join(CACHE, "mesh", "_missing.json")
    try: missing = json.load(open(mp))
    except Exception: missing = {}
    days = [d1 - dt.timedelta(i) for i in range((d1 - d0).days + 1)]
    todo = [d for d in days if not have(d) and (str(d) not in missing or time.time() - missing[str(d)] > 7 * 86400)]
    print(f"{dt.datetime.now():%H:%M:%S} fill {d0}..{d1}: {len(days)} days, {len(todo)} to download", flush=True)
    ok = fail = 0; t0 = time.time()
    for i, d in enumerate(todo, 1):
        g, info = data.load_mesh(d)
        if g is None:
            fail += 1; missing[str(d)] = time.time(); json.dump(missing, open(mp, "w"))
            print(f"  missing {d}: {info.get('error')}", flush=True)
        else: ok += 1
        if i % 25 == 0 or i == len(todo):
            el = time.time() - t0
            print(f"{dt.datetime.now():%H:%M:%S} {i}/{len(todo)} ok={ok} missing={fail} elapsed={el/60:.1f}min rate={el/max(i,1):.1f}s/day", flush=True)
    print(f"{dt.datetime.now():%H:%M:%S} DONE ok={ok} missing={fail}", flush=True)

if __name__ == "__main__":
    main()
