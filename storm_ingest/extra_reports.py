"""Extra meteorological report sources for the staff map and property history.

  LSR       NWS Local Storm Reports via the Iowa Environmental Mesonet (hail, thunderstorm wind gusts / wind damage)
  CoCoRaHS  volunteer hail reports (CoCoRaHS public CSV export)
  ASOS      measured peak gusts >= 50 mph at ASOS/AWOS stations (IEM ASOS archive), kept only on storm-event days

  mPING is NOT included: the NSSL mPING API requires approved access credentials (HTTP 401 without them).

Rows go into the existing storm.hail_reports / storm.wind_reports tables with a `source` label, so the live staff map
(public.storm_event_layers) shows them without a frontend deploy. A report is attached to the storm event of its SPC day
(12Z-12Z); reports on days without a storm event are not stored.

Dedupe (many LSRs are the same observation SPC published):
  * hail: same size (within 0.01 in), within 1 km and 15 min of a report already kept -> duplicate
  * wind: within 1 km and 15 min, and same speed (within 1 mph), or both damage-only (no speed) -> duplicate
  * priority SPC > LSR > CoCoRaHS / ASOS; duplicates among the new sources keep the first one
  * an existing non-SPC row that a later-arriving SPC report duplicates is removed (SPC wins)
Idempotent: non-SPC rows are keyed by (source, source_id). Writes are small batches. No personal data is stored
(LSR 'reporter' is a category such as 'Trained Spotter'; CoCoRaHS station names are place names).
"""
import csv, datetime as dt, hashlib, io, logging, math
from . import config, http
from .mrms import spc_day_of, spc_day_window, UTC

log = logging.getLogger("storm.extra")

IEM = config.IEM_BASE
COCORAHS = "https://data.cocorahs.org/cocorahs/export/exportreports.aspx"
LSR_HAIL_TYPES = {"HAIL"}
LSR_WIND_TYPES = {"TSTM WND GST", "TSTM WND DMG"}
MIN_HAIL_IN = 0.75
MIN_GUST_MPH = 50
DUP_KM = 1.0
DUP_MIN = 15
PRIORITY = {"SPC": 0, "LSR": 1, "CoCoRaHS": 2, "ASOS": 2}
BATCH = 200

def _in_box(lat, lon):
    return config.LAT0 <= lat <= config.LAT1 and config.LON0 <= lon <= config.LON1

def _f(x):
    try: return float(str(x).strip())
    except (TypeError, ValueError): return None

