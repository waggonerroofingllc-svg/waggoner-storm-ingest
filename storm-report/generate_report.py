#!/usr/bin/env python3
"""Property Storm History Report (PDF) for Waggoner Roofing & Restorations LLC.

Library:  from generate_report import generate_report
          generate_report(address=..., lat=..., lng=..., proline_project_id=..., claim_number=...)  -> dict with pdf_path + summary
CLI:      ./venv/bin/python generate_report.py --address "123 Example St, Houston, TX 77002"
          ./venv/bin/python generate_report.py --proline-project <projectId>
          add --fast for the older scan-first mode (misses radar-only hail days)

ProLine is read-only: only POST /v1/find/project (a lookup) is used; keys come from env PROLINE_PARTNER_KEY / PROLINE_COMPANY_KEY.
"""
import argparse, datetime as dt, hashlib, json, logging, os, re, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from sreport.common import *   # noqa
from sreport import data, events, geocode, mapimg, proline, render

class ReportError(ValueError):
    """Bad input (missing address, bad date, ...)."""

def _parse_date(v):
    if v in (None, ""): return None
    if isinstance(v, dt.datetime): return v.date()
    if isinstance(v, dt.date): return v
    s = str(v).strip()
    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y", "%B %d, %Y", "%b %d, %Y"):
        try: return dt.datetime.strptime(s, fmt).date()
        except ValueError: pass
    raise ReportError(f"date of loss '{v}' is not a recognised date (use YYYY-MM-DD)")

def _safe(s): return re.sub(r"[^A-Za-z0-9._-]+", "_", s)[:80]

