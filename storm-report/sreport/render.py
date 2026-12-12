"""HTML -> PDF (headless Chrome via Playwright)."""
import base64, datetime as dt, html, os
from .common import *   # noqa

E = lambda s: html.escape(str(s if s is not None else ""))
LOGO = os.path.join(ROOT, "assets", "logo.png")
CO_NAME = "Waggoner Roofing &amp; Restorations LLC"
CO_ADDR = "25311 Kingsland Blvd, Suite 110, Katy, TX 77494"

def b64(path):
    return "data:image/png;base64," + base64.b64encode(open(path, "rb").read()).decode()

def inch(v, na="n/a"):
    if v is None: return na
    return f'{v:.2f}"' if v else '0.00"'
def hail_txt(v): return f'{v:.2f}"'.replace("0.00", "0.00")
def mph(v): return f"{v} mph" if v else "speed not reported"

def fmt_ct(t, fmt="%b %d, %Y, %I:%M %p"):
    t = t.astimezone(CT); return t.strftime(fmt).replace(" 0", " ") + " " + t.tzname()
def tshort(t):
    t = t.astimezone(CT); return t.strftime("%I:%M %p").lstrip("0") + " " + t.tzname()

WTYPE = {"SV": "Severe Thunderstorm Warning", "TO": "Tornado Warning"}
def warn_line(w):
    tags = []
    if w.get("max_hail_in") is not None: tags.append(f'hail tag {w["max_hail_in"]:.2f}"')
    if w.get("max_wind_mph") is not None: tags.append(f'wind tag {w["max_wind_mph"]} mph')
    if w.get("tornado_tag"): tags.append(f'tornado tag: {w["tornado_tag"].lower()}')
    return (f'{WTYPE.get(w["phenomena"], w["phenomena"])} ({w["wfo"]}) {tshort(w["issued_dt"])} to {tshort(w["expires_dt"])}'
            + (f' ({"; ".join(tags)})' if tags else ""))
def warn_short(w):
    return f'{"TOR" if w["phenomena"] == "TO" else "SVR"} {tshort(w["issued_dt"])}-{tshort(w["expires_dt"])}'.replace(" CST", "").replace(" CDT", "") + f" {w['issued_dt'].astimezone(CT).tzname()}"

def mag(r):
    if r["kind"] == "hail": return f'{r["size_in"]:.2f}"'
    return f'{r["speed_mph"]} mph' if r.get("speed_mph") else "not given"

def rpt_txt(r):
    if r["kind"] == "hail": return f'Hail {r["size_in"]:.2f}"'
    return f'Wind {r["speed_mph"]} mph' if r.get("speed_mph") else "Wind damage (speed not given)"

