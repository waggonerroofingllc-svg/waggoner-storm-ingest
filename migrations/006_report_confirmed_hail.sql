-- 006: Report-confirmed hail (ground reports vs. radar MESH swaths). Idempotent. Read-only views + map RPC extension.
-- The MESH swath polygons (storm.hail_swaths) are NOT modified: they stay pure radar data. Ground reports are compared
-- against them and the result is exposed as separate, clearly labeled data:
--   storm.hail_report_radar_check   one row per hail report >= 0.75": largest MESH band containing it (or null) + distance to the 0.75" swath
--   storm.report_confirmed_hail     the reports that fall OUTSIDE every MESH swath of their storm day ("report-confirmed hail" layer)
--   storm.hail_swath_ground_truth   per swath band: how many ground hail reports fall inside it (confirmed = at least one)
-- public.storm_event_layers() gains (additive keys only; existing keys unchanged):
--   hail_swaths.features[].properties.ground_reports / ground_max_in / ground_confirmed
--   hail_reports.features[].properties.radar_band_in / outside_radar_swath / radar_swath_distance_m
--   report_confirmed_hail (FeatureCollection of report points outside the radar swaths)
-- Views use security_invoker so the existing staff RLS on hail_reports / hail_swaths applies.

create or replace view storm.hail_report_radar_check with (security_invoker = true) as
select r.id as report_id, r.event_id, e.event_date, r.reported_at, r.size_in, r.source, r.location, r.county, r.state, r.geom,
       b.radar_band_in,
       (b.radar_band_in is null) as outside_radar_swath,
       case when b.radar_band_in is not null then 0
            else (select round(min(extensions.st_distance(s.geom::extensions.geography, r.geom::extensions.geography))::numeric, 0)
                  from storm.hail_swaths s where s.event_id = r.event_id and s.min_size_in = 0.75) end as radar_swath_distance_m
from storm.hail_reports r
join storm.storm_events e on e.id = r.event_id
left join lateral (select max(s.min_size_in) as radar_band_in from storm.hail_swaths s
                   where s.event_id = r.event_id and extensions.st_intersects(s.geom, r.geom)) b on true
where r.size_in >= 0.75;
comment on view storm.hail_report_radar_check is 'Each hail report >= 0.75 in compared with the radar (MRMS MESH) swaths of its storm day. Swaths are not altered.';

create or replace view storm.report_confirmed_hail with (security_invoker = true) as
select * from storm.hail_report_radar_check where outside_radar_swath;
comment on view storm.report_confirmed_hail is 'Report-confirmed hail: ground hail reports (SPC / NWS LSR / CoCoRaHS) >= 0.75 in that fall outside every radar MESH swath of their storm day. Separate from the radar swaths.';

create or replace view storm.hail_swath_ground_truth with (security_invoker = true) as
select s.id as swath_id, s.event_id, s.min_size_in,
       count(r.id)::int as ground_reports,
       max(r.size_in) as ground_max_in,
       count(r.id) > 0 as ground_confirmed,
       string_agg(distinct r.source, ',') as ground_sources
from storm.hail_swaths s
left join storm.hail_reports r on r.event_id = s.event_id and r.size_in >= 0.75 and extensions.st_intersects(s.geom, r.geom)
group by s.id, s.event_id, s.min_size_in;
comment on view storm.hail_swath_ground_truth is 'Per radar swath band: ground hail reports >= 0.75 in inside it. Informational; the swath geometry is radar-only.';

grant select on storm.hail_report_radar_check, storm.report_confirmed_hail, storm.hail_swath_ground_truth to authenticated;

create or replace function public.storm_event_layers(p_event_id uuid)
 returns jsonb
 language sql
 stable
 set search_path to ''
