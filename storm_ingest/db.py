"""PostGIS sink. All writes are idempotent upserts inside one transaction per SPC day.
The connection string is read ONLY from the DATABASE_URL environment variable and is never logged."""
import json, logging, os
import psycopg
from shapely.geometry import mapping
from . import config

log = logging.getLogger("storm.db")

def connect():
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise SystemExit("DATABASE_URL is not set (export it, or use --dry-run)")
    # prepare_threshold=None: safe behind Supabase's transaction pooler (pgbouncer, port 6543)
    return psycopg.connect(url, autocommit=False, prepare_threshold=None, connect_timeout=15)

GEOJSON_MULTI = "ST_Multi(ST_SetSRID(ST_GeomFromGeoJSON(%s), 4326))"

class DbSink:
    def __init__(self, conn): self.conn = conn

    # ---- reads used by the orchestrator
    def event_status(self, day):
        with self.conn.cursor() as cur:
            cur.execute("select status from storm.storm_events where event_date=%s and source=%s", (day, config.SOURCE_LABEL))
            row = cur.fetchone()
        self.conn.rollback()
        return row[0] if row else None

    # ---- the write
    def write(self, r):
        st = {"event": None, "swaths_changed": 0, "hail_reports_new": 0, "hail_reports_changed": 0, "wind_reports_new": 0,
              "wind_reports_changed": 0, "warnings_new": 0, "warnings_changed": 0, "hits_new": 0, "hits_bumped": 0}
        with self.conn.transaction():
            cur = self.conn.cursor()
            cur.execute("set local search_path = storm, extensions, public")        # PostGIS lives in 'extensions' on Supabase
            cur.execute("select pg_advisory_xact_lock(hashtext('storm_ingest'))")      # serialize overlapping workers
            cur.execute("select id, status from storm.storm_events where event_date=%s and source=%s", (r.day, config.SOURCE_LABEL))
            ex = cur.fetchone()
            if ex and ex[1] == "final" and not r.final:
                log.info("event %s already final; skipping provisional update", r.day); st["event"] = "skipped_final"; return st
            status = "final" if r.final else "open"
            cur.execute("""
              insert into storm.storm_events as e (event_date, source, start_time, end_time, bbox, max_size_in, max_spc_hail_in, max_wind_mph, status)
              values (%s,%s,%s,%s, ST_MakeEnvelope(%s,%s,%s,%s,4326), %s,%s,%s,%s)
              on conflict (event_date, source) do update set
                end_time=excluded.end_time, bbox=excluded.bbox, max_size_in=excluded.max_size_in,
                max_spc_hail_in=excluded.max_spc_hail_in, max_wind_mph=excluded.max_wind_mph,
                status = case when e.status='final' then 'final' else excluded.status end, updated_at=now()
              where (e.max_size_in, e.max_spc_hail_in, e.max_wind_mph, e.status, e.end_time)
                    is distinct from (excluded.max_size_in, excluded.max_spc_hail_in, excluded.max_wind_mph,
                                      case when e.status='final' then 'final' else excluded.status end, excluded.end_time)
                    or not ST_OrderingEquals(e.bbox, excluded.bbox)       -- service-area change: refresh the stored bbox too
              returning id, (xmax = 0)""",
              (r.day, config.SOURCE_LABEL, r.start, r.end, *config.BBOX, r.max_mesh_in, r.max_spc_hail_in, r.max_wind_mph, status))
            row = cur.fetchone()
            if row: event_id, st["event"] = row[0], ("created" if row[1] else "updated")
            else:   event_id, st["event"] = ex[0], "unchanged"

            for thr, geom in r.bands:
                cur.execute(f"""
                  insert into storm.hail_swaths as s (event_id, min_size_in, geom, source_product, valid_time)
                  values (%s,%s,{GEOJSON_MULTI},%s,%s)
                  on conflict (event_id, min_size_in) do update set
                    geom=excluded.geom, source_product=excluded.source_product, valid_time=excluded.valid_time, generated_at=now()
                  where not ST_OrderingEquals(s.geom, excluded.geom) or s.valid_time is distinct from excluded.valid_time
                        or s.source_product is distinct from excluded.source_product
                  returning 1""", (event_id, thr, json.dumps(mapping(geom)), r.mesh.product, r.mesh.grid.valid))
                st["swaths_changed"] += cur.rowcount

            seen = set()
            for h in r.hail:
                k = (h["time"], h["lon"], h["lat"], h["size_in"])
                if k in seen: continue
                seen.add(k)
                cur.execute("""
                  insert into storm.hail_reports as t (event_id, reported_at, size_in, location, county, state, geom, remarks, source_url)
                  values (%s,%s,%s,%s,%s,%s, ST_SetSRID(ST_MakePoint(%s,%s),4326), %s,%s)
                  on conflict (reported_at, geom, size_in) do update set event_id=excluded.event_id, location=excluded.location,
                    county=excluded.county, state=excluded.state, remarks=excluded.remarks, source_url=excluded.source_url,
                    source='SPC', source_id=null
                  where (t.event_id, t.location, t.county, t.state, t.remarks) is distinct from
                        (excluded.event_id, excluded.location, excluded.county, excluded.state, excluded.remarks)
                  returning (xmax = 0)""", (event_id, h["time"], h["size_in"], h["location"], h["county"], h["state"], h["lon"], h["lat"], h["remarks"], h["source_url"]))
                row = cur.fetchone()
                if row: st["hail_reports_new" if row[0] else "hail_reports_changed"] += 1

            seen = set()
            for w in r.wind:
                k = (w["time"], w["lon"], w["lat"], w["speed_mph"])
                if k in seen: continue
                seen.add(k)
                cur.execute("""
                  insert into storm.wind_reports as t (event_id, reported_at, speed_mph, location, county, state, geom, remarks, source_url)
                  values (%s,%s,%s,%s,%s,%s, ST_SetSRID(ST_MakePoint(%s,%s),4326), %s,%s)
                  on conflict (reported_at, geom, speed_mph) do update set event_id=excluded.event_id, location=excluded.location,
                    county=excluded.county, state=excluded.state, remarks=excluded.remarks, source_url=excluded.source_url,
                    source='SPC', source_id=null
                  where (t.event_id, t.location, t.county, t.state, t.remarks) is distinct from
                        (excluded.event_id, excluded.location, excluded.county, excluded.state, excluded.remarks)
                  returning (xmax = 0)""", (event_id, w["time"], w["speed_mph"], w["location"], w["county"], w["state"], w["lon"], w["lat"], w["remarks"], w["source_url"]))
                row = cur.fetchone()
                if row: st["wind_reports_new" if row[0] else "wind_reports_changed"] += 1

            for w in r.warns:
                cur.execute(f"""
                  insert into storm.warnings as t (event_id, wfo, vtec_event_id, product_id, warning_type, significance, issued_at, expires_at,
                                                   max_wind_mph, max_hail_in, tornado_tag, geom)
                  values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,{GEOJSON_MULTI})
                  on conflict (product_id) do update set event_id=excluded.event_id, expires_at=excluded.expires_at,
                    max_wind_mph=excluded.max_wind_mph, max_hail_in=excluded.max_hail_in, tornado_tag=excluded.tornado_tag, geom=excluded.geom
                  where (t.event_id, t.expires_at, t.max_wind_mph, t.max_hail_in, t.tornado_tag) is distinct from
                        (excluded.event_id, excluded.expires_at, excluded.max_wind_mph, excluded.max_hail_in, excluded.tornado_tag)
                        or not ST_OrderingEquals(t.geom, excluded.geom)
                  returning (xmax = 0)""",
                  (event_id, w["wfo"], w["vtec_event_id"], w["product_id"], w["warning_type"], w["significance"], w["issued_at"], w["expires_at"],
                   w["max_wind_mph"], w["max_hail_in"], w["tornado_tag"], json.dumps(mapping(w["geometry"]))))
                row = cur.fetchone()
                if row: st["warnings_new" if row[0] else "warnings_changed"] += 1

            # customers inside the event's swaths (biggest containing band). notified_at is never touched here.
            cur.execute("""
              insert into storm.customer_storm_hits as h (customer_location_id, event_id, swath_id, max_size_in)
              select distinct on (c.id) c.id, s.event_id, s.id, s.min_size_in
              from storm.customer_locations c
              join storm.hail_swaths s on ST_Contains(s.geom, c.geom)
              where s.event_id = %s and c.geom is not null
              order by c.id, s.min_size_in desc
              on conflict (customer_location_id, event_id) do update set swath_id=excluded.swath_id, max_size_in=excluded.max_size_in
              where excluded.max_size_in > h.max_size_in
              returning (xmax = 0)""", (event_id,))
            for (ins,) in cur.fetchall(): st["hits_new" if ins else "hits_bumped"] += 1

            if st["event"] == "unchanged" and (st["swaths_changed"] or st["warnings_new"] or st["warnings_changed"] or st["hail_reports_new"]
                                               or st["hail_reports_changed"] or st["wind_reports_new"] or st["wind_reports_changed"]):
                cur.execute("update storm.storm_events set updated_at=now() where id=%s", (event_id,))
        st["event_id"] = str(event_id)
        return st

    def freshness(self):
        with self.conn.cursor() as cur:
            cur.execute("select max(updated_at), count(*) filter (where status='open') from storm.storm_events")
            row = cur.fetchone()
        self.conn.rollback()
        return {"latest_event_update": row[0].isoformat() if row[0] else None, "open_events": row[1]}
