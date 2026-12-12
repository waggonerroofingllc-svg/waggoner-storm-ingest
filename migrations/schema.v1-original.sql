-- =====================================================================
-- Waggoner Roofing storm / hail-swath schema  (PROPOSAL - not applied anywhere)
-- Target: Supabase Postgres + PostGIS, SRID 4326 (lon/lat), dedicated schema "storm".
-- Written to match the GeoJSON produced by hail_swaths.py (property names noted inline).
-- Nothing here has been run against any Supabase project.
-- =====================================================================
create extension if not exists postgis with schema extensions;   -- Supabase keeps extensions in "extensions"
create schema if not exists storm;
set search_path = storm, extensions, public;

-- ---------------------------------------------------------------------
-- storm.storm_events : one row per hail/wind day or event (storm_event.json)
-- ---------------------------------------------------------------------
create table if not exists storm.storm_events (
  id              uuid primary key default gen_random_uuid(),
  event_date      date        not null,                       -- SPC convective day (12Z -> 12Z)
  source          text        not null,                       -- e.g. 'MRMS MESH_Max_1440min + SPC'
  start_time      timestamptz not null,
  end_time        timestamptz not null,
  bbox            geometry(Polygon, 4326) not null,           -- area processed (greater Houston)
  max_size_in     numeric(4,2),                               -- max MESH hail size in bbox (inches)
  max_spc_hail_in numeric(4,2),                               -- biggest SPC hail report (ground truth)
  max_wind_mph    integer,                                    -- biggest SPC/warning wind value
  status          text not null default 'open' check (status in ('open','final')),  -- 'open' while the storm is ongoing
  created_at      timestamptz not null default now(),
  updated_at      timestamptz not null default now(),
  unique (event_date, source)
);
create index if not exists storm_events_bbox_gix on storm.storm_events using gist (bbox);
create index if not exists storm_events_date_idx on storm.storm_events (event_date desc);

-- ---------------------------------------------------------------------
-- storm.hail_swaths : nested MESH contour polygons (hail_swaths.geojson)
--   one row per (event, size threshold); geometry = every area with MESH >= min_size_in (nested/cumulative)
-- ---------------------------------------------------------------------
create table if not exists storm.hail_swaths (
  id             uuid primary key default gen_random_uuid(),
  event_id       uuid not null references storm.storm_events(id) on delete cascade,
  min_size_in    numeric(4,2) not null,                       -- 0.75, 1.00, 1.25, 1.50, 1.75, 2.00, 2.50
  geom           geometry(MultiPolygon, 4326) not null,
  source_product text not null,                               -- 'MRMS MESH_Max_1440min' | 'MRMS MESH_Max_60min'
  valid_time     timestamptz,                                 -- valid time of the MRMS grid used
  generated_at   timestamptz not null default now(),
  unique (event_id, min_size_in, source_product, valid_time)
);
create index if not exists hail_swaths_geom_gix  on storm.hail_swaths using gist (geom);
create index if not exists hail_swaths_event_idx on storm.hail_swaths (event_id, min_size_in);

-- ---------------------------------------------------------------------
-- storm.hail_reports : SPC filtered hail reports (hail_reports.geojson)
-- ---------------------------------------------------------------------
create table if not exists storm.hail_reports (
  id           uuid primary key default gen_random_uuid(),
  event_id     uuid references storm.storm_events(id) on delete cascade,
  reported_at  timestamptz not null,                          -- time_utc
  size_in      numeric(4,2) not null,                         -- SPC 'Size' / 100
  location     text,                                          -- e.g. '1 WNW Bellville'
  county       text,
  state        text,
  geom         geometry(Point, 4326) not null,
  remarks      text,
  source_url   text,
  unique (reported_at, geom, size_in)
);
create index if not exists hail_reports_geom_gix on storm.hail_reports using gist (geom);
create index if not exists hail_reports_event_idx on storm.hail_reports (event_id);

-- ---------------------------------------------------------------------
-- storm.wind_reports : SPC filtered wind reports (wind_reports.geojson)
-- ---------------------------------------------------------------------
create table if not exists storm.wind_reports (
  id           uuid primary key default gen_random_uuid(),
  event_id     uuid references storm.storm_events(id) on delete cascade,
  reported_at  timestamptz not null,
  speed_mph    integer,                                       -- NULL when SPC lists 'UNK' (damage-only report)
  location     text,
  county       text,
  state        text,
  geom         geometry(Point, 4326) not null,
  remarks      text,
  source_url   text,
  unique (reported_at, geom, speed_mph)
);
create index if not exists wind_reports_geom_gix on storm.wind_reports using gist (geom);
create index if not exists wind_reports_event_idx on storm.wind_reports (event_id);

-- ---------------------------------------------------------------------
-- storm.warnings : NWS Severe Thunderstorm / Tornado warning polygons (warnings.geojson)
-- ---------------------------------------------------------------------
create table if not exists storm.warnings (
  id            uuid primary key default gen_random_uuid(),
  event_id      uuid references storm.storm_events(id) on delete cascade,
  wfo           text not null,                                -- issuing NWS office, e.g. 'HGX'
  vtec_event_id integer,                                      -- VTEC event number
  product_id    text unique,                                  -- e.g. '202403152010-KHGX-WUUS54-SVRHGX'
  warning_type  text not null check (warning_type in ('SV','TO')),   -- SV = Severe Thunderstorm, TO = Tornado
  significance  text not null default 'W',
  issued_at     timestamptz not null,
  expires_at    timestamptz not null,
  max_wind_mph  integer,                                      -- parsed from 'MAX WIND GUST...60 MPH' tag
  max_hail_in   numeric(4,2),                                 -- parsed from 'MAX HAIL SIZE...1.00 IN' tag
  tornado_tag   text,                                         -- 'RADAR INDICATED' | 'OBSERVED' | NULL
  geom          geometry(MultiPolygon, 4326) not null,
  created_at    timestamptz not null default now()
);
create index if not exists warnings_geom_gix  on storm.warnings using gist (geom);
create index if not exists warnings_time_idx  on storm.warnings (issued_at, expires_at);

