"""Day processing: build everything for one SPC day, then hand it to a sink (DB or GeoJSON files)."""
import datetime as dt, logging
from dataclasses import dataclass, field
from . import config, mrms, nws, spc, swaths

log = logging.getLogger("storm.pipeline")

@dataclass
class DayResult:
    day: dt.date
    final: bool
    created_event: bool = False                 # an event is warranted (hail >= 0.75" or severe wind in bbox)
    reason: str = ""
    mesh: mrms.MeshResult = None                # None when the archive has no MESH file for the day (reports-only event)
    bands: list = field(default_factory=list)   # [(min_size_in, MultiPolygon)]
    hail: list = field(default_factory=list)
    wind: list = field(default_factory=list)
    warns: list = field(default_factory=list)
    urls: dict = field(default_factory=dict)
    max_mesh_in: float = None
    max_spc_hail_in: float = None
    max_wind_mph: int = None
    active: bool = False                        # hail seen in the last hour (drives faster polling)

    @property
    def start(self): return mrms.spc_day_window(self.day)[0]
    @property
    def end(self): return mrms.spc_day_window(self.day)[1]

def build_day(day, *, now, mode, mesh_source="auto", mesh_file=None, allow_missing_mesh=False):
    """mode='live' -> provisional grid for the day in progress; 'final' -> exact 24 h max (live server or archive)."""
    m = None
    if mesh_file:
        m = mrms.from_file(mesh_file)
    elif mode == "live":
        m = mrms.current_day_grid(day, now)
    else:
        m = mrms.final_grid(day, source=mesh_source)
        if m is None and not allow_missing_mesh:
            raise RuntimeError(f"MESH_Max_1440min file for {day} not available yet (source={mesh_source})")
    r = DayResult(day=day, final=(m.final if m else True), mesh=m)
    hail, hail_url = spc.reports(day, "hail")
    wind, wind_url = spc.reports(day, "wind")
    r.hail, r.wind = hail, wind
    r.urls = {"mesh": m.urls if m else [], "spc_hail": hail_url, "spc_wind": wind_url}
    reasons = []
    if m is not None:
        g = m.grid
        r.max_mesh_in = round(float(g.inch.max()), 2)
        n_cells = swaths.cells_at_least(g.inch, config.MIN_HAIL_IN)
        r.active = m.latest_60min_max_in >= config.MIN_HAIL_IN
        if n_cells >= config.MIN_EVENT_CELLS: reasons.append(f"MESH {r.max_mesh_in}in ({n_cells} cells >= {config.MIN_HAIL_IN}in)")
    else:
        reasons.append("(MESH grid missing in archive: reports-only)")
    if any(h["size_in"] >= config.MIN_HAIL_IN for h in hail): reasons.append(f"{len(hail)} SPC hail reports")
    if wind: reasons.append(f"{len(wind)} SPC wind reports")
    reasons = [x for x in reasons if not x.startswith("(MESH grid missing")] if not (hail or wind) else reasons
    r.created_event = bool(reasons) and (m is not None or bool(hail or wind))
    r.reason = "; ".join(reasons)
    if not r.created_event:
        return r
    if m is not None:
        r.bands = swaths.contour_bands(m.grid.inch, m.grid.lat, m.grid.lon)
    r.max_spc_hail_in = max((h["size_in"] for h in hail), default=None)
    speeds = [w["speed_mph"] for w in wind if w["speed_mph"] is not None]
    r.max_wind_mph = max(speeds, default=None)
    r.warns, r.urls["warnings"] = nws.warnings(day)
    return r
