"""MRMS MESH access: live NCEP server (tiled hourly maxima for the current SPC day) and Iowa State archive (exact 24 h max)."""
import datetime as dt, gzip, logging, os, re, tempfile
from dataclasses import dataclass, field
import numpy as np
import pygrib
from . import config, http

log = logging.getLogger("storm.mrms")
UTC = dt.timezone.utc
LIST_RE = re.compile(r'href="MRMS_(MESH_Max_\d+min)_00\.50_(\d{8}-\d{6})\.grib2\.gz"')   # skips the *.latest.* alias

@dataclass
class Grid:
    inch: np.ndarray            # MESH inches, rows ascending latitude, 0 where no data
    lat: np.ndarray
    lon: np.ndarray
    valid: dt.datetime          # valid time of (latest) source grid, UTC

@dataclass
class MeshResult:
    grid: Grid
    product: str                # text stored in hail_swaths.source_product
    urls: list = field(default_factory=list)
    gaps: list = field(default_factory=list)
    latest_60min_max_in: float = 0.0     # recent hail activity indicator (last hour, bbox)
    final: bool = False                  # True when the grid is the exact SPC-day 24 h max

def spc_day_window(day):
    start = dt.datetime(day.year, day.month, day.day, 12, tzinfo=UTC)
    return start, start + dt.timedelta(days=1)

def spc_day_of(now):
    """SPC convective day containing 'now' (12Z -> 12Z)."""
    return (now - dt.timedelta(hours=12)).date()

# ---------------------------------------------------------------- decoding
def decode(gz_bytes):
    raw = gzip.decompress(gz_bytes)
    with tempfile.NamedTemporaryFile(suffix=".grib2") as f:
        f.write(raw); f.flush()
        g = pygrib.open(f.name)[1]
        # pygrib uses 0-360 longitudes for this grid
        vals, lats, lons = g.data(lat1=config.LAT0 - .05, lat2=config.LAT1 + .05,
                                  lon1=config.LON0 + 360 - .05, lon2=config.LON1 + 360 + .05)
        valid = g.validDate.replace(tzinfo=UTC)
    lons = np.where(lons > 180, lons - 360, lons)
    vals = np.ma.filled(np.ma.masked_less(vals, 0), 0.0)        # -3 / -1 = no coverage / no data
    if lats[0, 0] > lats[-1, 0]:
        vals, lats = vals[::-1], lats[::-1]
    return Grid((vals / config.MM_PER_IN).astype(np.float32), lats[:, 0].copy(), lons[0, :].copy(), valid)

def _cache_path(name):
    os.makedirs(os.path.join(config.CACHE_DIR, "mesh"), exist_ok=True)
    return os.path.join(config.CACHE_DIR, "mesh", name.replace(".grib2.gz", ".npz"))

def fetch_grid(url, cache=True):
    """Download+decode one grid; immutable timestamped files are cached as clipped .npz."""
    name = url.rsplit("/", 1)[-1]
    cp = _cache_path(name)
    if cache and os.path.exists(cp):
        z = np.load(cp)
        return Grid(z["inch"], z["lat"], z["lon"], dt.datetime.fromisoformat(str(z["valid"])))
    r = http.get(url, allow_404=True)
    if r.status_code == 404: return None
    g = decode(r.content)
    if cache:
        np.savez_compressed(cp, inch=g.inch, lat=g.lat, lon=g.lon, valid=np.array(g.valid.isoformat()))
    return g

# ---------------------------------------------------------------- live server
def live_listing(product):
    r = http.get(f"{config.MRMS_LIVE_BASE}/{product}/")
    out = []
    for m in LIST_RE.finditer(r.text):
        t = dt.datetime.strptime(m.group(2), "%Y%m%d-%H%M%S").replace(tzinfo=UTC)
        out.append((t, f"MRMS_{m.group(1)}_00.50_{m.group(2)}.grib2.gz"))
    out.sort()
    return out

def live_url(product, fname): return f"{config.MRMS_LIVE_BASE}/{product}/{fname}"

def _nearest(listing, target, tol_s):
    best = min(listing, key=lambda x: abs((x[0] - target).total_seconds()), default=None)
    if best and abs((best[0] - target).total_seconds()) <= tol_s: return best
    return None