def _km(lat1, lon1, lat2, lon2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 2 * 6371.0 * math.asin(math.sqrt(a))

def _clean(s, n=500):
    s = (s or "").strip()
    return s[:n] if s and s not in ("&&", "None") else None

# ------------------------------------------------------------------ fetchers
def fetch_lsr(start, end):
    """Returns (hail, wind) lists of normalized dicts for LSR valid times in [start, end)."""
    q = "&".join(f"state={s}" for s in ("TX", "LA"))
    url = (f"{IEM}/cgi-bin/request/gis/lsr.py?sts={start:%Y-%m-%dT%H:%MZ}&ets={end:%Y-%m-%dT%H:%MZ}&{q}&fmt=csv")
    r = http.get(url, timeout=(10, 180))
    hail, wind = [], []
    for row in csv.DictReader(io.StringIO(r.text)):
        try:
            lat, lon = float(row["LAT"]), float(row["LON"])
            t = dt.datetime.strptime(row["VALID"], "%Y%m%d%H%M").replace(tzinfo=UTC)
        except (KeyError, ValueError):
            continue
        if not (start <= t < end) or not _in_box(lat, lon):
            continue
        typ = row["TYPETEXT"].strip().upper()
        mag = _f(row["MAG"])
        base = {"time": t, "lat": lat, "lon": lon, "location": _clean(row["CITY"], 120), "county": _clean(row["COUNTY"], 60),
                "state": row["STATE"].strip(), "reporter": _clean(row["SOURCE"], 60), "source": "LSR", "source_url": url}
        key = f"{row['VALID']}|{lat:.2f}|{lon:.2f}|{typ}|{row['MAG'].strip()}|{row.get('WFO','').strip()}"
        base["source_id"] = hashlib.sha1(key.encode()).hexdigest()[:20]
        if typ in LSR_HAIL_TYPES:
            if mag is None or mag < MIN_HAIL_IN: continue
            hail.append({**base, "size_in": round(mag, 2), "remarks": _clean(row["REMARK"])})
        elif typ in LSR_WIND_TYPES:
            dmg = typ == "TSTM WND DMG"
            if not dmg and mag is None: continue
            rem = _clean(row["REMARK"])
            if dmg: rem = "Thunderstorm wind damage report" + (f": {rem}" if rem else "")
            wind.append({**base, "speed_mph": None if (dmg and mag is None) else int(round(mag)), "remarks": rem})
    return hail, wind

def fetch_cocorahs(start, end):
    """CoCoRaHS hail reports with valid time in [start, end). Times requested in GMT (UTC)."""
    out = []
    d0 = (start - dt.timedelta(days=1)).date(); d1 = end.date()
    for st in ("TX", "LA"):
        url = (f"{COCORAHS}?ReportType=Hail&dtf=1&Format=CSV&State={st}&ReportDateType=reportdate"
               f"&StartDate={d0:%m/%d/%Y}&EndDate={d1:%m/%d/%Y}&TimesInGMT=True")
        r = http.get(url, timeout=(10, 180))
        for row in csv.DictReader(io.StringIO(r.text)):
            row = {(k or "").strip(): (v or "").strip() for k, v in row.items()}
            lat, lon, size = _f(row.get("Latitude")), _f(row.get("Longitude")), _f(row.get("LargestSize"))
            if lat is None or lon is None or size is None or size < MIN_HAIL_IN or not _in_box(lat, lon):
                continue
            try:
                t = dt.datetime.strptime(f"{row['ObservationDate']} {row['ObservationTime']}", "%Y-%m-%d %I:%M %p").replace(tzinfo=UTC)
            except (KeyError, ValueError):
                continue
            if not (start <= t < end): continue
            bits = ["CoCoRaHS volunteer hail report"]
            if _f(row.get("AverageSize")) is not None: bits.append(f"average size {_f(row['AverageSize']):.2f} in")
            if row.get("DurationMinutes"): bits.append(f"duration {row['DurationMinutes']} min")
            out.append({"time": t, "lat": lat, "lon": lon, "size_in": round(size, 2), "location": _clean(row.get("StationName"), 120),
                        "county": None, "state": st, "reporter": "CoCoRaHS observer", "source": "CoCoRaHS",
                        "source_id": f"{row.get('StationNumber')}|{t:%Y%m%d%H%M}", "remarks": "; ".join(bits), "source_url": url})
    return out

_stations = None
def asos_stations():
    global _stations
    if _stations is None:
        sids = []
        for net in ("TX_ASOS", "LA_ASOS"):
            for f in http.get(f"{IEM}/geojson/network.py?network={net}").json().get("features", []):
                lon, lat = f["geometry"]["coordinates"][:2]
                p = f["properties"]
                if _in_box(lat, lon) and not p.get("archive_end"):
                    sids.append(p["sid"])
        _stations = sorted(set(sids))
    return _stations

def fetch_asos(start, end):
    """Measured gusts >= MIN_GUST_MPH: one row per station per SPC day (the day's maximum gust, at the time it was recorded)."""
    sids = asos_stations()
    q = "&".join("station=" + s for s in sids)
    d1 = end.date() + dt.timedelta(days=1)
    url = (f"{IEM}/cgi-bin/request/asos.py?{q}&data=gust_mph&data=peak_wind_gust_mph&data=peak_wind_time"
           f"&year1={start.year}&month1={start.month}&day1={start.day}&year2={d1.year}&month2={d1.month}&day2={d1.day}"
           "&tz=UTC&format=onlycomma&latlon=yes&missing=M&trace=T&report_type=3&report_type=4")
    r = http.get(url, timeout=(10, 300))
    best = {}
    for row in csv.DictReader(io.StringIO(r.text)):
        lat, lon = _f(row["lat"]), _f(row["lon"])
        if lat is None or not _in_box(lat, lon): continue
        try: t = dt.datetime.strptime(row["valid"], "%Y-%m-%d %H:%M").replace(tzinfo=UTC)
        except ValueError: continue
        if not (start <= t < end): continue
        g, pk = _f(row.get("gust_mph")), _f(row.get("peak_wind_gust_mph"))
        cand = []
        if g is not None: cand.append((g, t, "gust"))
        if pk is not None:
            pt = t
            try:
                pt = dt.datetime.strptime(row["peak_wind_time"], "%Y-%m-%d %H:%M").replace(tzinfo=UTC)
                if abs((pt - t).total_seconds()) > 6 * 3600: pt = t
            except (KeyError, ValueError):
                pass
            cand.append((pk, pt, "peak wind"))
        for val, when, kind in cand:
            if val < MIN_GUST_MPH or not (start <= when < end): continue
            k = (row["station"], spc_day_of(when))
            if k not in best or val > best[k]["speed_mph"]:
                best[k] = {"time": when, "lat": lat, "lon": lon, "speed_mph": int(round(val)), "location": f"{row['station']} station",
                           "county": None, "state": None, "reporter": "ASOS/AWOS station", "source": "ASOS",
                           "source_id": f"{row['station']}|{k[1]}",
                           "remarks": f"Measured {kind} {int(round(val))} mph at {row['station']} (ASOS/AWOS)", "source_url": url.split("?")[0]}
    return list(best.values())

# ------------------------------------------------------------------ dedupe + write
def _same_hail(a, b):
    return (abs(a["size_in"] - b["size_in"]) < 0.011 and abs((a["time"] - b["time"]).total_seconds()) <= DUP_MIN * 60
            and _km(a["lat"], a["lon"], b["lat"], b["lon"]) <= DUP_KM)

def _same_wind(a, b):
    if abs((a["time"] - b["time"]).total_seconds()) > DUP_MIN * 60: return False
    if _km(a["lat"], a["lon"], b["lat"], b["lon"]) > DUP_KM: return False
    sa, sb = a["speed_mph"], b["speed_mph"]
    if sa is None and sb is None: return True
    if sa is None or sb is None: return False
    return abs(sa - sb) <= 1

def _load_existing(cur, table, start, end):
    mag = "size_in" if table == "hail_reports" else "speed_mph"
    cur.execute(f"""select id, reported_at, {mag}, ST_Y(geom), ST_X(geom), source, source_id, event_id
                    from storm.{table} where reported_at >= %s and reported_at < %s""",
                (start - dt.timedelta(minutes=DUP_MIN), end + dt.timedelta(minutes=DUP_MIN)))
    out = []
    for rid, t, m, lat, lon, src, sid, ev in cur.fetchall():
        d = {"id": rid, "time": t, "lat": lat, "lon": lon, "source": src, "source_id": sid, "event_id": ev}
        d["size_in" if table == "hail_reports" else "speed_mph"] = float(m) if (m is not None and table == "hail_reports") else m
        out.append(d)
    return out

def _events_by_day(cur):
    cur.execute("select event_date, id from storm.storm_events where source = %s", (config.SOURCE_LABEL,))
    return dict(cur.fetchall())

def _sync_table(conn, table, new, start, end, dry):
    same = _same_hail if table == "hail_reports" else _same_wind
    st = {"fetched": len(new), "inserted": 0, "updated": 0, "dup_of_spc": 0, "dup_other": 0, "no_event": 0, "removed_dup": 0, "unchanged": 0}
    with conn.transaction():
        cur = conn.cursor()
        cur.execute("set local search_path = storm, extensions, public")
        cur.execute("select pg_advisory_xact_lock(hashtext('storm_ingest'))")
        events = _events_by_day(cur)
        existing = _load_existing(cur, table, start, end)
        by_key = {(e["source"], e["source_id"]): e for e in existing if e["source_id"]}
        spc = [e for e in existing if e["source"] == "SPC"]
        kept_new = []          # new-source rows kept in this pass (existing or to insert)
        inserts, updates, deletes = [], [], []
        # existing non-SPC rows that an SPC report now duplicates -> remove
        for e in existing:
            if e["source"] != "SPC" and any(same(e, s) for s in spc):
                deletes.append(e["id"]); st["removed_dup"] += 1
        deleted = set(deletes)
        others = [e for e in existing if e["source"] != "SPC" and e["id"] not in deleted]
        seen_keys = set()
        for n in sorted(new, key=lambda x: (PRIORITY.get(x["source"], 9), x["time"])):
            k = (n["source"], n["source_id"])
            if k in seen_keys: continue
            seen_keys.add(k)
            day = spc_day_of(n["time"])
            ev = events.get(day)
            if ev is None:
                st["no_event"] += 1; continue
            if any(same(n, s) for s in spc):
                st["dup_of_spc"] += 1
                if k in by_key and by_key[k]["id"] not in deleted: deletes.append(by_key[k]["id"])
                continue
            ex = by_key.get(k)
            if ex is not None and ex["id"] in deleted: ex = None
            dup = [o for o in others if (o["source"], o["source_id"]) != k and same(n, o)]
            dup += [o for o in kept_new if (o["source"], o["source_id"]) != k and same(n, o)]
            if dup:
                # keep the higher priority (or already stored) one
                if ex is None and all(PRIORITY.get(o["source"], 9) <= PRIORITY.get(n["source"], 9) for o in dup):
                    st["dup_other"] += 1; continue
                if ex is None:
                    for o in dup:
                        if o.get("id"): deletes.append(o["id"]); others.remove(o)
                        elif o in kept_new:
                            kept_new.remove(o)
                            if o in inserts: inserts.remove(o)
            if ex is not None:
                kept_new.append({**n, "id": ex["id"]})
                updates.append((ex["id"], ev, n)); continue
            kept_new.append(n); inserts.append({**n, "event_id": ev})
        st["inserted"] = len(inserts)
        if dry:
            st["would_update_check"] = len(updates); st["would_delete"] = len(set(deletes))
            raise _DryRun(st)
        for i in range(0, len(deletes), BATCH):
            cur.execute(f"delete from storm.{table} where id = any(%s) and source <> 'SPC'", (list(set(deletes[i:i + BATCH])),))
        mag = "size_in" if table == "hail_reports" else "speed_mph"
        for n in inserts:                       # CoCoRaHS / ASOS carry no county: use the county of the nearest parcel (county name only)
            if n["county"] is None:
                try:
                    cur.execute("savepoint county_lookup")
                    cur.execute("select storm.nearest_county(%s, %s)", (n["lon"], n["lat"]))
                    row = cur.fetchone(); n["county"] = row[0] if row else None
                    cur.execute("release savepoint county_lookup")
                except Exception:
                    cur.execute("rollback to savepoint county_lookup")
            if n["state"] is None: n["state"] = "TX"
        for i in range(0, len(inserts), BATCH):
            for n in inserts[i:i + BATCH]:
                cur.execute(f"""insert into storm.{table} (event_id, reported_at, {mag}, location, county, state, geom, remarks, source_url, source, source_id, reporter)
                               values (%s,%s,%s,%s,%s,%s, ST_SetSRID(ST_MakePoint(%s,%s),4326), %s,%s,%s,%s,%s)
                               on conflict do nothing""",
                            (n["event_id"], n["time"], n[mag], n["location"], n["county"], n["state"], n["lon"], n["lat"],
                             n["remarks"], n["source_url"], n["source"], n["source_id"], n["reporter"]))
        for rid, ev, n in updates:
            cur.execute(f"""update storm.{table} set event_id=%s, reported_at=%s, {mag}=%s, location=%s, county=%s, state=%s,
                             geom=ST_SetSRID(ST_MakePoint(%s,%s),4326), remarks=%s, reporter=%s
                           where id=%s and (event_id, reported_at, {mag}, location, remarks, reporter) is distinct from (%s, %s, %s, %s, %s, %s)""",
                        (ev, n["time"], n[mag], n["location"], n["county"], n["state"], n["lon"], n["lat"], n["remarks"], n["reporter"],
                         rid, ev, n["time"], n[mag], n["location"], n["remarks"], n["reporter"]))
            if cur.rowcount: st["updated"] += 1
            else: st["unchanged"] += 1
        touched = {n["event_id"] for n in inserts} | {ev for _, ev, _ in updates}
        if touched and (inserts or st["updated"] or deletes):
            cur.execute("update storm.storm_events set updated_at = now() where id = any(%s)", (list(touched),))
    return st

class _DryRun(Exception):
    def __init__(self, st): self.st = st

def sync(conn, start, end, *, sources=("LSR", "CoCoRaHS", "ASOS"), dry=False):
    """Fetch extra sources for [start, end) and sync them into hail_reports / wind_reports. Returns stats."""
    hail, wind, errors = [], [], {}
    if "LSR" in sources:
        try:
            h, w = fetch_lsr(start, end); hail += h; wind += w
        except Exception as e:
            errors["LSR"] = f"{e.__class__.__name__}: {e}"[:200]
    if "CoCoRaHS" in sources:
        try: hail += fetch_cocorahs(start, end)
        except Exception as e: errors["CoCoRaHS"] = f"{e.__class__.__name__}: {e}"[:200]
    if "ASOS" in sources:
        try: wind += fetch_asos(start, end)
        except Exception as e: errors["ASOS"] = f"{e.__class__.__name__}: {e}"[:200]
    out = {"range": [start.isoformat(), end.isoformat()], "errors": errors}
    for table, rows in (("hail_reports", hail), ("wind_reports", wind)):
        try:
            out[table] = _sync_table(conn, table, rows, start, end, dry)
        except _DryRun as d:
            out[table] = {**d.st, "dry_run": True}
    return out
