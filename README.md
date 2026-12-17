# Storm ingestion worker (MRMS MESH + SPC + NWS -> Supabase/PostGIS `storm` schema)

Keeps the `storm` schema from `../hail-swaths/schema.sql` up to date for the greater-Houston service area. It is the productionised version of the
prototype in `../hail-swaths`. **It never sends notifications**: it only writes `storm.customer_storm_hits` rows with `notified_at = null`.

## What one run does
1. **Live run** (default, no arguments), for the SPC day in progress (12Z to 12Z = 7 AM to 7 AM CST):
   * builds a provisional swath grid = max of the hourly `MESH_Max_60min` grids that tile 12Z..now (+ the newest file) from `https://mrms.ncep.noaa.gov/2D/MESH_Max_60min/`
     (hourly grids are cached on disk; a warm run decodes only ~2 grids),
   * pulls that day's SPC filtered hail + wind reports, and the NWS severe-thunderstorm / tornado warning polygons for the day (Iowa Mesonet VTEC archive, tags from its CSV),
   * **creates an event only if** the bbox has MESH >= 0.75" (>= `MIN_EVENT_CELLS` cells, default 1) **or** an SPC hail report >= 0.75" **or** any SPC wind report (all SPC filtered wind reports are severe: >= 58 mph or damage),
   * upserts `storm_events`, `hail_swaths`, `hail_reports`, `wind_reports`, `warnings`, then
   * inserts/bumps `customer_storm_hits` for every geocoded `customer_locations` point inside a swath (`ST_Contains`, biggest band wins; `notified_at` and `detected_at` are never touched on existing rows).
   * During the first 6 h after 12Z it also **finalizes yesterday**: replaces the provisional swaths with the exact 24 h `MESH_Max_1440min` grid (12:00Z file) and sets `status='final'`. A final event is never downgraded by a later provisional run.
2. **Backfill** (`--date` or `--from/--to`): exact 24 h grid from the Iowa State archive, polite (2 s between archive requests, `Retry-After`-aware exponential backoff on 429/5xx, 6 tries).
   `--scan` = **scan first**: only days with an SPC hail/wind report in the bbox or an SV/TO warning touching it are downloaded/processed; resumable (`cache/scan`, `cache/done`).
3. **Dry run** (`--dry-run [--out DIR]`): same pipeline, writes GeoJSON/JSON into `DIR/<date>/` and never needs a database.

## Run it
```bash
cd /workspace/storm-chasing/ingest
python3 -m venv venv && ./venv/bin/pip install -r requirements.txt      # pins that were tested: requirements.lock
export DATABASE_URL='postgresql://...'                                   # ONLY from the environment; never in code/git/args
./venv/bin/python -m storm_ingest                                        # one live run
./venv/bin/python -m storm_ingest --date 2024-03-15                      # backfill one SPC day
./venv/bin/python -m storm_ingest --scan --from 2021-01-01 --to 2026-12-11   # multi-year backfill, scan-first
./venv/bin/python -m storm_ingest --scan-only --from 2021-01-01 --to 2026-12-11   # just list candidate days
./venv/bin/python -m storm_ingest --dry-run --out dry-run-output         # GeoJSON only
./venv/bin/python -m storm_ingest --loop                                 # always-on mode (10 min; 3 min while hail fell in the last hour)
./venv/bin/python -m storm_ingest --healthcheck                          # exit 1 if NCEP's newest MESH file is >30 min old
```
Each run prints one JSON summary on stdout (per day: ok, event, counts of rows created/changed, hits, errors); logs go to stderr. Exit code 1 if any day failed.

### Environment variables
| Variable | Required | Meaning |
|---|---|---|
| `DATABASE_URL` | yes (not for `--dry-run`) | Postgres connection string of the Supabase project (use a role that can write schema `storm`; the transaction pooler on port 6543 works - prepared statements are disabled). Store it only in the host's secret store. |
| `STORM_BBOX` | no | `lon0,lat0,lon1,lat1`, default `-97.05,28.3,-93.7,31.25` |
| `STORM_WFOS` | no | NWS offices to read warnings from, default `HGX,EWX,LCH` |
| `MIN_EVENT_CELLS` | no | MESH cells >= 0.75" needed to open an event (default 1; raise to 4 to ignore single-pixel radar blips) |
| `STORM_CACHE_DIR` | no | decoded-grid / scan cache (default `./cache`, safe to delete) |
| `STORM_USER_AGENT` | no | contact string sent to NOAA / Iowa servers |
| `ARCHIVE_MIN_INTERVAL` | no | seconds between Iowa archive requests (default 2) |
| `HEALTHCHECK_PING_URL` | no | dead-man's-switch URL pinged after every fully successful run |
| `MRMS_LIVE_BASE`, `MRMS_ARCHIVE_BASE`, `SPC_BASE`, `IEM_BASE` | no | override upstream URLs (used for the mock-server test) |