-- ---------------------------------------------------------------------
-- storm.customer_locations : one geocoded point per customer property / job / lead
--   Geocode with the free US Census geocoder:
--   https://geocoding.geo.census.gov/geocoder/locations/onelineaddress?address=...&benchmark=Public_AR_Current&format=json
-- ---------------------------------------------------------------------
create table if not exists storm.customer_locations (
  id           uuid primary key default gen_random_uuid(),
  source       text not null check (source in ('app_property','proline_project','estimator_lead')),
  source_id    text not null,                                 -- id in the originating system
  address      text not null,
  geom         geometry(Point, 4326),                         -- NULL until geocoded
  geocoded_at  timestamptz,
  geocoder     text,                                          -- 'us_census' (free), 'manual', ...
  created_at   timestamptz not null default now(),
  unique (source, source_id)
);
create index if not exists customer_locations_geom_gix on storm.customer_locations using gist (geom);

-- ---------------------------------------------------------------------
-- storm.customer_storm_hits : result of intersecting customers with swaths (drives notifications)
-- ---------------------------------------------------------------------
create table if not exists storm.customer_storm_hits (
  id                    uuid primary key default gen_random_uuid(),
  customer_location_id  uuid not null references storm.customer_locations(id) on delete cascade,
  event_id              uuid not null references storm.storm_events(id) on delete cascade,
  swath_id              uuid not null references storm.hail_swaths(id) on delete cascade,  -- biggest swath containing the point
  max_size_in           numeric(4,2) not null,
  detected_at           timestamptz not null default now(),
  notified_at           timestamptz,                          -- NULL = notification still to send
  unique (customer_location_id, event_id)
);
create index if not exists customer_storm_hits_pending_idx on storm.customer_storm_hits (event_id) where notified_at is null;

-- ---------------------------------------------------------------------
-- Security: these tables are written by the scheduled job (service_role) and read via the app's backend/RPC.
-- Enable RLS with no public policies, then add narrow policies/RPCs as the app needs them.
-- ---------------------------------------------------------------------
alter table storm.storm_events        enable row level security;
alter table storm.hail_swaths         enable row level security;
alter table storm.hail_reports        enable row level security;
alter table storm.wind_reports        enable row level security;
alter table storm.warnings            enable row level security;
alter table storm.customer_locations  enable row level security;
alter table storm.customer_storm_hits enable row level security;
-- Optional: let signed-in staff read the public weather data (example policy)
-- create policy "staff read swaths" on storm.hail_swaths for select to authenticated using (true);
-- Remember: expose schema "storm" in Supabase API settings only if you want PostgREST access.

-- =====================================================================
-- SAMPLE QUERIES
-- =====================================================================

-- 1) Which customers are inside ANY swath of an event, with the largest size that contains them?
--    (swaths are nested/cumulative, so the max min_size_in containing the point is the hail size)
-- insert into storm.customer_storm_hits (customer_location_id, event_id, swath_id, max_size_in)
select distinct on (c.id)
       c.id  as customer_location_id,
       s.event_id,
       s.id  as swath_id,
       s.min_size_in as max_size_in
from   storm.customer_locations c
join   storm.hail_swaths s
       on  ST_Contains(s.geom, c.geom)                    -- uses the GIST index on hail_swaths.geom
where  s.event_id = '00000000-0000-0000-0000-000000000000' -- <- event uuid
  and  c.geom is not null
order  by c.id, s.min_size_in desc;
-- To make it idempotent, append to the insert form:
--   on conflict (customer_location_id, event_id) do update
--     set swath_id = excluded.swath_id, max_size_in = excluded.max_size_in
--     where excluded.max_size_in > storm.customer_storm_hits.max_size_in;   -- re-run as the storm grows

-- 2) Single address check (what the hit-test demo does): lon first, then lat!
select s.min_size_in
from   storm.hail_swaths s
where  ST_Contains(s.geom, ST_SetSRID(ST_MakePoint(-95.80933, 29.77034), 4326))   -- Katy office (Census-geocoded)
order  by s.min_size_in desc limit 1;

-- 3) Customers still to notify, biggest hail first
select h.id, c.address, h.max_size_in
from   storm.customer_storm_hits h
join   storm.customer_locations c on c.id = h.customer_location_id
where  h.notified_at is null
order  by h.max_size_in desc;

-- 4) Customers inside an active NWS warning right now
select c.id, c.address, w.warning_type, w.expires_at
from   storm.customer_locations c
join   storm.warnings w on ST_Contains(w.geom, c.geom) and now() between w.issued_at and w.expires_at;

-- 5) Wind reports within 5 miles of a customer (geography cast = metres)
select c.id, r.speed_mph, r.reported_at
from   storm.customer_locations c
join   storm.wind_reports r on ST_DWithin(c.geom::geography, r.geom::geography, 8047);
