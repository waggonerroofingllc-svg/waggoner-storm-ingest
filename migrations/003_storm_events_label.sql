-- Optional human-readable event name, e.g. 'Mar 15 2024 Bellville-Needville supercells'.
-- Nullable and never written by the ingest worker (its upserts do not touch this column), so manual labels survive re-runs.
-- Idempotent.
alter table storm.storm_events add column if not exists label text;
comment on column storm.storm_events.label is 'Optional event name set by staff; not managed by the ingest worker.';
