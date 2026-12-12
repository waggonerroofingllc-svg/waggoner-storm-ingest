#!/usr/bin/env python3
"""Cheap pre-check for the storm-report workflow: is anything queued? Writes has_jobs=true|false to $GITHUB_OUTPUT. Prints no job details."""
import os, sys
import psycopg
conn = psycopg.connect(os.environ["REPORTS_DATABASE_URL"], autocommit=True, prepare_threshold=None, connect_timeout=15)
with conn.cursor() as c:
    c.execute("update storm.report_jobs set status='queued', updated_at=now() where status='running' and started_at < now() - interval '25 minutes'")
    c.execute("select count(*) from storm.report_jobs where status='queued'")
    n = c.fetchone()[0]
conn.close()
out = os.environ.get("GITHUB_OUTPUT")
if out: open(out, "a").write(f"has_jobs={'true' if n else 'false'}\n")
print(f"queued jobs: {n}")