def css():
    return """
@page { size: Letter; margin: 0.55in 0.6in 0.7in 0.6in; }
* { box-sizing: border-box; }
body { font-family: 'DejaVu Sans', 'Liberation Sans', Arial, sans-serif; color: #222; font-size: 8.8pt; line-height: 1.38; margin: 0; }
h1 { font-size: 21pt; margin: 0 0 2pt 0; color: #1c1c1c; letter-spacing: .2pt; }
h2 { page-break-after: avoid; font-size: 12pt; margin: 16pt 0 5pt 0; padding-bottom: 3pt; border-bottom: 2px solid #c9953a; color: #1c1c1c; }
h3 { font-size: 9.6pt; margin: 0 0 3pt 0; }
.hdr { display: flex; justify-content: space-between; align-items: center; border-bottom: 3px solid #c9953a; padding-bottom: 8pt; margin-bottom: 10pt; }
.hdr img { height: 62pt; }
.hdr .co { text-align: right; font-size: 8.6pt; color: #444; }
.hdr .co b { font-size: 10.5pt; color: #1c1c1c; }
.sub { color: #555; font-size: 9.5pt; margin-bottom: 8pt; }
table { border-collapse: collapse; width: 100%; }
td, th { vertical-align: top; }
.meta td { padding: 2.4pt 6pt 2.4pt 0; border-bottom: 1px solid #e6e6e6; }
.meta td.k { width: 108pt; color: #555; font-weight: bold; }
.grid2 { display: flex; gap: 14pt; }
.grid2 > div { flex: 1; }
.kpis { display: flex; gap: 8pt; margin: 8pt 0 2pt 0; }
.kpi { flex: 1; border: 1px solid #d9d9d9; border-left: 4px solid #c9953a; padding: 5pt 7pt; background: #fafafa; }
.kpi .n { font-size: 13.5pt; font-weight: bold; color: #1c1c1c; }
.kpi .l { font-size: 7.4pt; color: #555; text-transform: uppercase; letter-spacing: .3pt; }
.claimbox { margin: 8pt 0; padding: 6pt 9pt; background: #f6f1e6; border: 1px solid #d8c18f; }
.sum th { background: #2b2b2b; color: #fff; text-align: left; padding: 4pt 5pt; font-size: 7.8pt; }
.sum td { padding: 3.5pt 5pt; border-bottom: 1px solid #e1e1e1; font-size: 8pt; }
.sum tr.hl td { background: #fff3d6; }
.sum tr:nth-child(even):not(.hl) td { background: #fafafa; }
.sum { page-break-inside: auto; } .sum tr { page-break-inside: avoid; }
.tag.dol { background: #555; } .tag { display: inline-block; padding: 0 4pt; border-radius: 2pt; font-size: 7pt; background: #c9953a; color: #fff; font-weight: bold; vertical-align: 1pt; }
.card { border: 1px solid #d9d9d9; border-left: 4px solid #c9953a; padding: 6pt 9pt; margin-bottom: 6pt; page-break-inside: avoid; background: #fffdf8; }
.ev { border: 1px solid #d9d9d9; padding: 6pt 9pt; margin-bottom: 8pt; page-break-inside: avoid; }
.ev.hl { border-left: 4px solid #c9953a; }
.ev h3 { display: flex; justify-content: space-between; }
.mini th { text-align: left; font-size: 7.4pt; color: #555; border-bottom: 1px solid #bbb; padding: 2pt 4pt; }
.mini td { font-size: 7.9pt; padding: 2pt 4pt; border-bottom: 1px solid #eee; }
.facts { display: flex; flex-wrap: wrap; gap: 3pt 16pt; margin: 2pt 0 4pt 0; font-size: 8.3pt; }
.facts span b { color: #333; }
.src { font-size: 7pt; color: #666; word-break: break-all; margin-top: 3pt; }
.map { width: 100%; border: 1px solid #aaa; }
.cap { font-size: 7.6pt; color: #555; margin: 2pt 0 6pt 0; }
.meth p, .meth li { font-size: 8.3pt; margin: 3pt 0; }
.meth ul { margin: 2pt 0 4pt 14pt; padding: 0; }
.disc { margin-top: 10pt; padding: 7pt 9pt; border: 1px solid #999; background: #f4f4f4; font-size: 8.2pt; page-break-inside: avoid; }
code { font-family: 'DejaVu Sans Mono', monospace; font-size: 7.2pt; word-break: break-all; }
.muted { color: #777; }
"""

