-- =====================================================================
-- Severity stars + address weather history      (migration 002 / also included in schema.sql)
-- Depends on: schema.sql tables in schema "storm", PostGIS (extensions schema on Supabase).
-- Idempotent (create or replace). Nothing here is applied by the ingest worker.
-- =====================================================================
-- STAR SCALE  (1-5 stars = how hard a roof at this address was likely hit; 0 = no hail/wind evidence)
--
--  HAIL (effective size, inches)               stars     typical consequence (asphalt shingle roof)
--    < 0.75                                      0       no event
--    0.75 - 0.99   (penny)                       1       cosmetic; rarely roof damage
--    1.00 - 1.49   (quarter .. half dollar)     2       damage threshold for shingles; inspect
--    1.50 - 1.99   (ping pong .. golf ball)     3       likely shingle damage; tile/metal can be hit
--    2.00 - 2.49   (hen egg)                    4       probable replacement for shingles, tile damage likely
--    >= 2.50       (baseball+)                  5       severe; replacement expected
--
--  WIND (largest report within radius)          stars
--    58 - 64 mph (severe criterion)              1
--    65 - 74 mph                                 2
--    75 - 89 mph                                 3
--    >= 90 mph                                   4
--    wind-damage report with no speed            1
--
--  HOW THE INPUTS COMBINE
--   * effective hail = the SPC report size within the radius when there is one, but MESH may raise it by at most 0.5"
--     (MESH over-reads at its peaks); with no report nearby it is the MESH band at the address; with no MESH at the
--     address but a report within the radius, the report.
--   * stars = max(hail stars, wind stars); +1 when BOTH are >= 2 stars (wind-driven hail hits roofs harder); capped at 5.
--   * RADAR-ONLY CAP: with no ground truth at all (no SPC hail report and no wind report within the radius) the result is
--     capped at 4 - a 5 must be backed by a report. (A 4.91" MESH peak was reported as 2.5" on 2024-03-15.)
--   * Stars rate EXPOSURE, not claim validity. Waggoner's tile roofs tolerate more hail than asphalt shingles;
--     tune the breakpoints below if the sales team wants a tile-specific scale.
--  Placeholder it replaces: hail <1"=1, 1-1.5=2, 1.5-2=3, 2-2.5=4, 2.5+=5, 58-70 mph=1-2.
-- =====================================================================
create or replace function storm.star_rating(
  mesh_in     numeric,            -- MESH hail size band at the address (inches); null/0 = none
  spc_hail_in numeric,            -- largest SPC hail report within the radius (inches); null = none
  wind_mph    integer,            -- largest SPC wind report speed within the radius; null = none
  wind_damage boolean default false  -- a wind-damage report without a speed within the radius
) returns smallint
language sql immutable parallel safe
as $$
  with h as (
    select case
             when coalesce(mesh_in, 0) <= 0 and spc_hail_in is null then 0
             when coalesce(mesh_in, 0) <= 0 then spc_hail_in
             when spc_hail_in is null then mesh_in
             else greatest(spc_hail_in, least(mesh_in, spc_hail_in + 0.5))
           end as eff
  ), hs as (
    select case when eff >= 2.5 then 5 when eff >= 2.0 then 4 when eff >= 1.5 then 3
                when eff >= 1.0 then 2 when eff >= 0.75 then 1 else 0 end as s from h
  ), ws as (
    select case when coalesce(wind_mph, 0) >= 90 then 4 when coalesce(wind_mph, 0) >= 75 then 3
                when coalesce(wind_mph, 0) >= 65 then 2 when coalesce(wind_mph, 0) >= 58 then 1
                when coalesce(wind_damage, false) then 1 else 0 end as s
  )
  select least(
           case when spc_hail_in is null and wind_mph is null and not coalesce(wind_damage, false) then 4 else 5 end,
           greatest(hs.s, ws.s) + case when hs.s >= 2 and ws.s >= 2 then 1 else 0 end
         )::smallint
  from hs, ws
$$;
comment on function storm.star_rating(numeric, numeric, integer, boolean) is
  '0-5 severity stars from MESH hail at the address, largest SPC hail report and wind report nearby. See header of migration 002 for the scale.';

