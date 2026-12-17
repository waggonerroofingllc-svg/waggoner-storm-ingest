"""Configuration. Everything secret comes from the environment; nothing is hard-coded."""
import os

# Houston service-area bbox: lon0,lat0,lon1,lat1 (override with STORM_BBOX). Default = about 100 mi around downtown Houston (29.76, -95.37),
# the same box the 2021-2026 backfill used. (It was the smaller -96.6,28.9,-94.5,30.6 greater-Houston box until 2026-12-12.)
BBOX = tuple(float(x) for x in os.environ.get("STORM_BBOX", "-97.05,28.3,-93.7,31.25").split(","))
LON0, LAT0, LON1, LAT1 = BBOX

SOURCE_LABEL = "MRMS MESH + SPC"       # storm_events.source (unique with event_date)
MM_PER_IN = 25.4
MIN_HAIL_IN = 0.75                      # smallest swath band / event trigger
# MESH cells (~0.4 sq mi each) >= 0.75" in the box needed to open an event from radar alone. Was 1; raised to 10 (~4 sq mi)
# on 2026-12-16 so isolated 1-9 pixel MESH speckles don't become storm days (SPC hail/wind reports still open an event).
MIN_EVENT_CELLS = int(os.environ.get("MIN_EVENT_CELLS", "10"))

# hail size bands in inches (nested, cumulative "area with hail >= x")
HAIL_BANDS = [0.75, 1.00, 1.25, 1.50, 1.75, 2.00, 2.50]
# Optional 0.50" band - PREPARED BUT OFF. The deployed staff map colors anything below 0.75 as the 0.75" penny band and
# labels it "penny", and the customer-hit / property-history logic treats every stored band as a hit, so only turn this on
# (STORM_BAND_050=1) together with a storm-map deploy that adds a 0.50" legend color and a review of report wording.
if os.environ.get("STORM_BAND_050") == "1":
    HAIL_BANDS = [0.50] + HAIL_BANDS

MRMS_LIVE_BASE = os.environ.get("MRMS_LIVE_BASE", "https://mrms.ncep.noaa.gov/2D")
MRMS_ARCHIVE_BASE = os.environ.get("MRMS_ARCHIVE_BASE", "https://mtarchive.geol.iastate.edu")
# NOAA Open Data Dissemination copy of MRMS on AWS (public, no key; CONUS products since Oct 2020). Tried before the Iowa archive.
MRMS_AWS_BASE = os.environ.get("MRMS_AWS_BASE", "https://noaa-mrms-pds.s3.amazonaws.com/CONUS")
SPC_BASE = os.environ.get("SPC_BASE", "https://www.spc.noaa.gov/climo/reports")
WFOS = [w for w in os.environ.get("STORM_WFOS", "HGX,EWX,LCH").split(",") if w]     # NWS offices covering the bbox
IEM_BASE = os.environ.get("IEM_BASE", "https://mesonet.agron.iastate.edu")

USER_AGENT = os.environ.get("STORM_USER_AGENT", "waggoner-storm-ingest/1.0 (contact: tyler@waggonerroofing.com)")
CACHE_DIR = os.environ.get("STORM_CACHE_DIR", os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "cache"))

# minimum seconds between requests per host (be polite; the Iowa archive 429s if hammered)
HOST_MIN_INTERVAL = {"mtarchive.geol.iastate.edu": float(os.environ.get("ARCHIVE_MIN_INTERVAL", "2.0")),
                     "mesonet.agron.iastate.edu": 0.5, "mrms.ncep.noaa.gov": 0.1, "noaa-mrms-pds.s3.amazonaws.com": 0.1, "www.spc.noaa.gov": 0.3}
DEFAULT_MIN_INTERVAL = 0.2
