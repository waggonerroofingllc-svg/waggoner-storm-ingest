-- Run ONCE on a database that already has the ORIGINAL hail-swaths/schema.sql applied.
-- (A fresh apply of the updated schema.sql already includes these changes.)
-- Idempotent: safe to re-run.
begin;
-- 1) one swath row per (event, size): the worker updates it in place, so customer_storm_hits.swath_id stays valid
--    and no duplicate swath rows pile up as MESH valid_time changes.
alter table storm.hail_swaths drop constraint if exists hail_swaths_event_id_min_size_in_source_product_valid_time_key;
alter table storm.hail_swaths drop constraint if exists hail_swaths_event_id_min_size_in_key;
alter table storm.hail_swaths add constraint hail_swaths_event_id_min_size_in_key unique (event_id, min_size_in);
-- 2) wind reports with unknown speed (speed_mph NULL) must still de-duplicate on re-ingest (needs PostgreSQL 15+).
alter table storm.wind_reports drop constraint if exists wind_reports_reported_at_geom_speed_mph_key;
alter table storm.wind_reports add constraint wind_reports_reported_at_geom_speed_mph_key unique nulls not distinct (reported_at, geom, speed_mph);
commit;
