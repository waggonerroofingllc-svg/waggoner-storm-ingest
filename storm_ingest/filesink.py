"""--dry-run sink: writes the same GeoJSON files the prototype produced; no database involved."""
import json, os
from shapely.geometry import mapping
from . import config

def _fc(feats): return {"type": "FeatureCollection", "features": feats}
iso = lambda t: t.isoformat().replace("+00:00", "Z")

class FileSink:
    def __init__(self, out_dir): self.out = out_dir
    def write(self, r):
        d = os.path.join(self.out, str(r.day)); os.makedirs(d, exist_ok=True)
        sw = [{"type": "Feature", "geometry": mapping(g), "properties": {
                "date": str(r.day), "min_size_in": thr, "source_product": r.mesh.product if r.mesh else None,
                "valid_time_utc": iso(r.mesh.grid.valid) if r.mesh else None, "final": r.final}} for thr, g in r.bands]
        hail = [{"type": "Feature", "geometry": {"type": "Point", "coordinates": [h["lon"], h["lat"]]},
                 "properties": {"time_utc": iso(h["time"]), "size_in": h["size_in"], "location": h["location"], "county": h["county"], "remarks": h["remarks"]}} for h in r.hail]
        wind = [{"type": "Feature", "geometry": {"type": "Point", "coordinates": [w["lon"], w["lat"]]},
                 "properties": {"time_utc": iso(w["time"]), "speed_mph": w["speed_mph"], "location": w["location"], "county": w["county"], "remarks": w["remarks"]}} for w in r.wind]
        warns = [{"type": "Feature", "geometry": mapping(w["geometry"]), "properties": {k: (iso(v) if hasattr(v, "isoformat") else v) for k, v in w.items() if k != "geometry"}} for w in r.warns]
        ev = {"event_date": str(r.day), "source": config.SOURCE_LABEL, "start_time": iso(r.start), "end_time": iso(r.end),
              "bbox": list(config.BBOX), "max_size_in": r.max_mesh_in, "max_spc_hail_in": r.max_spc_hail_in, "max_wind_mph": r.max_wind_mph,
              "status": "final" if r.final else "open", "reason": r.reason, "sources": r.urls, "mesh_valid_time": iso(r.mesh.grid.valid) if r.mesh else None}
        for name, obj in (("hail_swaths", _fc(sw)), ("hail_reports", _fc(hail)), ("wind_reports", _fc(wind)), ("warnings", _fc(warns))):
            json.dump(obj, open(os.path.join(d, name + ".geojson"), "w"), separators=(",", ":"))
        json.dump(ev, open(os.path.join(d, "storm_event.json"), "w"), indent=2)
        return {"dry_run": True, "dir": d, "swaths": len(sw), "hail_reports": len(hail), "wind_reports": len(wind), "warnings": len(warns)}
