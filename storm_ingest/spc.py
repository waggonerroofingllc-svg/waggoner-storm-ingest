"""NOAA SPC filtered storm reports (hail / wind) for one SPC convective day, clipped to the service bbox."""
import csv, datetime as dt, io, logging
from . import config, http
from .mrms import spc_day_window, UTC

log = logging.getLogger("storm.spc")

def reports(day, kind):
    """kind = 'hail' | 'wind'. Returns list of dicts (time is tz-aware UTC)."""
    assert kind in ("hail", "wind")
    start, end = spc_day_window(day)
    url = f"{config.SPC_BASE}/{day:%y%m%d}_rpts_filtered_{kind}.csv"
    r = http.get(url, allow_404=True)
    if r.status_code == 404:
        log.info("no SPC %s file for %s (404)", kind, day); return [], url
    out = []
    for row in csv.DictReader(io.StringIO(r.text)):
        try:
            lat, lon = float(row["Lat"]), float(row["Lon"])
            if not (config.LAT0 <= lat <= config.LAT1 and config.LON0 <= lon <= config.LON1): continue
            hhmm = row["Time"].zfill(4)
            d = day + dt.timedelta(days=1) if int(hhmm) < 1200 else day          # SPC day is 12Z-12Z
            t = dt.datetime(d.year, d.month, d.day, int(hhmm[:2]), int(hhmm[2:]), tzinfo=UTC)
            if not (start <= t < end): continue
            rec = {"time": t, "location": row["Location"].strip(), "county": row["County"].strip(), "state": row["State"].strip(),
                   "lat": lat, "lon": lon, "remarks": row["Comments"].strip(), "source_url": url}
            if kind == "hail":
                rec["size_in"] = round(int(row["Size"]) / 100, 2)
            else:
                sp = row["Speed"].strip()
                rec["speed_mph"] = int(sp) if sp.isdigit() else None      # UNK = damage-only report
            out.append(rec)
        except (KeyError, ValueError) as e:
            log.warning("skipping bad SPC row %r: %s", row, e)
    return out, url