-- ---------------------------------------------------------------------
-- storm.address_weather_history(lat, lng, radius_m): every stored event with hail/wind evidence within the radius
-- (default 1 mile = 1609 m) of an address, newest first. Warnings alone do not create a row.
-- SECURITY INVOKER (default): the caller needs SELECT on the storm tables / RLS policies. Do not expose to homeowner
-- accounts without a policy or a definer wrapper that only accepts the caller's own address.
-- ---------------------------------------------------------------------
create or replace function storm.address_weather_history(
  lat double precision, lng double precision, radius_m integer default 1609
) returns table (
  event_id               uuid,
  event_date             date,
  status                 text,
  mesh_at_point_in       numeric,   -- MESH hail band containing the address (null = outside the 0.75" swath)
  mesh_within_radius_in  numeric,   -- largest MESH band touching the radius circle
  max_hail_in            numeric,   -- largest SPC hail report within the radius
  nearest_hail_report_in numeric,   -- nearest SPC hail report of the event (within ~25 km)
  nearest_hail_report_m  integer,
  max_wind_mph           integer,   -- largest SPC wind report within the radius
  wind_damage_reports    integer,   -- wind reports without a speed within the radius
  warnings               integer,   -- SV/TO warning polygons covering the address
  max_warned_wind_mph    integer,
  max_warned_hail_in     numeric,
  confidence             text,      -- 'verified' (SPC hail report in radius) | 'wind report' | 'radar only'
  stars                  smallint
)
language sql stable
set search_path = storm, extensions, public
as $$
  with pt as (
    select ST_SetSRID(ST_MakePoint(lng, lat), 4326) as g,
           ST_SetSRID(ST_MakePoint(lng, lat), 4326)::geography as gg,
           ST_Expand(ST_SetSRID(ST_MakePoint(lng, lat), 4326), (radius_m / 111000.0) * 1.5) as box
  )
  select e.id, e.event_date, e.status,
         sw.mesh_pt, sw.mesh_r,
         hr.max_in, nr.size_in, nr.dist_m,
         wr.max_mph, coalesce(wr.dmg, 0)::int,
         coalesce(wn.n, 0)::int, wn.max_wind, wn.max_hail,
         case when hr.max_in is not null then 'verified'
              when wr.max_mph is not null or coalesce(wr.dmg, 0) > 0 then 'wind report'
              else 'radar only' end,
         storm.star_rating(sw.mesh_pt, hr.max_in, wr.max_mph, coalesce(wr.dmg, 0) > 0)
  from storm.storm_events e
  cross join pt
  left join lateral (
    select max(s.min_size_in) filter (where ST_Contains(s.geom, pt.g)) as mesh_pt,
           max(s.min_size_in) filter (where ST_DWithin(s.geom::geography, pt.gg, radius_m)) as mesh_r
    from storm.hail_swaths s where s.event_id = e.id and s.geom && pt.box
  ) sw on true
  left join lateral (
    select max(r.size_in) as max_in
    from storm.hail_reports r
    where r.event_id = e.id and r.geom && pt.box and ST_DWithin(r.geom::geography, pt.gg, radius_m)
  ) hr on true
  left join lateral (
    select r.size_in, round(ST_Distance(r.geom::geography, pt.gg))::int as dist_m
    from storm.hail_reports r
    where r.event_id = e.id and r.geom && ST_Expand(pt.g, 0.25)
    order by r.geom <-> pt.g limit 1
  ) nr on true
  left join lateral (
    select max(w.speed_mph) as max_mph, count(*) filter (where w.speed_mph is null) as dmg
    from storm.wind_reports w
    where w.event_id = e.id and w.geom && pt.box and ST_DWithin(w.geom::geography, pt.gg, radius_m)
  ) wr on true
  left join lateral (
    select count(*) as n, max(x.max_wind_mph) as max_wind, max(x.max_hail_in) as max_hail
    from storm.warnings x where x.event_id = e.id and ST_Intersects(x.geom, pt.g)
  ) wn on true
  where sw.mesh_r is not null or hr.max_in is not null or wr.max_mph is not null or coalesce(wr.dmg, 0) > 0
  order by e.event_date desc
$$;
comment on function storm.address_weather_history(double precision, double precision, integer) is
  'Events with hail/wind evidence within radius_m (default 1609 m) of lat/lng with max hail, max wind and 0-5 stars (storm.star_rating).';
