# Property Storm History Report

    ./venv/bin/python generate_report.py --address "123 Example St, Houston, TX 77002"
    ./venv/bin/python generate_report.py --proline-project <projectId>     # read-only lookup (POST /v1/find/project)
    options: --years 3 --lat/--lng --homeowner --claim --carrier --date-of-loss YYYY-MM-DD --label --maps N --fast --result-json FILE

Default mode is a FULL MESH scan (every day in the window), so radar-only hail days are not missed. --fast = old scan-first mode.
Inclusion: a day is listed if an SPC report was within 10 mi or a warning polygon contained the address. A radar-only day (neither)
is listed only if MESH >= 0.75" within 3 mi of the property, or MESH >= 0.50" at the property.

Library interface and app integration proposal: INTERFACE.md.  Cache pre-fill: fill_mesh_cache.py (log: fill_mesh_cache.log).

ProLine fields (project): Claim Number = custom field "v1-project-custom-field-3"; Carrier = "v1-project-custom-field-2";
address = addressLine1/city/state/zip; homeowner = main contact. There is NO date-of-loss field in ProLine.
Keys come from env PROLINE_PARTNER_KEY / PROLINE_COMPANY_KEY. Nothing in ProLine is written.
