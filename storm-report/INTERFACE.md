# Storm History Report: interface for the staff map app

Status: built and tested on the box only. Nothing is deployed.

## 1. Python entry point

```python
import sys; sys.path.insert(0, "/workspace/storm-chasing/storm-report")
from generate_report import generate_report, ReportError

result = generate_report(
    address=None,            # str, e.g. "123 Example St, Houston, TX 77002"
    lat=None, lng=None,      # floats; if both given, geocoding is skipped (the map click / saved property coordinates)
    proline_project_id=None, # str; reads address, claim number, carrier, homeowner from ProLine (READ-ONLY lookup)
    claim_number=None,       # str; overrides the claim number found in ProLine
    # keyword-only extras:
    carrier=None, homeowner=None,
    date_of_loss=None,       # "YYYY-MM-DD"; ProLine has no date-of-loss field, so it must be passed in
    years=3, fast=False,     # fast=True is the old scan-first mode (misses radar-only hail days)
    out_dir=None, label=None, maps=3, make_pdf=True,
)
```

Rules:
- At least one of `address`, `proline_project_id`, or `lat`+`lng` is required. Otherwise `ReportError`.
- If `proline_project_id` is given and `address` is not, the address comes from the ProLine project. If the caller passes an address too, the caller's address wins.
- If `lat`/`lng` are given they are used as-is (source shown as "coordinates supplied by caller"). Otherwise the US Census geocoder is used.
- `claim_number` given by the caller overrides ProLine. Same for `carrier` and `homeowner`.
- The property must be inside the Houston-area data box (lat 28.3-31.25, lon -97.05 to -93.7, minus a small margin). Outside it raises `RuntimeError`.
- ProLine credentials are read from the environment (`PROLINE_PARTNER_KEY`, `PROLINE_COMPANY_KEY`). Never pass keys as arguments.

Returns a dict:

```json
{
  "pdf_path": ".../out/<stem>/<stem>.pdf",
  "json_path": ".../events.json",
  "html_path": ".../report.html",
  "output_dir": "...",
  "report_id": "SHR-20261212-85E016",
  "runtime_s": 4.1,
  "summary": {
    "report_id": "...", "address": "...", "lat": 29.577, "lng": -95.586,
    "period_start": "2023-12-12", "period_end": "2026-12-12",
    "claim_number": null, "carrier": null, "homeowner": null, "proline_project_id": null,
    "date_of_loss": null,
    "event_count": 12, "radar_only_event_count": 1,
    "highlighted_events": ["May 1, 2026", "Mar 15, 2024"],
    "max_mesh_at_property_in": 1.43, "max_spc_hail_report_10mi_in": 1.5, "max_spc_wind_report_10mi_mph": 77,
    "warnings_containing_property": 12, "mesh_unavailable_days": 0,
    "scan_mode": "full_mesh_scan", "mesh_days_checked": 1097
  },
  "events": [ { "local_date": "...", "spc_day": "...", "type": "Hail", "radar_only": false, "score": 1.55,
                "highlighted": true, "mesh": {"point": 1.21, "max_1": 1.29, "max_3": 1.29, "max_10": 1.41},
                "max_hail_report_10in": 1.5, "max_wind_report_10mph": null, "n_reports_within_10mi": 1,
                "warnings_containing_property": ["...product_id"], "nearest_report": {"kind": "hail", "dist_mi": 1.4, "dir": "W"},
                "nearest_to_date_of_loss": false } ]
}
```
(The summary values above are from a sample property and will differ per property.)

CLI equivalent: `./venv/bin/python generate_report.py --address "..." [--lat .. --lng ..] [--proline-project ID] [--claim N] [--date-of-loss YYYY-MM-DD] [--fast] [--result-json out.json]`

Runtime: about 4-8 s per report once the MESH cache is filled (plus about 2 s per map). On a cold cache the full scan has to download about 1,100 daily grids at about 5 s each, so keep the cache warm (see section 4).

## 2. Mapping from the app call

```ts
requestStormReport({ address, lat, lng, prolineProjectId?, claimNumber?, dateOfLoss? })
```

| App field | Python argument |
|---|---|
| address | address |
| lat, lng | lat, lng |
| prolineProjectId | proline_project_id |
| claimNumber | claim_number |
| dateOfLoss (optional) | date_of_loss |

## 3. Recommended way to call it from the staff map app

The generator is Python (numpy, pygrib, shapely, headless Chrome for the PDF), so it cannot run inside a Supabase Edge Function or in the browser. Recommended design:

1. **Job table** in the Storm Ready Supabase project (schema `storm`), e.g. `storm.report_jobs`: id, requested_by (staff user), address, lat, lng, proline_project_id, claim_number, date_of_loss, status (`queued | running | done | error`), pdf_path, summary jsonb, error text, created_at, finished_at. Staff insert a row through RLS (staff role only).
2. **Worker**: a small Python HTTP service or polling worker on a host that can run Python and Chrome. Options: the existing ingest worker's host/container (it already has the Python stack), or a small container next to it. The worker claims queued jobs, calls `generate_report(...)`, uploads the PDF, and updates the row. A polling loop every 10-20 s is enough; no public HTTP endpoint is required. If an HTTP endpoint is preferred, keep it private and authenticated with a service token, and have it enqueue rather than generate inline.
3. **Storage**: a private Supabase Storage bucket, e.g. `storm-reports`, path `<yyyy>/<job_id>/<report_id>.pdf`. The app gets a short-lived signed URL (for example 10 minutes) to open or download the PDF. Store `summary` on the job row so the UI can show event counts without opening the PDF.
4. **UI**: "Order storm report" button on the address panel, a job status indicator, then a download link. Reports contain customer names, addresses and claim numbers, so the bucket stays private and access is limited to staff.
5. Sending a report to a carrier or customer is a send and needs Tyler's approval each time; the app should only produce and store the PDF.

Not done here: no table, bucket, service or deployment was created.

## 4. Data cache and operations

- Cache folder: `storm-report/cache/` (spc/, warnings/, mesh/, tiles/, geocode/). The MESH grids are also read (never written) from `ingest/cache/mesh/` when present.
- `fill_mesh_cache.py` pre-downloads daily MESH grids (default 2021-01-01 to yesterday, newest first, about 5 s per grid because of polite rate limiting). Run it daily after 12:30 UTC to add the newest day, or let reports download missing days on demand.
- SPC and warning data for recent days are refreshed hourly.
- ProLine is only read (`POST /v1/find/project`). Nothing in ProLine is created, changed or triggered.
