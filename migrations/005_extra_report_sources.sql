-- 005: extra meteorological report sources (NWS Local Storm Reports, CoCoRaHS hail, ASOS/AWOS measured gusts).
-- Adds a source label + stable source key to the existing report tables the staff map and history RPCs already read,
-- so new reports show on the live map without a frontend deploy. Existing rows are SPC reports (default 'SPC').
-- Also exposes 'source' in public.storm_event_layers (additive; the current frontend ignores unknown properties).

alter table storm.hail_reports add column if not exists source text not null default 'SPC';
alter table storm.hail_reports add column if not exists source_id text;
alter table storm.hail_reports add column if not exists reporter text;      -- LSR reporter category (e.g. 'Trained Spotter'), never a person
alter table storm.wind_reports add column if not exists source text not null default 'SPC';
alter table storm.wind_reports add column if not exists source_id text;
alter table storm.wind_reports add column if not exists reporter text;

comment on column storm.hail_reports.source is 'SPC | LSR (NWS Local Storm Report) | CoCoRaHS';
comment on column storm.wind_reports.source is 'SPC | LSR (NWS Local Storm Report) | ASOS (measured gust at ASOS/AWOS/mesonet station)';

create unique index if not exists hail_reports_source_id_key on storm.hail_reports (source, source_id) where source_id is not null;
create unique index if not exists wind_reports_source_id_key on storm.wind_reports (source, source_id) where source_id is not null;
create index if not exists hail_reports_reported_at_idx on storm.hail_reports (reported_at);
create index if not exists wind_reports_reported_at_idx on storm.wind_reports (reported_at);

create or replace function public.storm_event_layers(p_event_id uuid)
 returns jsonb
 language sql
 stable
 set search_path to ''
as $function$
  with sw as (
    select s.* from storm.hail_swaths s where s.event_id = p_event_id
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
          'source_product',s.source_product,'valid_time',s.valid_time)) order by s.min_size_in) from sw s), '[]'::jsonb)),
    'hail_reports', jsonb_build_object('type','FeatureCollection','features', coalesce((
      select jsonb_agg(jsonb_build_object('type','Feature','id',r.id,
        'geometry', extensions.st_asgeojson(r.geom, 5)::jsonb,
        'properties', jsonb_build_object('kind','hail_report','size_in',r.size_in,'label',storm.hail_label(r.size_in),'reported_at',r.reported_at,
          'location',r.location,'county',r.county,'state',r.state,'remarks',r.remarks,'source_url',r.source_url,
          'source',r.source,'reporter',r.reporter)) order by r.size_in)
      from storm.hail_reports r where r.event_id = p_event_id), '[]'::jsonb)),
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

-- CoCoRaHS and ASOS rows carry no county; the ingest role fills it from the nearest parcel's county name only
-- (SECURITY DEFINER so storm_ingest needs no read access to parcel/owner data).
create or replace function storm.nearest_county(lon double precision, lat double precision)
 returns text language sql stable security definer set search_path = storm, extensions, public
as $f$ select initcap(p.county) from storm.parcels p order by p.geom <-> ST_SetSRID(ST_MakePoint(lon, lat), 4326) limit 1 $f$;
revoke all on function storm.nearest_county(double precision, double precision) from public;
grant execute on function storm.nearest_county(double precision, double precision) to storm_ingest;
