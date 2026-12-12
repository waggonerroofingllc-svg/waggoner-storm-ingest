"""MESH grid -> nested hail swath polygons (area with hail >= threshold)."""
import numpy as np
from contourpy import contour_generator, FillType
from shapely.geometry import Polygon, MultiPolygon, box
from shapely.ops import unary_union
from . import config

BBOX = box(config.LON0, config.LAT0, config.LON1, config.LAT1)

def contour_bands(inch, lat, lon, tol=0.002, min_area=1e-5):
    """Return [(min_size_in, MultiPolygon)], simplified (~200 m) and clipped to the service bbox."""
    out = []
    gen = contour_generator(lon, lat, inch, fill_type=FillType.OuterOffset)
    for thr in config.HAIL_BANDS:
        pts, offs = gen.filled(thr - 1e-6, 1e6)
        polys = []
        for p, o in zip(pts, offs):
            rings = [p[o[i]:o[i + 1]] for i in range(len(o) - 1)]
            if len(rings[0]) < 4: continue
            poly = Polygon(rings[0], [r for r in rings[1:] if len(r) >= 4])
            if not poly.is_valid: poly = poly.buffer(0)
            polys.append(poly)
        if not polys: continue
        geom = unary_union(polys).simplify(tol, preserve_topology=True).intersection(BBOX)
        if geom.is_empty: continue
        parts = [geom] if geom.geom_type == "Polygon" else [g for g in getattr(geom, "geoms", []) if g.geom_type == "Polygon"]
        parts = [p for p in parts if p.area > min_area]
        if parts: out.append((thr, MultiPolygon(parts)))
    return out

def cells_at_least(inch, thr):
    return int((inch >= thr - 1e-6).sum())
