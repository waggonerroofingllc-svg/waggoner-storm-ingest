#!/usr/bin/env python3
"""Storm report worker (GitHub Actions). Claims queued rows in storm.report_jobs, renders the Property Storm History Report,
uploads the PDF to the private 'storm-reports' Storage bucket and marks the job done/failed.

Credentials (all from the environment; none are logged):
  REPORTS_DATABASE_URL     Postgres login role storm_reports (select/update on storm.report_jobs only)
  SUPABASE_URL, SUPABASE_PUBLISHABLE_KEY, WORKER_EMAIL, WORKER_PASSWORD
                           Auth user that may only INSERT objects into the storm-reports bucket (no service-role key anywhere)
  PROLINE_PARTNER_KEY, PROLINE_COMPANY_KEY   read-only ProLine lookup (POST /v1/find/project) inside generate_report
This repo and its Action logs are PUBLIC: the worker never prints addresses, names, claim numbers or coordinates - only job ids and states.
"""
import datetime as dt, json, logging, os, re, sys, tempfile, time, traceback
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
import psycopg, requests
from psycopg.types.json import Jsonb
logging.basicConfig(level=logging.ERROR, stream=sys.stderr)       # sreport / http loggers stay quiet

MAX_JOBS = int(os.environ.get("MAX_JOBS", "5"))
STALE_MIN = 25
SECRET_VARS = ["REPORTS_DATABASE_URL", "WORKER_PASSWORD", "REPORT_EMAIL_SMTP_PASSWORD", "SUPABASE_PUBLISHABLE_KEY", "PROLINE_PARTNER_KEY", "PROLINE_COMPANY_KEY"]

def scrub(s):
    s = str(s)
    for v in SECRET_VARS:
        val = os.environ.get(v)
        if val and len(val) > 6: s = s.replace(val, "***")
    return re.sub(r"postgres(ql)?://\S+", "postgres://***", s)

def requeue_stale(conn):
    with conn.cursor() as c:
        c.execute("update storm.report_jobs set status='queued', updated_at=now() where status='running' and started_at < now() - %s * interval '1 minute'", (STALE_MIN,))
        return c.rowcount

def claim(conn):
    with conn.cursor() as c:
        c.execute("""update storm.report_jobs set status='running', started_at=now(), updated_at=now(), error=null
                     where id = (select id from storm.report_jobs where status='queued' order by (id::text = %s) desc, created_at limit 1 for update skip locked)
                     returning id, address, lat, lng, proline_project_id, claim_number, carrier, homeowner, date_of_loss, years, requester_email, requester_name""", (os.environ.get("JOB_ID") or "",))
        row = c.fetchone()
    return None if not row else dict(zip(["id", "address", "lat", "lng", "proline_project_id", "claim_number", "carrier", "homeowner", "date_of_loss", "years", "requester_email", "requester_name"], row))

_token = {}
def storage_token():
    if _token.get("exp", 0) > time.time() + 60: return _token["t"]
    r = requests.post(os.environ["SUPABASE_URL"].rstrip("/") + "/auth/v1/token?grant_type=password", timeout=30,
                      headers={"apikey": os.environ["SUPABASE_PUBLISHABLE_KEY"]}, json={"email": os.environ["WORKER_EMAIL"], "password": os.environ["WORKER_PASSWORD"]})
    r.raise_for_status(); j = r.json(); _token.update(t=j["access_token"], exp=time.time() + int(j.get("expires_in", 3600)))
    return _token["t"]

def upload(path, pdf_bytes):
    url = os.environ["SUPABASE_URL"].rstrip("/") + "/storage/v1/object/storm-reports/" + path
    r = requests.post(url, data=pdf_bytes, timeout=120, headers={"apikey": os.environ["SUPABASE_PUBLISHABLE_KEY"], "Authorization": "Bearer " + storage_token(),
                                                                "Content-Type": "application/pdf", "x-upsert": "false"})
    if r.status_code >= 300: raise RuntimeError(f"storage upload failed: HTTP {r.status_code} {r.text[:160]}")

def finish(conn, job_id, *, ok, pdf_path=None, summary=None, error=None):
    with conn.cursor() as c:
        c.execute("update storm.report_jobs set status=%s, pdf_path=%s, summary=%s, error=%s, finished_at=now(), updated_at=now() where id=%s",
                  ("done" if ok else "failed", pdf_path, Jsonb(summary) if summary is not None else None, (error or None) and error[:500], job_id))

def run_job(conn, job):
    from generate_report import generate_report
    with tempfile.TemporaryDirectory() as tmp:
        res = generate_report(address=job["address"], lat=job["lat"], lng=job["lng"], proline_project_id=job["proline_project_id"],
                              claim_number=job["claim_number"], carrier=job["carrier"], homeowner=job["homeowner"],
                              date_of_loss=job["date_of_loss"].isoformat() if job["date_of_loss"] else None, years=job["years"] or 3,
                              out_dir=tmp, label=None, progress=None)
        pdf = open(res["pdf_path"], "rb").read()
        if len(pdf) < 2000 or not pdf.startswith(b"%PDF"): raise RuntimeError("renderer produced an invalid PDF")
        path = f"{dt.datetime.now(dt.timezone.utc):%Y}/{job['id']}/{res['report_id']}.pdf"
        upload(path, pdf)
        s = dict(res["summary"]); s["pdf_bytes"] = len(pdf); s["runtime_s"] = res["runtime_s"]
        finish(conn, job["id"], ok=True, pdf_path=path, summary=s)
        try:                                   # optional email to the staff member who ordered it; OFF unless REPORT_EMAIL_ENABLED is set. Never fails the job.
            import emailer
            st = emailer.email_job(conn, job, pdf, res["summary"])
            if st != "off": print(f"job {job['id']}: email {st}", flush=True)
        except Exception: print(f"job {job['id']}: email step error", flush=True)
    return res["runtime_s"]

def main():
    conn = psycopg.connect(os.environ["REPORTS_DATABASE_URL"], autocommit=True, prepare_threshold=None, connect_timeout=15)
    n = requeue_stale(conn)
    if n: print(f"requeued {n} stale job(s)")
    done = 0
    while done < MAX_JOBS:
        job = claim(conn)
        if not job: break
        done += 1; t0 = time.time(); jid = str(job["id"])
        print(f"job {jid}: running", flush=True)
        try:
            secs = run_job(conn, job)
            print(f"job {jid}: done in {time.time() - t0:.0f}s (generator {secs}s)", flush=True)
        except Exception as e:
            msg = scrub(f"{e.__class__.__name__}: {e}")
            try: finish(conn, job["id"], ok=False, error=msg)
            except Exception: print(f"job {jid}: could not record failure", flush=True)
            print(f"job {jid}: FAILED ({e.__class__.__name__})", flush=True)      # details stay in the DB row, not in the public log
    print(f"processed {done} job(s)")
    conn.close()
    return 0

if __name__ == "__main__":
    sys.exit(main())