def current_day_grid(day, now):
    """Provisional swath grid for the SPC day in progress: max of hourly MESH_Max_60min tiles that tile
    12Z..now exactly (immutable hourly tiles are cached), plus the newest 60-min file for the partial hour."""
    start, end = spc_day_window(day)
    now = min(now, end)
    elapsed = now - start
    gaps, urls, grids = [], [], []
    if elapsed <= dt.timedelta(minutes=30):
        ls = live_listing("MESH_Max_30min"); prod = "MESH_Max_30min"
        if not ls: raise http.HttpError("empty MESH_Max_30min listing")
        tiles = [ls[-1]]
        latest = ls[-1]
    else:
        prod = "MESH_Max_60min"
        ls = live_listing(prod)
        if not ls: raise http.HttpError("empty MESH_Max_60min listing")
        latest = ls[-1]
        horizon = min(latest[0], end)
        tiles, k = [], 1
        while start + dt.timedelta(hours=k) <= horizon:
            mark = start + dt.timedelta(hours=k)
            n = _nearest(ls, mark, 180)
            if n: tiles.append(n)
            else: gaps.append(mark.isoformat())
            k += 1
        if latest[0] <= end and (not tiles or latest[0] > tiles[-1][0]): tiles.append(latest)
    for t, fname in tiles:
        url = live_url(prod, fname)
        # only the newest file can still change/be replaced; older timestamps are immutable -> cache
        g = fetch_grid(url, cache=(t != latest[0]))
        if g is None: gaps.append(fname); continue
        urls.append(url); grids.append(g)
    if not grids: raise http.HttpError("no MESH tiles could be loaded")
    shape = grids[0].inch.shape
    grids = [g for g in grids if g.inch.shape == shape]
    inch = np.maximum.reduce([g.inch for g in grids])
    valid = max(g.valid for g in grids)
    last = [g for g in grids if g.valid == valid][0]
    return MeshResult(Grid(inch, grids[0].lat, grids[0].lon, valid),
                      f"MRMS {prod} hourly tiles (provisional, {len(grids)} grids)", urls, gaps,
                      latest_60min_max_in=float(last.inch.max()), final=False)

def final_grid(day, *, source="auto"):
    """Exact SPC-day grid = MESH_Max_1440min valid 12:00:00Z the following day.
    source: 'live' (NCEP, last ~26 h only), 'archive' (Iowa State) or 'auto' (live then archive)."""
    t = spc_day_window(day)[1]
    stamp = f"00.50_{t:%Y%m%d-%H%M%S}.grib2.gz"
    tries = []
    if source in ("live", "auto"):
        tries.append(live_url("MESH_Max_1440min", f"MRMS_MESH_Max_1440min_{stamp}"))
    if source in ("archive", "auto"):
        if config.MRMS_AWS_BASE:   # AWS open-data copy: fast, no rate limit, same file as NCEP; fills days the Iowa archive lacks
            tries.append(f"{config.MRMS_AWS_BASE}/MESH_Max_1440min_00.50/{t:%Y%m%d}/MRMS_MESH_Max_1440min_{stamp}")
        prefixes = ("MRMS_Max_1440min", "MESH_Max_1440min") if t.year <= 2022 else ("MESH_Max_1440min", "MRMS_Max_1440min")  # file naming changed in 2023
        for prefix in prefixes:
            tries.append(f"{config.MRMS_ARCHIVE_BASE}/{t:%Y/%m/%d}/mrms/ncep/MESH_Max_1440min/{prefix}_{stamp}")
    for url in tries:
        g = fetch_grid(url)
        if g is not None:
            return MeshResult(g, "MRMS MESH_Max_1440min", [url], [], latest_60min_max_in=0.0, final=True)
        log.info("not found: %s", url)
    return None

def from_file(path, valid_hint=None):
    """Use a local GRIB2(.gz) file (testing / reprocessing)."""
    data = open(path, "rb").read()
    if not path.endswith(".gz"):
        import io; b = io.BytesIO(); gzip.GzipFile(fileobj=b, mode="wb").write(data); data = b.getvalue()
    return MeshResult(decode(data), "MRMS MESH_Max_1440min", [os.path.abspath(path)], [], final=True)