def build_html(ctx):
    P = ctx["property"]; ev = ctx["events"]; top = ctx["top"]; top_ids = {e["spc_day"] for e in top}
    now = ctx["generated_at"]
    L = []
    a = L.append
    a(f"<html><head><meta charset='utf-8'><style>{css()}</style></head><body>")
    a(f"<div class='hdr'><img src='{b64(LOGO)}'><div class='co'><b>{CO_NAME}</b><br>{CO_ADDR}<br>waggonerroofing.com</div></div>")
    a("<h1>Property Storm History Report</h1>")
    a(f"<div class='sub'>Hail and wind history for the property below, {E(ctx['period'])} &middot; Report ID {E(ctx['report_id'])}</div>")
    # property block
    rows = [("Property address", E(P["address"])),
            ("Coordinates", f'{P["lat"]:.5f}, {P["lon"]:.5f} <span class="muted">(geocoded: {E(P["geo_source"])})</span>')]
    if P.get("homeowner"): rows.append(("Homeowner", E(P["homeowner"])))
    rows.append(("Report date", E(now.astimezone(CT).strftime("%B %d, %Y").replace(" 0", " ")) + f' <span class="muted">(data through {E(ctx["data_through"])})</span>'))
    rows.append(("Period covered", E(ctx["period"])))
    left = "".join(f"<tr><td class='k'>{k}</td><td>{v}</td></tr>" for k, v in rows)
    a(f"<table class='meta'>{left}</table>")
    if P.get("claim_number") or P.get("carrier") or P.get("date_of_loss"):
        a("<div class='claimbox'><table class='meta' style='margin:0'>")
        if P.get("claim_number"): a(f"<tr><td class='k' style='border:0'>Claim #</td><td style='border:0'><b>{E(P['claim_number'])}</b></td></tr>")
        if P.get("carrier"): a(f"<tr><td class='k' style='border:0'>Insurance carrier</td><td style='border:0'>{E(P['carrier'])}</td></tr>")
        if P.get("date_of_loss"): a(f"<tr><td class='k' style='border:0'>Reported date of loss</td><td style='border:0'>{E(P['date_of_loss'])}</td></tr>")
        a("</table></div>")
    # KPIs
    S = ctx["summary"]
    a("<div class='kpis'>")
    for n, l in ((S["n_events"], "Events within 10 mi"), (S["mesh_pt_max"], "Highest MESH at property"),
                 (S["hail_rpt_max"], "Largest SPC hail report ≤10 mi"), (S["wind_rpt_max"], "Highest SPC wind report ≤10 mi"),
                 (S["n_contained"], "NWS warnings containing property")):
        a(f"<div class='kpi'><div class='n'>{n}</div><div class='l'>{l}</div></div>")
    a("</div>")
    a(f"<p class='muted' style='font-size:7.6pt;margin:3pt 0'>{E(S['note'])}</p>")

    # significant events
    a("<h2>Most significant events</h2>")
    if not top:
        a("<p>No events in the period met the criteria used to highlight events (see Methodology).</p>")
    for i, e in enumerate(top, 1):
        a("<div class='card'>" + event_headline(e, i) + "</div>")

    # summary table
    a("<h2>Event summary</h2>")
    if not ev:
        a("<p>No hail or wind events were identified within 10 miles of the property in the period covered.</p>")
    else:
        a("<table class='sum'><tr><th>Date (CT)</th><th>Event</th><th>MESH hail at property</th><th>MESH max within 1 / 3 / 10 mi</th><th>Nearest SPC report</th><th>NWS warning(s) whose polygon contained the address</th></tr>")
        for e in ev:
            m = e["mesh"]
            if m: mp = inch(m["point"]); mm = " / ".join(inch(m[f"max_{r}"]) for r in (1, 3, 10))
            else: mp = mm = "MESH n/a"
            nr = e["nearest_report"]
            nrt = f'{rpt_txt(nr)}, {nr["dist_mi"]:.1f} mi {nr["dir"]}' if nr else "none within 10 mi"
            wt = "<br>".join(E(warn_line(w)) for w in e["warnings_contained"]) or "none"
            cls = " class='hl'" if e["spc_day"] in top_ids else ""
            dolm = " <span class='tag dol'>Reported date of loss</span>" if e.get("dol_nearest") else ""
            star = " <span class='tag'>TOP</span>" if e["spc_day"] in top_ids else ""
            a(f"<tr{cls}><td><b>{E(e['date_label'])}</b>{('<br><span class=muted>' + E(e['date_note']) + '</span>') if e['date_note'] else ''}{star}{dolm}</td><td>{E(e['type'])}</td><td>{mp}</td><td>{mm}</td><td>{nrt}</td><td>{wt}</td></tr>")
        a("</table>")
        a("<div class='cap'>MESH = NOAA MRMS Maximum Estimated Size of Hail (radar-derived, ~1 km grid). “MESH hail at property” is the value in the grid cell containing the geocoded address. "
          "SPC = NOAA Storm Prediction Center storm reports. Event dates are Central Time local dates of the first report or warning (the SPC day is shown when it differs, e.g. after midnight local time); radar-only events show the SPC day. Each event covers one SPC reporting day (12:00 UTC to 12:00 UTC). "
          "TOP = highlighted event (see Methodology).</div>")

    if ctx.get("top_map"):
        t0 = top[0]
        a("<div style='page-break-inside:avoid'><h2>Map of the most significant event</h2>")
        a(f"<img class='map' src='{ctx['top_map']}'><div class='cap'>Figure 1. Property location and MESH radar-estimated hail swath for the {E(t0['date_label'])} event (SPC day {E(str(t0['spc_day']))}), "
          "with SPC hail (circles) and wind (diamonds) reports within the map window. MESH is a radar-derived estimate (see Disclaimer).</div></div>")
    # details
    a("<h2>Event details</h2>")
    for e in ev:
        a(event_detail(e, e["spc_day"] in top_ids, ctx))

    a(methodology(ctx))
    a("</body></html>")
    return "\n".join(L)