## Idempotency (re-running never duplicates)
| Table | Conflict key | Behaviour |
|---|---|---|
| storm_events | `(event_date, source)` source = `MRMS MESH + SPC` | update only if maxima/status/end changed |
| hail_swaths | `(event_id, min_size_in)` | updated **in place** (same `id`, so hit rows keep their `swath_id`) only if geometry/valid_time/product changed |
| hail_reports | `(reported_at, geom, size_in)` | update remarks/location if SPC edited them |
| wind_reports | `(reported_at, geom, speed_mph)` NULLS NOT DISTINCT | same (UNK-speed reports de-duplicate too) |
| warnings | `(product_id)` | update expiry/tags/geometry |
| customer_storm_hits | `(customer_location_id, event_id)` | insert; only bumps `swath_id/max_size_in` when a bigger band now contains the point |
Every day is written in **one transaction** behind `pg_advisory_xact_lock` (overlapping workers serialize; a crash leaves no partial day). Swath rows are never deleted automatically.

## Schedule, hosting recommendation
**Recommended: a small always-on worker** (`Dockerfile` + `deploy/fly/fly.toml`, Fly.io `shared-cpu-1x` 1 GB in Houston `iah`, roughly $5-7/month - check current pricing; Railway/Render work identically). It runs `--loop`: every 10 min, every 3 min while hail >= 0.75" fell in the last hour, auto-reconnects, healthcheck built in.
Why:
* **Supabase pg_cron + Edge Function is not viable for the parsing**: Edge Functions are Deno with a ~256 MB memory limit and short CPU budget; decoding one CONUS MRMS GRIB2 here peaks at **~750 MB RAM / ~4-5 s CPU per grid** and needs eccodes (pygrib). pg_cron is still useful *after* ingest (e.g. nightly clean-up or SQL-only jobs), but not as the runner.
* **GitHub Actions** (`deploy/github-actions/storm-ingest.yml`, `*/10 * * * *`) works and is free on a public repo, but its cron is best-effort (runs commonly start 5-20 min late or are skipped), which defeats the point of near-real-time hail alerts, and a *private* repo's free 2,000 min/month is exceeded by a 10-min cadence unless the tile cache hits. Good as a no-cost fallback or for manual backfills (workflow_dispatch input).
* An always-on worker also keeps the hourly-tile cache on local disk, has no cold start, and can poll faster during storms.
Nothing here has been deployed; the Docker build could not be tested on this box (no docker), the Python code was tested on Python 3.13 (Dockerfile uses 3.12, same wheels).

**Resource profile** (measured here): live run cold (24 hourly grids) ~100-120 s, warm ~5 s; final-day backfill ~1-13 s per day; RAM peak ~750 MB; network ~0.5 MB per grid.

## Failure handling
* **Transient HTTP errors / 429 / 5xx**: retried with backoff (Retry-After honoured, shared per host, up to 6 tries). A day that still fails is reported `ok:false` in the JSON, the process exits 1 (Actions emails you; the loop logs and carries on), and **nothing partial is written** (per-day transaction). The next run recomputes the whole day, so gaps self-heal.
* **NCEP outage / missing hourly grid**: listed in `mesh_gaps`; swaths may under-estimate until the 12Z finalization run replaces them with the exact 24 h grid.
* **Worker down**: NCEP keeps ~25 h of 60-min grids, so any outage under a day heals on the next live run. Longer: `--date`/`--from --to` backfill from the archive.
* **Final grid not published yet** right after 12Z: reported as a note, retried next run.
* **Database down / connection dropped**: run fails (exit 1) or, in loop mode, reconnects next cycle. `DATABASE_URL` is never logged.
* **Monitoring**: `--healthcheck` (Docker HEALTHCHECK), `HEALTHCHECK_PING_URL` heartbeat, and `storm_events.updated_at` (bumped whenever anything in an event changes).
* **Known limits**: customers geocoded *after* a storm are only matched against the events processed in that run (current day + yesterday); a bumped hit keeps `notified_at` (the notifier decides whether a bigger size warrants a second message); a malformed SPC CSV row is skipped with a warning.

## Schema: baseline + numbered migrations
Baseline = the applied `../hail-swaths/schema.sql` (original prototype schema + the two constraint changes in 001; the live project additionally has `storm.staff_assets` and staff-only RLS, which this worker does not touch). Everything newer is a numbered, idempotent migration in `migrations/`, never an edit of the applied file:

| File | Change |
|---|---|
| `001_ingest_constraints.sql` | `hail_swaths`: unique (event_id, min_size_in, source_product, valid_time) -> unique (event_id, min_size_in); `wind_reports`: unique (reported_at, geom, speed_mph) -> unique nulls not distinct (...). **Already in the live baseline**; re-running is a no-op |
| `002_star_rating.sql` | adds `storm.star_rating(...)` and `storm.address_weather_history(lat, lng, radius_m)` (create or replace) |
| `003_storm_events_label.sql` | adds nullable `storm.storm_events.label text` (event name); the worker never writes or overwrites it (verified: a label survives re-ingest) |