def generate_report(address=None, lat=None, lng=None, proline_project_id=None, claim_number=None, *,
                    carrier=None, homeowner=None, date_of_loss=None, years=3, fast=False, out_dir=None, label=None,
                    maps=3, make_pdf=True, proline_json=None, progress=None):
    """Generate a Property Storm History Report.

    address              property address (geocoded with the US Census geocoder) - required unless proline_project_id or lat/lng is given
    lat, lng             coordinates; if given, geocoding is skipped (address is still printed when supplied)
    proline_project_id   ProLine project id: address, claim number, carrier and homeowner are read from ProLine (read-only)
    claim_number         explicit claim number; overrides the one read from ProLine
    carrier, homeowner   explicit values; override ProLine
    date_of_loss         optional "reported date of loss" (YYYY-MM-DD); ProLine has no date-of-loss field
    years                look-back window (default 3)
    fast                 True = scan-first (MESH only on days with nearby SPC reports/warnings); default False = full MESH scan
    out_dir              output root (default storm-report/out); a sub-folder per report is created
    Returns dict: pdf_path, json_path, html_path, report_id, summary {...}, events [...], timing {...}
    """
    T0 = time.time()
    prog = progress or (lambda s: None)
    if not (address or proline_project_id or proline_json or (lat is not None and lng is not None)):
        raise ReportError("give an address, a ProLine project id, or lat/lng")
    dol = _parse_date(date_of_loss)

    P = {"homeowner": homeowner, "claim_number": claim_number, "carrier": carrier}
    pl = None
    if proline_project_id or proline_json:
        pl = proline.find_project(proline_project_id) if proline_project_id else proline.from_json(proline_json)
        for k in ("homeowner", "claim_number", "carrier"): P[k] = P[k] or pl.get(k)
        address = address or proline.one_line(pl)
        P["proline_project"] = pl.get("project_id")
        if not dol and pl.get("date_of_loss"): dol = _parse_date(pl.get("date_of_loss"))
    if not address and lat is not None: address = f"{float(lat):.5f}, {float(lng):.5f}"
    if not address: raise ReportError("no property address available")

    if lat is not None and lng is not None:
        g = {"lat": float(lat), "lon": float(lng), "source": "coordinates supplied by caller"}
    else:
        g = geocode.geocode(address)
    P.update(address=address, lat=g["lat"], lon=g["lon"], geo_source=g["source"] + (f"; matched \"{g['matched']}\"" if g.get("matched") else ""))
    prog(f"located: {P['lat']:.5f}, {P['lon']:.5f}")

    res = events.build(P["lat"], P["lon"], years=years, progress=prog, full_mesh_scan=not fast)
    ev = res["events"]
    now = dt.datetime.now(UTC)
    for e in ev:
        e["date_label"] = e["local_date"].strftime("%b %d, %Y").replace(" 0", " ")
        e["date_note"] = f"SPC day {e['spc_day'].strftime('%b %d').replace(' 0', ' ')}" if e["spc_day"] != e["local_date"] else ("radar-only" if e.get("radar_only") else "")
    top = sorted([e for e in ev if e["score"] >= 0.75], key=lambda e: -e["score"])[:3]
    for rank, e in enumerate(top): e["rank"] = rank + 1

    # reported date of loss: flag the listed event nearest to it (by local date, or by SPC day if closer)
    dol_info = None
    if dol:
        for e in ev: e["dol_nearest"] = False
        if ev:
            def gap(e): return min(abs((e["local_date"] - dol).days), abs((e["spc_day"] - dol).days))
            near = min(ev, key=lambda e: (gap(e), -e["score"]))
            near["dol_nearest"] = True
            dol_info = {"date": dol.isoformat(), "label": dol.strftime("%b %d, %Y").replace(" 0", " "), "nearest_event_date": near["date_label"],
                        "nearest_event_spc_day": str(near["spc_day"]), "days_apart": gap(near)}
        else:
            dol_info = {"date": dol.isoformat(), "label": dol.strftime("%b %d, %Y").replace(" 0", " "), "nearest_event_date": None, "days_apart": None}
        P["date_of_loss"] = dol_info["label"]

    rid = "SHR-" + now.astimezone(CT).strftime("%Y%m%d") + "-" + hashlib.sha1(address.lower().encode()).hexdigest()[:6].upper()
    stem = _safe(label) if label else rid + "-" + now.astimezone(CT).strftime("%H%M%S")
    odir = os.path.join(out_dir or os.path.join(ROOT, "out"), stem); os.makedirs(odir, exist_ok=True)
    top_map = None
    for k, e in enumerate(top[:maps]):
        grid, _ = data.load_mesh(e["spc_day"])
        path = os.path.join(odir, f"map_{e['spc_day']}.png")
        mapimg.render(P["lat"], P["lon"], grid, e["hail_reports"], e["wind_reports"], path)
        if k == 0: top_map = path
        else: e["map"] = path

    mesh_pts = [e["mesh"]["point"] for e in ev if e["mesh"]]
    hr = [e["max_hail_report_10"] for e in ev if e["max_hail_report_10"]]; wr = [e["max_wind_report_10"] for e in ev if e["max_wind_report_10"]]
    unavailable = sum(1 for e in ev if not e["mesh"])
    fmt_d = lambda d: d.strftime("%b %d, %Y").replace(" 0", " ")
    summary_txt = {"n_events": len(ev), "mesh_pt_max": f'{max(mesh_pts):.2f}"' if mesh_pts else "n/a",
                   "hail_rpt_max": f'{max(hr):.2f}"' if hr else "none", "wind_rpt_max": f"{max(wr)} mph" if wr else "none",
                   "n_contained": sum(len(e["warnings_contained"]) for e in ev),
                   "note": "Counts cover " + fmt_d(res["d0"]) + " to " + fmt_d(res["d1"]) + (f". MESH was unavailable for {unavailable} event day(s)." if unavailable else ".")}
    data_through = fmt_d(now.astimezone(CT))
    period = f"{fmt_d(res['d0'])} through {data_through}"
    ctx = {"property": P, "events": ev, "top": top, "top_map": top_map, "summary": summary_txt, "generated_at": now, "report_id": rid,
           "period": period, "data_through": data_through, "counts": res["counts"], "full_mesh_scan": not fast, "dol": dol_info}
    html_path = os.path.join(odir, "report.html")
    open(html_path, "w").write(render.build_html(ctx))
    pdf_path = os.path.join(odir, stem + ".pdf")
    if make_pdf:
        render.to_pdf(html_path, pdf_path, footer_left=f"Waggoner Roofing &amp; Restorations LLC &middot; Property Storm History Report &middot; {render.E(address)} &middot; {rid}")

    ev_json = [{"local_date": str(e["local_date"]), "spc_day": str(e["spc_day"]), "type": e["type"], "radar_only": bool(e.get("radar_only")),
                "score": e["score"], "highlighted": e in top, "mesh": e["mesh"], "mesh_error": e["mesh_info"].get("error"),
                "max_hail_report_10in": e["max_hail_report_10"], "max_wind_report_10mph": e["max_wind_report_10"],
                "n_reports_within_10mi": len(e["reports"]), "warnings_containing_property": [w["product_id"] for w in e["warnings_contained"]],
                "nearest_report": {k: e["nearest_report"][k] for k in ("kind", "dist_mi", "dir")} if e["nearest_report"] else None,
                "nearest_to_date_of_loss": bool(e.get("dol_nearest"))} for e in ev]
    summary = {"report_id": rid, "address": address, "lat": P["lat"], "lng": P["lon"], "period_start": str(res["d0"]), "period_end": str(res["d1"]),
               "claim_number": P.get("claim_number"), "carrier": P.get("carrier"), "homeowner": P.get("homeowner"), "proline_project_id": P.get("proline_project"),
               "date_of_loss": dol_info, "event_count": len(ev), "radar_only_event_count": sum(1 for e in ev if e.get("radar_only")),
               "highlighted_events": [e["date_label"] for e in top], "max_mesh_at_property_in": max(mesh_pts) if mesh_pts else None,
               "max_spc_hail_report_10mi_in": max(hr) if hr else None, "max_spc_wind_report_10mi_mph": max(wr) if wr else None,
               "warnings_containing_property": summary_txt["n_contained"], "mesh_unavailable_days": unavailable,
               "scan_mode": "full_mesh_scan" if not fast else "scan_first", "mesh_days_checked": res["counts"]["candidate_days"]}
    json_path = os.path.join(odir, "events.json")
    json.dump({**summary, "generated_at": now.isoformat(), "timing": res["timing"], "events": ev_json}, open(json_path, "w"), indent=1, default=str)
    return {"pdf_path": pdf_path if make_pdf else None, "json_path": json_path, "html_path": html_path, "output_dir": odir, "report_id": rid,
            "summary": summary, "events": ev_json, "runtime_s": round(time.time() - T0, 1)}

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--address"); ap.add_argument("--proline-project"); ap.add_argument("--proline-json")
    ap.add_argument("--years", type=int, default=3); ap.add_argument("--out", default=os.path.join(ROOT, "out"))
    ap.add_argument("--lat", type=float); ap.add_argument("--lon", type=float); ap.add_argument("--lng", type=float)
    ap.add_argument("--homeowner"); ap.add_argument("--claim"); ap.add_argument("--carrier")
    ap.add_argument("--label", help="output file name stem")
    ap.add_argument("--maps", type=int, default=3, help="max number of per-event maps (top events)")
    ap.add_argument("--no-pdf", action="store_true")
    ap.add_argument("--fast", action="store_true", help="scan-first mode: MESH only for days with an SPC report or NWS warning near the property (faster on a cold cache, but misses radar-only hail days)")
    ap.add_argument("--date-of-loss", help="reported date of loss YYYY-MM-DD (ProLine has no date-of-loss field; pass it explicitly)")
    ap.add_argument("--result-json", help="also write the returned JSON (pdf path + summary) to this path")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    T0 = time.time()
    def prog(s): print(f"[{time.time() - T0:6.1f}s] {s}", flush=True)
    try:
        r = generate_report(address=a.address, lat=a.lat, lng=a.lng if a.lng is not None else a.lon, proline_project_id=a.proline_project,
                            claim_number=a.claim, carrier=a.carrier, homeowner=a.homeowner, date_of_loss=a.date_of_loss, years=a.years, fast=a.fast,
                            out_dir=a.out, label=a.label, maps=a.maps, make_pdf=not a.no_pdf, proline_json=a.proline_json, progress=prog)
    except ReportError as e:
        ap.error(str(e))
    if a.result_json: json.dump(r, open(a.result_json, "w"), indent=1, default=str)
    print(f"DONE: {r['summary']['event_count']} events ({r['summary']['radar_only_event_count']} radar-only); PDF: {r['pdf_path']}")
    print("TOTAL_SECONDS", r["runtime_s"])

if __name__ == "__main__":
    main()
