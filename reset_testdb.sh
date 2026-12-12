#!/bin/bash
# Re-create the storm schema in the LOCAL test database and insert 4 clearly fake customers.
export PATH=/usr/lib/postgresql/17/bin:$PATH PGHOST=127.0.0.1 PGPORT=54329 PGUSER=postgres
psql -d stormtest -q -c "drop schema if exists storm cascade" && psql -d stormtest -q -v ON_ERROR_STOP=1 -f ../hail-swaths/schema.sql >/dev/null 2>&1
psql -d stormtest -q -c "set search_path=storm,extensions,public; $SEED"