`migrations/schema.v1-original.sql` is the pre-change file, kept for reference. The worker upserts swaths `on conflict (event_id, min_size_in)` and sets `event_id` on `hail_reports`, `wind_reports` and `warnings`. It sets `search_path = storm, extensions, public` per transaction, so PostGIS may live in `extensions` or `public`. RLS note: the worker needs a role that bypasses RLS or has write policies on the storm tables (the `postgres` / service-role connection string does).

## Map colors (for the app)
Same ramps as `../hail-swaths/README.md`. On the dark staff map: **severe-thunderstorm warning outlines are white (`#FFFFFF`, dashed)**, tornado warnings magenta `#FF00FF`; hail swaths use the green->violet ramp; wind uses the blue/teal ramp.

## Severity stars and address history
`storm.star_rating(mesh_in, spc_hail_in, wind_mph, wind_damage)` -> 0-5 and `storm.address_weather_history(lat, lng, radius_m default 1609)` (events within 1 mile with date, max hail, max wind, stars, confidence). Scale and rules are documented at the top of `migrations/002_star_rating.sql`; unit cases in `tests/test_star_rating.sql`.

## Tests that were run (local PostgreSQL 17 + PostGIS 3.5 on this box)
See the report in the hand-off message; reproduce with `./reset_testdb.sh` (creates 4 clearly fake `FAKE-TEST-*` customers), `tests/test_http_backoff.py`, `tests/test_star_rating.sql`.
Files: `storm_ingest/` (config, http, mrms, swaths, spc, nws, scan, pipeline, db, filesink, cli), `migrations/`, `deploy/`, `tests/`, `Dockerfile`, `.env.example`.

## Change log
* **2026-12-12 - service area widened.** The default STORM_BBOX is now "-97.05,28.3,-93.7,31.25" (about 100 miles around downtown Houston), matching the box used for the 2021-2026 backfill. The old default was "-96.6,28.9,-94.5,30.6". Events written under the old box have a smaller stored bbox and clipped swaths; re-run --date YYYY-MM-DD (workflow_dispatch backfill_date) to refresh any such day.
* **2026-12-12 - two follow-up fixes for the wider area.** (1) Decoded MESH tiles in the Actions cache are clipped to the bbox, so the cache key is now mesh-cache-wide-* (old tiles are ignored). If you change STORM_BBOX again, change the key too. (2) db.py now also updates a stored event bbox when it differs (before, an otherwise unchanged event kept its old bbox).

- 2026-12-12: schedule registration nudge (no behavior change).
* **2026-12-12 - cheap "should we scan?" gate (storm_ingest/gate.py).** We only log major storms, so the scheduled live run (python -m storm_ingest --gate, workflow storm-ingest, cron now every 15 min) first checks free sources for the service box (-97.05,28.3,-93.7,31.25) before any MRMS download:
  * NWS Severe Thunderstorm / Tornado warnings for Texas from api.weather.gov (active now, or sent in the last 6 h) whose polygon touches the box;
  * SPC storm reports for today's and yesterday's SPC day inside the box, from the last 6 h: hail >= 0.75" or wind >= 58 mph.
  * If something qualifies, the normal scan runs and keeps running on every tick until 3 h after the last qualifying warning (its end time) or report, to catch the final MESH. That state is one row in storm.ingest_gate (migration 20261212190000 in the storm-map repo; the storm_ingest role can select/insert/update it), not the Actions cache.
  * Once a day, from about 6 AM Central, the previous SPC day gets a full sweep regardless (safety net), recorded in last_daily_sweep_on.
  * Otherwise the run logs "quiet" and exits in a few seconds without downloading MRMS. If a gate source is unreachable, it scans anyway (fail open). If the state table cannot be read, it scans.
  * Backfill (--date) and manual runs without --gate are unchanged. --no-gate forces a scan.
* **2026-12-12 - report coverage widened.** The Property Storm History Report data box (storm-report/sreport/common.py) is now the same ~100 mi Houston box as the ingest, "-97.05,28.3,-93.7,31.25" (was "-96.6,28.9,-94.5,30.6"). The cached MESH/SPC/warning data was rebuilt for the wider box, the Actions cache key is now report-cache-wide-*, and the release asset report-cache-seed was replaced with the wide cache.

## Extra report sources (LSR, CoCoRaHS, ASOS)

`storm_ingest/extra_reports.py` adds NWS Local Storm Reports (Iowa Environmental Mesonet), CoCoRaHS volunteer hail reports
(>= 0.75 in) and measured ASOS/AWOS gusts >= 50 mph (one per station per storm day, storm-event days only) to the existing
`storm.hail_reports` / `storm.wind_reports` tables, labelled in the `source` column (SPC | LSR | CoCoRaHS | ASOS).
Reports are attached to the storm event of their SPC day; reports on days without an event are not stored.
Duplicates of SPC reports (same magnitude, within 1 km and 15 min) are skipped; SPC always wins.
mPING is not included: its API needs approved access credentials.

Live runs (including quiet gate ticks) sync the last 3 days. Manual use:

    python -m storm_ingest --extra-reports --from 2023-12-16 --to 2026-12-16   # backfill
    python -m storm_ingest --extra-reports --extra-days 3

Schema: `migrations/005_extra_report_sources.sql`.