def event_headline(e, i):
    m = e["mesh"]
    bits = []
    if m: bits.append(f"MESH at property <b>{inch(m['point'])}</b>; max within 1 / 3 / 10 mi: {inch(m['max_1'])} / {inch(m['max_3'])} / {inch(m['max_10'])}")
    if e["max_hail_report_10"]: bits.append(f"largest SPC hail report within 10 mi: <b>{e['max_hail_report_10']:.2f}\"</b>")
    if e["max_wind_report_10"]: bits.append(f"highest SPC wind report within 10 mi: <b>{e['max_wind_report_10']} mph</b>")
    nr = e["nearest_report"]
    if nr: bits.append(f"nearest report: {E(rpt_txt(nr))}, {nr['dist_mi']:.1f} mi {nr['dir']}")
    if e["warnings_contained"]: bits.append(f"{len(e['warnings_contained'])} NWS warning polygon(s) contained the address")
    return f"<h3>{i}. {E(e['date_label'])} &mdash; {E(e['type'])}</h3><div>" + "; ".join(bits) + ".</div>"

def event_detail(e, hl, ctx):
    m = e["mesh"]; info = e["mesh_info"]
    out = []; a = out.append
    a(f"<div class='ev{' hl' if hl else ''}'><h3><span>{E(e['date_label'])} &mdash; {E(e['type'])}</span><span class='muted'>SPC day {E(str(e['spc_day']))}</span></h3>")
    facts = []
    if m:
        facts.append(f"<span><b>MESH at property:</b> {inch(m['point'])}</span>")
        facts.append(f"<span><b>MESH max within 1 / 3 / 10 mi:</b> {inch(m['max_1'])} / {inch(m['max_3'])} / {inch(m['max_10'])}</span>")
        at = m.get("max_10_at")
        if at and m["max_10"] > 0: facts.append(f"<span><b>10-mi MESH max located:</b> {at['dist_mi']} mi {at['dir']}</span>")
    else:
        facts.append(f"<span><b>MESH:</b> not available ({E(info.get('error', 'no data'))})</span>")
    facts.append(f"<span><b>First report / warning:</b> {E(fmt_ct(e['first_time'])) if e['first_time'] else 'none (radar-estimate only; no SPC report or NWS warning near property)'}</span>")
    a("<div class='facts'>" + "".join(facts) + "</div>")
    if e.get("map"): a(f"<img class='map' src='{e['map']}'><div class='cap'>MESH swath, SPC reports and rings (1, 3, 10 mi) for {E(e['date_label'])}.</div>")
    if e["reports"]:
        a("<table class='mini'><tr><th>Time (CT)</th><th>Type</th><th>Magnitude</th><th>Distance / direction</th><th>Location (as reported to SPC)</th><th>Remarks (SPC)</th></tr>")
        for r in e["reports"]:
            rem = (r["remarks"] or "")[:150]
            a(f"<tr><td>{E(tshort(r['time_dt']))}</td><td>{'Hail' if r['kind']=='hail' else 'Wind'}</td>"
              f"<td>{E(mag(r))}</td>"
              f"<td>{r['dist_mi']:.1f} mi {r['dir']}</td><td>{E(r['location'])}, {E(r['county'])} Co., {E(r['state'])}</td><td>{E(rem)}</td></tr>")
        a("</table>")
    else:
        a("<div class='muted'>No SPC hail or wind reports within 10 miles on this SPC day.</div>")
    if e["warnings_contained"]:
        a("<div style='margin-top:4pt'><b>NWS warning polygons containing the address:</b><ul style='margin:2pt 0 2pt 14pt;padding:0'>")
        for w in e["warnings_contained"]:
            a(f"<li>{E(warn_line(w))} &mdash; product <code>{E(w['product_id'])}</code></li>")
        a("</ul></div>")
    other = [w for w in e["warnings_near"] if not w["contains"]]
    if other:
        a(f"<div class='muted' style='margin-top:2pt'>{len(other)} additional NWS warning polygon(s) intersected the 10-mile area but did not contain the address.</div>")
    src = [f"MESH: {info.get('source_url','')}"]
    if e["reports"] or True: src.append(f"SPC: https://www.spc.noaa.gov/climo/reports/{e['spc_day']:%y%m%d}_rpts_filtered_hail.csv and ..._wind.csv")
    a("<div class='src'>Sources &mdash; " + E(" | ".join(src)) + ("<br>Note: provisional grid (SPC day in progress)." if info.get("provisional") else "") + "</div></div>")
    return "".join(out)

