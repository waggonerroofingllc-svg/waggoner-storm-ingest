"""Command line entry point:  python -m storm_ingest [options]

  (no args)                    live run: update the SPC day in progress (+ finalize yesterday right after 12Z)
  --date 2024-03-15            backfill one SPC day from the Iowa State archive
  --from 2024-03-01 --to 2024-03-31   backfill a range
  --dry-run [--out DIR]        write GeoJSON files instead of touching the database (no DATABASE_URL needed)
  --loop                       stay running (always-on worker): live run every --interval s (--active-interval s while hail is falling)
  --healthcheck                exit 1 if the newest MRMS file on NCEP is stale
  --extra-reports              sync extra report sources (NWS LSR, CoCoRaHS hail, ASOS gusts >= 50 mph) and exit
  --extra-days N               with --extra-reports: days back to sync (default 3); backfill uses --from/--to
"""
import argparse, datetime as dt, json, logging, os, signal, sys, time
from . import config, http, mrms, pipeline

log = logging.getLogger("storm")
UTC = dt.timezone.utc

def parse_args(argv=None):
    p = argparse.ArgumentParser(prog="storm_ingest", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--date", help="backfill this SPC day (YYYY-MM-DD)")
    p.add_argument("--from", dest="date_from"); p.add_argument("--to", dest="date_to")
    p.add_argument("--days", help="backfill a comma-separated list of SPC days (YYYY-MM-DD,YYYY-MM-DD,...)")
    p.add_argument("--dry-run", action="store_true", help="write GeoJSON to --out instead of the database")
    p.add_argument("--out", default="dry-run-output")
    p.add_argument("--mesh-source", choices=["auto", "live", "archive"], default=None,
                   help="where final MESH_Max_1440min comes from (default: archive for backfill, auto for live reconcile)")
    p.add_argument("--day-delay", type=float, default=3.0, help="seconds to pause between backfill days")
    p.add_argument("--scan", action="store_true", help="with --from/--to: scan SPC reports + NWS warnings first and only process days that had something")
    p.add_argument("--scan-only", action="store_true", help="just print/write the candidate days (no MESH download, no DB)")
    p.add_argument("--scan-workers", type=int, default=4)
    p.add_argument("--force", action="store_true", help="re-process days already marked done in cache/done/")
    p.add_argument("--loop", action="store_true"); p.add_argument("--interval", type=int, default=600)
    p.add_argument("--active-interval", type=int, default=180)
    p.add_argument("--no-reconcile", action="store_true", help="live: skip finalizing yesterday")
    p.add_argument("--healthcheck", action="store_true")
    p.add_argument("--now", help="(testing) pretend it is this UTC time, ISO format")
    p.add_argument("--gate", action="store_true", help="scheduled live run: cheap check first (NWS warnings + SPC reports); exit 'quiet' without MRMS if nothing qualifies")
    p.add_argument("--no-gate", action="store_true", help="live run without the gate (always scan)")
    p.add_argument("--mesh-file", help="(testing) use this local MESH GRIB2(.gz) instead of downloading")
    p.add_argument("--extra-reports", action="store_true", help="only sync extra report sources (LSR, CoCoRaHS, ASOS)")
    p.add_argument("--extra-days", type=int, default=3)
    p.add_argument("--no-extra", action="store_true", help="skip the extra report sources in live runs")
    p.add_argument("-v", "--verbose", action="store_true")
    return p.parse_args(argv)

def utcnow(args): return dt.datetime.fromisoformat(args.now.replace("Z", "+00:00")) if args.now else dt.datetime.now(UTC)

def run_day(day, *, now, mode, sink, args, mesh_source="auto", allow_missing=False):
    t0 = time.monotonic()
    out = {"day": str(day), "mode": mode}
    try:
        r = pipeline.build_day(day, now=now, mode=mode, mesh_source=mesh_source, mesh_file=args.mesh_file, allow_missing_mesh=allow_missing)
        out.update({"final": r.final, "event": r.created_event, "max_mesh_in": r.max_mesh_in, "hail_reports": len(r.hail),
                    "wind_reports": len(r.wind), "warnings": len(r.warns), "swaths": len(r.bands), "active": r.active,
                    "mesh_valid": r.mesh.grid.valid.isoformat() if r.mesh else None, "mesh_gaps": r.mesh.gaps if r.mesh else None})
        if not r.created_event:
            out["note"] = "no hail >= 0.75in or severe wind in bbox; no event written"
        else:
            out["reason"] = r.reason
            out["write"] = sink.write(r)
        out["ok"] = True
    except Exception as e:
        log.exception("day %s failed", day)
        out.update({"ok": False, "error": f"{e.__class__.__name__}: {e}"})
    out["seconds"] = round(time.monotonic() - t0, 1)
    return out

def live_run(sink, args):
    now = utcnow(args)
    cur = mrms.spc_day_of(now)
    res = [run_day(cur, now=now, mode="live", sink=sink, args=args)]
    start, _ = mrms.spc_day_window(cur)
    if not args.no_reconcile and not args.mesh_file and now - start < dt.timedelta(hours=6):
        prev = cur - dt.timedelta(days=1)
        status = sink.event_status(prev) if hasattr(sink, "event_status") else None
        if status != "final":
            r = run_day(prev, now=now, mode="final", sink=sink, args=args, mesh_source=args.mesh_source or "auto")
            if not r["ok"] and "not available yet" in r.get("error", ""):
                r["ok"] = True; r["note"] = "final 24h grid not published yet; will retry next run"
            res.append(r)
    return res

def _target_tag(args):
    """Identify the destination (host + database name only, never credentials) so done-markers from one DB never skip work for another."""
    if args.dry_run: return "dry-" + os.path.abspath(args.out).replace(os.sep, "_")[-40:]
    from urllib.parse import urlparse
    u = urlparse(os.environ.get("DATABASE_URL", ""))
    return f"{u.hostname}_{u.port}_{u.path.strip('/')}".replace("/", "_")

def _done_marker(day, args):
    d = os.path.join(config.CACHE_DIR, "done", _target_tag(args)); os.makedirs(d, exist_ok=True)
    return os.path.join(d, str(day))

def backfill(days, sink, args):
    res = []
    now = utcnow(args)
    first = True
    for d in days:
        mode = "live" if mrms.spc_day_window(d)[1] > now else "final"
        marker = _done_marker(d, args)
        if args.scan and not args.force and mode == "final" and os.path.exists(marker):
            res.append({"day": str(d), "mode": mode, "ok": True, "skipped": "already done (cache/done)"}); continue
        if not first: time.sleep(args.day_delay)
        first = False
        r = run_day(d, now=now, mode=mode, sink=sink, args=args, mesh_source=args.mesh_source or "archive", allow_missing=True)
        if args.scan and r["ok"] and mode == "final": open(marker, "w").write(dt.datetime.now(UTC).isoformat())
        res.append(r)
        if args.scan and len(res) % 25 == 0:
            log.info("backfill progress %d/%d (events so far: %d)", len(res), len(days), sum(1 for x in res if x.get("event")))
    return res

def healthcheck(args):
    ls = mrms.live_listing("MESH_Max_60min")
    age = (dt.datetime.now(UTC) - ls[-1][0]).total_seconds() / 60 if ls else 1e9
    out = {"newest_mesh_60min": ls[-1][0].isoformat() if ls else None, "age_minutes": round(age, 1), "ok": age <= 30}
    if os.environ.get("DATABASE_URL") and not args.dry_run:
        from . import db
        conn = db.connect()
        try: out["db"] = db.DbSink(conn).freshness()
        finally: conn.close()
    print(json.dumps(out)); return 0 if out["ok"] else 1

def sync_extra(conn, args, start, end):
    """Extra report sources (LSR / CoCoRaHS / ASOS). Never fails the main ingest: errors are reported in the result."""
    if conn is None or args.no_extra: return None
    from . import extra_reports
    try:
        res = extra_reports.sync(conn, start, end)
        log.info("extra reports: %s", json.dumps(res, default=str))
        return res
    except Exception as e:
        try: conn.rollback()
        except Exception: pass
        log.warning("extra reports failed: %s: %s", e.__class__.__name__, e)
        return {"ok": False, "error": f"{e.__class__.__name__}: {e}"[:300]}

def main(argv=None):
    args = parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s", stream=sys.stderr)
    if args.healthcheck: return healthcheck(args)
    if args.scan_only: args.dry_run = True        # never needs a database

    if args.extra_reports:
        from . import db, extra_reports
        now = utcnow(args)
        if args.date_from or args.date:
            d0 = dt.date.fromisoformat(args.date_from or args.date); d1 = dt.date.fromisoformat(args.date_to or args.date or args.date_from)
            start, end = mrms.spc_day_window(d0)[0], min(mrms.spc_day_window(d1)[1], now)
        else:
            start, end = now - dt.timedelta(days=args.extra_days), now
        conn = db.connect()
        try: res = extra_reports.sync(conn, start, end)
        finally: conn.close()
        print(json.dumps({"ok": not res["errors"], "extra_reports": res}, default=str)); return 0 if not res["errors"] else 1

    conn = None
    if args.dry_run:
        from .filesink import FileSink
        sink = FileSink(args.out)
    else:
        from . import db
        conn = db.connect(); sink = db.DbSink(conn)

    stop = {"flag": False}
    signal.signal(signal.SIGTERM, lambda *_: stop.update(flag=True))
    try:
        while True:
            if args.days:
                days = sorted({dt.date.fromisoformat(x.strip()) for x in args.days.split(",") if x.strip()})
                results = backfill(days, sink, args)
            elif args.date or args.date_from:
                d0 = dt.date.fromisoformat(args.date or args.date_from)
                d1 = dt.date.fromisoformat(args.date_to or args.date or args.date_from)
                days = [d0 + dt.timedelta(days=i) for i in range((d1 - d0).days + 1)]
                if args.scan or args.scan_only:
                    from . import scan as scanmod
                    sc = scanmod.scan(d0, d1, workers=args.scan_workers)
                    days = sc["candidates"]
                    log.info("scan: %d of %d days have SPC reports or warnings in the bbox", len(days), (d1 - d0).days + 1)
                    if args.scan_only:
                        print(json.dumps({"ok": True, "range": [str(d0), str(d1)], "total_days": (d1 - d0).days + 1,
                                          "candidate_days": len(days), "candidates": [str(x) for x in days]})); return 0
                results = backfill(days, sink, args)
            else:
                gate_info = None
                if args.gate and not args.no_gate and not args.dry_run:
                    from . import gate
                    now = utcnow(args)
                    gs = gate.GateState(conn)
                    try: state = gs.read()
                    except Exception as e:
                        conn.rollback(); state = {}; log.warning("gate state unavailable (%s); scanning", e.__class__.__name__)
                        state = None
                    if state is not None:
                        d = gate.decide(now, state)
                        gate_info = d
                        if not d["scan"]:
                            gs.write(decision="quiet")
                            log.info("quiet: no qualifying NWS warning or SPC report in the Houston box, no follow-up pending (gate %.1fs); no MRMS download", d["seconds"])
                            # LSRs / CoCoRaHS can arrive late; a cheap extra-source sync still runs on quiet ticks (last 3 days)
                            extra = sync_extra(conn, args, now - dt.timedelta(days=3), now)
                            print(json.dumps({"ok": True, "quiet": True, "gate_seconds": d["seconds"], "extra_reports": extra, "run_at": dt.datetime.now(UTC).isoformat()}, default=str), flush=True)
                            return 0
                        log.info("gate: %s (%.1fs)", d["reason"], d["seconds"])
                        gs.write(follow_until=d["follow_until"], last_qualifying_at=d["last_qualifying_at"], decision=d["reason"][:200])
                results = live_run(sink, args)
                if gate_info and gate_info["sweep"]:
                    now = utcnow(args)
                    prev = mrms.spc_day_of(now) - dt.timedelta(days=1)
                    if not any(r.get("day") == str(prev) for r in results):
                        results.append(run_day(prev, now=now, mode="final", sink=sink, args=args, mesh_source=args.mesh_source or "auto", allow_missing=True))
                    if all(r["ok"] for r in results):
                        gate.GateState(conn).write(sweep_on=now.astimezone(gate.CT).date(), decision="daily sweep done")
                        log.info("daily sweep of %s done", prev)
            extra = None
            if not args.dry_run:
                now2 = utcnow(args)
                if args.days:      # day list: sync the extra report sources one SPC day at a time (small requests)
                    extra = {}
                    for r in results:
                        if r.get("ok") and r.get("event"):
                            d = dt.date.fromisoformat(r["day"]); w0, w1 = mrms.spc_day_window(d)
                            x = sync_extra(conn, args, w0, min(w1, now2))
                            extra[r["day"]] = {k: (v if k == "errors" else v.get("inserted")) for k, v in (x or {}).items() if k != "range" and isinstance(v, dict)}
                elif args.date or args.date_from:
                    d0 = dt.date.fromisoformat(args.date or args.date_from); d1 = dt.date.fromisoformat(args.date_to or args.date or args.date_from)
                    extra = sync_extra(conn, args, mrms.spc_day_window(d0)[0], min(mrms.spc_day_window(d1)[1], now2))
                else:
                    extra = sync_extra(conn, args, now2 - dt.timedelta(days=3), now2)
            ok = all(r["ok"] for r in results)
            if args.scan and len(results) > 40:   # long backfills: keep stdout compact
                results = [r for r in results if r.get("event") or not r["ok"]]
            print(json.dumps({"ok": ok, "run_at": dt.datetime.now(UTC).isoformat(), "results": results, "extra_reports": extra}, default=str), flush=True)
            ping = os.environ.get("HEALTHCHECK_PING_URL")                 # optional dead-man's-switch (healthchecks.io style)
            if ping and ok:
                try: http.get(ping, tries=2, timeout=(5, 10))
                except Exception as e: log.warning("heartbeat ping failed: %s", e.__class__.__name__)
            if not args.loop or args.date or args.date_from: return 0 if ok else 1
            if stop["flag"]: return 0
            active = any(r.get("active") for r in results)
            for _ in range(args.active_interval if active else args.interval):
                if stop["flag"]: return 0
                time.sleep(1)
            if conn is not None and (conn.closed or conn.broken):      # reconnect after a dropped connection
                from . import db
                try: conn.close()
                except Exception: pass
                try: conn = db.connect(); sink = db.DbSink(conn)
                except Exception as e: log.error("DB reconnect failed: %s", e.__class__.__name__)
    finally:
        if conn is not None and not conn.closed: conn.close()

if __name__ == "__main__":
    sys.exit(main())
