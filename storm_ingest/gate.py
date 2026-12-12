"""Cheap "should we scan?" gate for scheduled live runs (Tyler: we only log major storms).

Before any MRMS download, look at free sources for the service-area box:
  * NWS Severe Thunderstorm / Tornado warnings for Texas from api.weather.gov (active now, or sent in the last ~6 h)
    whose polygon (or, for zone-based alerts, whose area) touches the box;
  * SPC storm reports for today's and yesterday's SPC day inside the box: hail >= 0.75" or wind >= 58 mph.
If something qualifies, the normal scan runs and keeps running on every tick until ~3 h after the last qualifying
warning (its end) or report, so the final MESH is caught. That state lives in storm.ingest_gate (one row), not in the
Actions cache. Once a day, from ~6 AM Central, the previous SPC day gets a full sweep regardless. Otherwise: "quiet".
Only counts are logged; never customer data."""
import datetime as dt, logging, time
from shapely.geometry import shape, box
from . import config, http, spc

log = logging.getLogger("storm.gate")
UTC = dt.timezone.utc
CT = __import__("zoneinfo").ZoneInfo("America/Chicago")
RECENT_H = 6
FOLLOW_H = 3
SWEEP_HOUR_CT = 6
NWS_ALERTS = "https://api.weather.gov/alerts"
EVENTS = ("Severe Thunderstorm Warning", "Tornado Warning")
BOX = box(config.LON0, config.LAT0, config.LON1, config.LAT1)

def _ts(s):
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00")) if s else None

def nws_warnings(now):
    """Qualifying SV/TO warnings touching the box that are active now or were sent in the last RECENT_H hours.
    Returns (count, latest_end_time or None)."""
    import requests
    hdr = {"User-Agent": config.USER_AGENT, "Accept": "application/geo+json"}
    feats = {}
    urls = [f"{NWS_ALERTS}/active?area=TX",
            f"{NWS_ALERTS}?area=TX&event=Severe%20Thunderstorm%20Warning,Tornado%20Warning&start={(now - dt.timedelta(hours=RECENT_H)):%Y-%m-%dT%H:%M:%SZ}&end={now:%Y-%m-%dT%H:%M:%SZ}"]
    for u in urls:
        r = requests.get(u, headers=hdr, timeout=30); r.raise_for_status()
        for f in r.json().get("features", []):
            p = f["properties"]
            if p.get("event") in EVENTS:
                feats[p.get("id") or f.get("id")] = f
    n, latest = 0, None
    for f in feats.values():
        p = f["properties"]
        g = f.get("geometry")
        if g:
            if not shape(g).intersects(BOX): continue
        else:
            continue   # SV/TO warnings are storm-based polygons; an alert without geometry cannot be placed in the box
        sent = _ts(p.get("sent")); end = _ts(p.get("ends")) or _ts(p.get("expires")) or sent
        active = end is not None and end >= now
        recent = sent is not None and sent >= now - dt.timedelta(hours=RECENT_H)
        if not (active or recent): continue
        n += 1
        t = min(end, now) if end else sent
        latest = t if latest is None or t > latest else latest
    return n, latest

def spc_reports(now):
    """Qualifying SPC reports (hail >= 0.75in or wind >= 58 mph, or wind damage-only) in the box for today and yesterday (SPC days).
    Returns (count, latest_report_time or None)."""
    from .mrms import spc_day_of
    cur = spc_day_of(now)
    n, latest = 0, None
    for day in (cur - dt.timedelta(days=1), cur):
        hail, _ = spc.reports(day, "hail")
        wind, _ = spc.reports(day, "wind")
        for h in hail:
            if h["size_in"] >= 0.75 and h["time"] >= now - dt.timedelta(hours=RECENT_H): n += 1; latest = h["time"] if latest is None or h["time"] > latest else latest
        for w in wind:
            if w["speed_mph"] is not None and w["speed_mph"] >= 58 and w["time"] >= now - dt.timedelta(hours=RECENT_H): n += 1; latest = w["time"] if latest is None or w["time"] > latest else latest
    return n, latest

class GateState:
    """One row in storm.ingest_gate, read and written by the storm_ingest role."""
    def __init__(self, conn): self.conn = conn
    def read(self):
        with self.conn.cursor() as cur:
            cur.execute("select follow_until, last_daily_sweep_on from storm.ingest_gate where id = 1")
            row = cur.fetchone()
        self.conn.rollback()
        return {"follow_until": row[0] if row else None, "last_sweep": row[1] if row else None}
    def write(self, *, follow_until=None, last_qualifying_at=None, decision=None, sweep_on=None):
        with self.conn.transaction():
            cur = self.conn.cursor()
            cur.execute("""insert into storm.ingest_gate as g (id, follow_until, last_qualifying_at, last_decision, last_daily_sweep_on, updated_at)
                           values (1, %s, %s, %s, %s, now())
                           on conflict (id) do update set
                             follow_until = coalesce(excluded.follow_until, g.follow_until),
                             last_qualifying_at = coalesce(excluded.last_qualifying_at, g.last_qualifying_at),
                             last_decision = excluded.last_decision,
                             last_daily_sweep_on = coalesce(excluded.last_daily_sweep_on, g.last_daily_sweep_on),
                             updated_at = now()""", (follow_until, last_qualifying_at, decision, sweep_on))

def decide(now, state):
    """Returns dict(scan: bool, reason: str, sweep: bool, follow_until, last_qualifying_at, seconds)."""
    t0 = time.monotonic()
    errs = []
    try: nw, w_latest = nws_warnings(now)
    except Exception as e: nw, w_latest = 0, None; errs.append("nws:" + e.__class__.__name__)
    try: ns, s_latest = spc_reports(now)
    except Exception as e: ns, s_latest = 0, None; errs.append("spc:" + e.__class__.__name__)
    latest = max([t for t in (w_latest, s_latest) if t is not None], default=None)
    ct = now.astimezone(CT)
    sweep_due = ct.hour >= SWEEP_HOUR_CT and (state.get("last_sweep") is None or state.get("last_sweep") < ct.date())
    fu = state.get("follow_until")
    out = {"nws": nw, "spc": ns, "sweep": sweep_due, "follow_until": None, "last_qualifying_at": latest, "errors": errs}
    if errs:
        out.update(scan=True, reason="gate source unavailable (" + ",".join(errs) + "); scanning to be safe")
    elif nw or ns:
        new_fu = max(now, latest or now) + dt.timedelta(hours=FOLLOW_H)
        out.update(scan=True, reason=f"qualifying activity: {nw} NWS warning(s), {ns} SPC report(s)", follow_until=max(new_fu, fu) if fu else new_fu)
    elif fu and now < fu:
        out.update(scan=True, reason=f"follow-up until {fu.astimezone(CT):%H:%M} CT")
    elif sweep_due:
        out.update(scan=True, reason="daily sweep of the previous day")
    else:
        out.update(scan=False, reason="quiet")
    out["seconds"] = round(time.monotonic() - t0, 1)
    return out