def methodology(ctx):
    full = ctx.get("full_mesh_scan")
    n_days = ctx['counts']['candidate_days']; n_all = ctx['counts']['days_scanned']
    rule = ("A day with no SPC hail/wind report within 10 miles and no NWS warning polygon containing the address (a \"radar&#8209;only\" day) is listed only if MESH was at least 0.75 in. within 3 miles of the property, or at least 0.50 in. at the property. ")
    sel = (("MESH grids were retrieved for every day in the period (" + str(n_days) + " days), so radar-only hail days are included. " if full else
            "Scan-first mode: MESH grids were retrieved only for SPC days with at least one SPC hail/wind report or one NWS warning polygon intersecting the 10-mile area (" + str(n_days) + " of " + str(n_all) + " days). ") +
           "A day is listed when an SPC hail/wind report was within 10 miles of the property, or a warning polygon contained the address. " + rule +
           ("" if full else "In scan-first mode, radar-only days are not examined and therefore not listed."))
    now = ctx["generated_at"].astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")
    return f"""
<h2>Data sources and methodology</h2>
<div class='meth'>
<p><b>Scope.</b> Hail and wind events within 10 miles of the geocoded property, {E(ctx['period'])}. Data retrieved {now}. Wind is not modeled at the property; wind information is limited to SPC ground reports and NWS warning tags.</p>
<ul>
<li><b>Hail estimate (MESH).</b> NOAA Multi-Radar/Multi-Sensor System (MRMS) <i>Maximum Estimated Size of Hail</i>, product <code>MESH_Max_1440min</code> (24-hour maximum, 0.01&deg; grid, about 1 km), derived from NEXRAD radar and model temperature data. For each SPC reporting day (12:00 UTC to 12:00 UTC), the file stamped 12:00:00 UTC of the following day is used. Retrieved from the Iowa State University / Iowa Environmental Mesonet MRMS archive: <code>https://mtarchive.geol.iastate.edu/YYYY/MM/DD/mrms/ncep/MESH_Max_1440min/MESH_Max_1440min_00.50_YYYYMMDD-120000.grib2.gz</code> (NOAA live server: <code>https://mrms.ncep.noaa.gov/2D/MESH_Max_1440min/</code>). MESH at the property is the value of the grid cell nearest the geocoded point; the 1 / 3 / 10-mile values are the maximum over grid cells whose centers lie within that distance.</li>
<li><b>Ground reports.</b> NOAA/NWS Storm Prediction Center (SPC) daily filtered storm reports: <code>https://www.spc.noaa.gov/climo/reports/YYMMDD_rpts_filtered_hail.csv</code> and <code>..._wind.csv</code>. Hail size is reported in inches; wind in mph (measured or estimated; "not given" means damage was reported without a speed). SPC applies its own filtering to these files, and reports that SPC did not publish are not included. Distance and direction are great-circle values from the geocoded property to the report location as given to SPC, which may be approximate.</li>
<li><b>Warnings.</b> NWS Severe Thunderstorm and Tornado Warning storm-based polygons (as issued) from the Iowa Environmental Mesonet VTEC archive: <code>https://mesonet.agron.iastate.edu/api/1/vtec/sbw_interval.geojson</code> (NWS offices HGX, EWX, LCH). A warning is listed when its issuance polygon contains the geocoded address. Hail/wind/tornado "tags" are the forecaster-stated threat values in the warning text (<code>https://mesonet.agron.iastate.edu/api/1/nwstext/&lt;product id&gt;</code>), not observations. Later updates to a warning polygon are not evaluated.</li>
<li><b>Geocoding.</b> U.S. Census Bureau Geocoder (<code>https://geocoding.geo.census.gov/geocoder/</code>); the coordinates shown above are those returned for the address on this report. Geocoding error of tens of meters is possible.</li>
<li><b>Event selection.</b> {sel}</li>
<li><b>Highlighted (TOP) events.</b> Up to three events with the highest score, where score is the greatest of: MESH at the property; 0.9 &times; MESH max within 1 mile; largest SPC hail report within 3 miles (inches); highest SPC wind report within 3 miles divided by 58 mph; plus 0.05 if a warning contained the address. Events scoring below 0.75 are not highlighted. Highlighting is an organizational aid and not a finding of any effect on the property.</li>
<li><b>Time.</b> Times are shown in U.S. Central Time (CST/CDT); source times are UTC.</li>
</ul>
<p class='muted'>Reference hail sizes (inches): 0.75 penny, 1.00 quarter, 1.25 half dollar, 1.50 ping-pong ball, 1.75 golf ball, 2.00 hen egg, 2.50 tennis ball, 2.75 baseball, 4.00 softball.</p>
</div>
<div class='disc'><b>Disclaimer.</b> MESH values are radar-derived estimates of the maximum hail size that may have occurred in a roughly 1 km grid cell; they are not direct measurements and can differ from hail observed at a specific location. SPC and NWS information consists of reports submitted to, and warnings issued by, the National Weather Service; ground reports are as submitted and may be approximate in time and location. This report documents weather data for the location named above. It does not state whether hail or wind affected, damaged, or is covered at the property, and it is not an inspection, an engineering opinion, or a coverage determination.</div>
"""

def to_pdf(html_path, pdf_path, footer_left):
    from playwright.sync_api import sync_playwright
    footer = ("<div style=\"width:100%;font-size:7px;color:#666;padding:0 0.6in;display:flex;justify-content:space-between;font-family:Arial,sans-serif\">"
              f"<span>{footer_left}</span><span>Page <span class='pageNumber'></span> of <span class='totalPages'></span></span></div>")
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"])
        pg = b.new_page()
        pg.goto("file://" + os.path.abspath(html_path))
        pg.pdf(path=pdf_path, format="Letter", print_background=True, display_header_footer=True, header_template="<div></div>",
               footer_template=footer, margin={"top": "0.55in", "bottom": "0.7in", "left": "0.6in", "right": "0.6in"})
        b.close()