as $function$
  with sw as (
    select s.* from storm.hail_swaths s where s.event_id = p_event_id
  ), gt as (
    select g.* from storm.hail_swath_ground_truth g where g.event_id = p_event_id
  ), rc as (
    select c.* from storm.hail_report_radar_check c where c.event_id = p_event_id
  ), cust as (
    select c.id, c.source, c.address, c.geom,
           (select max(s.min_size_in) from sw s where extensions.st_contains(s.geom, c.geom)) as hit_size
    from storm.customer_locations c where c.geom is not null
  )
  select jsonb_build_object(
    'hail_swaths', jsonb_build_object('type','FeatureCollection','features', coalesce((
      select jsonb_agg(jsonb_build_object('type','Feature','id',s.id,
        'geometry', extensions.st_asgeojson(s.geom, 5)::jsonb,
        'properties', jsonb_build_object('kind','swath','min_size_in',s.min_size_in,'label',storm.hail_label(s.min_size_in),
          'source_product',s.source_product,'valid_time',s.valid_time,
          'ground_reports',coalesce(g.ground_reports,0),'ground_max_in',g.ground_max_in,'ground_confirmed',coalesce(g.ground_confirmed,false))) order by s.min_size_in)
      from sw s left join gt g on g.swath_id = s.id), '[]'::jsonb)),
    'hail_reports', jsonb_build_object('type','FeatureCollection','features', coalesce((
      select jsonb_agg(jsonb_build_object('type','Feature','id',r.id,
        'geometry', extensions.st_asgeojson(r.geom, 5)::jsonb,
        'properties', jsonb_build_object('kind','hail_report','size_in',r.size_in,'label',storm.hail_label(r.size_in),'reported_at',r.reported_at,
          'location',r.location,'county',r.county,'state',r.state,'remarks',r.remarks,'source_url',r.source_url,
          'source',r.source,'reporter',r.reporter,
          'radar_band_in',c.radar_band_in,'outside_radar_swath',c.outside_radar_swath,'radar_swath_distance_m',c.radar_swath_distance_m)) order by r.size_in)
      from storm.hail_reports r left join rc c on c.report_id = r.id where r.event_id = p_event_id), '[]'::jsonb)),
    'report_confirmed_hail', jsonb_build_object('type','FeatureCollection','features', coalesce((
      select jsonb_agg(jsonb_build_object('type','Feature','id',c.report_id,
        'geometry', extensions.st_asgeojson(c.geom, 5)::jsonb,
        'properties', jsonb_build_object('kind','report_confirmed_hail','size_in',c.size_in,'label',storm.hail_label(c.size_in),
          'reported_at',c.reported_at,'source',c.source,'location',c.location,'county',c.county,'state',c.state,
          'radar_swath_distance_m',c.radar_swath_distance_m)) order by c.size_in)
      from rc c where c.outside_radar_swath), '[]'::jsonb)),
    'wind_reports', jsonb_build_object('type','FeatureCollection','features', coalesce((
      select jsonb_agg(jsonb_build_object('type','Feature','id',r.id,
        'geometry', extensions.st_asgeojson(r.geom, 5)::jsonb,
        'properties', jsonb_build_object('kind','wind_report','speed_mph',r.speed_mph,'reported_at',r.reported_at,
          'location',r.location,'county',r.county,'state',r.state,'remarks',r.remarks,'source_url',r.source_url,
          'source',r.source,'reporter',r.reporter)))
      from storm.wind_reports r where r.event_id = p_event_id), '[]'::jsonb)),
    'warnings', jsonb_build_object('type','FeatureCollection','features', coalesce((
      select jsonb_agg(jsonb_build_object('type','Feature','id',w.id,
        'geometry', extensions.st_asgeojson(w.geom, 5)::jsonb,
        'properties', jsonb_build_object('kind','warning','warning_type',w.warning_type,'wfo',w.wfo,'product_id',w.product_id,
          'issued_at',w.issued_at,'expires_at',w.expires_at,'max_wind_mph',w.max_wind_mph,'max_hail_in',w.max_hail_in,'tornado_tag',w.tornado_tag)) order by w.issued_at)
      from storm.warnings w where w.event_id = p_event_id), '[]'::jsonb)),
    'customers', jsonb_build_object('type','FeatureCollection','features', coalesce((
      select jsonb_agg(jsonb_build_object('type','Feature','id',c.id,
        'geometry', extensions.st_asgeojson(c.geom, 6)::jsonb,
        'properties', jsonb_build_object('kind','customer','source',c.source,'address',c.address,
          'in_swath', c.hit_size is not null,'hit_size_in',c.hit_size,'hit_label',storm.hail_label(c.hit_size))))
      from cust c), '[]'::jsonb))
  )
$function$;
