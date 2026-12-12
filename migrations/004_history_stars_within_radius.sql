-- 004: address weather history stars use MESH within the radius, not MESH at the point.
-- Why: the Weather tab shows "MESH" = mesh_within_radius_in, so a radar-only card could show e.g. MESH 0.75" with 0 stars
-- when the radar swath was near the address but not over it. Stars now rate the same MESH the card displays.
-- Unchanged: radar-only cap at 4 and the SPC override (both live inside storm.star_rating), the confidence rules,
-- the returned columns, and which events are listed.
create or replace function storm.address_weather_history(lat double precision, lng double precision, radius_m integer default 1609)
 returns table(event_id uuid, event_date date, status text, mesh_at_point_in numeric, mesh_within_radius_in numeric, max_hail_in numeric, nearest_hail_report_in numeric, nearest_hail_report_m integer, max_wind_mph integer, wind_damage_reports integer, warnings integer, max_warned_wind_mph integer, max_warned_hail_in numeric, confidence text, stars smallint)
 language sql
 stable
 set search_path to 'storm', 'extensions', 'public'
as $function$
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
         storm.star_rating(sw.mesh_r, hr.max_in, wr.max_mph, coalesce(wr.dmg, 0) > 0)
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
$function$;
