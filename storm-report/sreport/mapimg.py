"""Static map: OSM basemap + MESH swath bands (exclusive bands, same colour ramp as the storm-chasing prototype) + SPC reports + rings."""
import math, os, time
import numpy as np, requests
from PIL import Image, ImageDraw, ImageFont
from contourpy import contour_generator, FillType
from shapely.geometry import Polygon, MultiPolygon
from shapely.ops import unary_union
from .common import *   # noqa

BANDS = [(0.75, "#43A047", '0.75"'), (1.00, "#FDD835", '1.00"'), (1.25, "#FB8C00", '1.25"'), (1.50, "#E53935", '1.50"'),
         (1.75, "#D81B60", '1.75"'), (2.00, "#8E24AA", '2.00"'), (2.50, "#4A148C", '2.50"+')]
FONTS = ["/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"]
def font(sz, bold=False):
    return ImageFont.truetype(FONTS[1 if bold else 0], sz)
def rgb(h): return tuple(int(h[i:i + 2], 16) for i in (1, 3, 5))

Z = 12
def _wpx(lon): return (lon + 180) / 360 * 256 * 2 ** Z
def _wpy(lat):
    s = math.sin(math.radians(lat)); return (0.5 - math.log((1 + s) / (1 - s)) / (4 * math.pi)) * 256 * 2 ** Z

def _tile(x, y):
    p = os.path.join(CACHE, "tiles", f"{Z}_{x}_{y}.png")
    if not os.path.exists(p):
        time.sleep(0.15)
        r = requests.get(f"https://tile.openstreetmap.org/{Z}/{x}/{y}.png", timeout=30,
                         headers={"User-Agent": "waggoner-storm-report/1.0 (contact: tyler@waggonerroofing.com)"})
        r.raise_for_status(); open(p, "wb").write(r.content)
    return Image.open(p).convert("RGB")

def basemap(lat, lon, W, H):
    cx, cy = _wpx(lon), _wpy(lat)
    x0, y0 = cx - W / 2, cy - H / 2
    img = Image.new("RGB", (W, H), (235, 235, 235))
    for tx in range(int(x0 // 256), int((x0 + W) // 256) + 1):
        for ty in range(int(y0 // 256), int((y0 + H) // 256) + 1):
            try: img.paste(_tile(tx, ty), (int(tx * 256 - x0), int(ty * 256 - y0)))
            except Exception: pass
    return img, x0, y0

def band_geoms(grid, lat, lon, span=0.45):
    """Exclusive polygons per band within the map window, built by contouring the MESH grid."""
    la0, la1, lo0, lo1 = lat - span, lat + span, lon - span * 1.2, lon + span * 1.2
    iy = np.where((grid.lat >= la0) & (grid.lat <= la1))[0]; ix = np.where((grid.lon >= lo0) & (grid.lon <= lo1))[0]
    if len(iy) < 3 or len(ix) < 3: return []
    sub = grid.inch[iy[0]:iy[-1] + 1, ix[0]:ix[-1] + 1]
    la, lo = grid.lat[iy[0]:iy[-1] + 1], grid.lon[ix[0]:ix[-1] + 1]
    sub = np.pad(sub, 1); la = np.concatenate([[la[0] - .01], la, [la[-1] + .01]]); lo = np.concatenate([[lo[0] - .01], lo, [lo[-1] + .01]])
    gen = contour_generator(lo, la, sub, fill_type=FillType.OuterOffset)
    cum = []
    for thr, color, label in BANDS:
        pts, offs = gen.filled(thr - 1e-6, 1e6)
        polys = []
        for p, o in zip(pts, offs):
            rings = [p[o[i]:o[i + 1]] for i in range(len(o) - 1)]
            if len(rings[0]) < 4: continue
            pg = Polygon(rings[0], [r for r in rings[1:] if len(r) >= 4])
            polys.append(pg if pg.is_valid else pg.buffer(0))
        cum.append((thr, color, label, unary_union(polys) if polys else None))
    out = []
    for k, (thr, color, label, g) in enumerate(cum):
        if g is None or g.is_empty: continue
        nxt = cum[k + 1][3] if k + 1 < len(cum) else None
        ex = g.difference(nxt) if nxt is not None and not nxt.is_empty else g
        if not ex.is_empty: out.append((thr, color, label, ex))
    return out

def _poly_parts(g):
    if g.geom_type == "Polygon": return [g]
    return [p for p in getattr(g, "geoms", []) if p.geom_type == "Polygon"]

def render(lat, lon, grid, hail_reports, wind_reports, out_path, W=1600, H=1040, address_label=None, show_label=True):
    img, x0, y0 = basemap(lat, lon, W, H)
    img = Image.blend(img, Image.new("RGB", img.size, (255, 255, 255)), 0.18)
    T = lambda lo, la: ((_wpx(lo) - x0), (_wpy(la) - y0))
    swath_any = False
    if grid is not None:
        for thr, color, label, g in band_geoms(grid, lat, lon):
            mask = Image.new("L", (W, H), 0); md = ImageDraw.Draw(mask)
            for pg in _poly_parts(g):
                md.polygon([T(*c) for c in pg.exterior.coords], fill=150)
                for h in pg.interiors: md.polygon([T(*c) for c in h.coords], fill=0)
            img.paste(Image.new("RGB", (W, H), rgb(color)), (0, 0), mask); swath_any = True
    d = ImageDraw.Draw(img, "RGBA")
    mpp = 156543.03392 * math.cos(math.radians(lat)) / 2 ** Z       # metres per pixel
    cxp, cyp = T(lon, lat)
    for mi, dash in ((1, 8), (3, 14), (10, 22)):
        r = mi * 1609.344 / mpp
        n = 360
        for i in range(0, n, 2 if dash < 20 else 3):
            if (i // 3) % 2: continue
            a0, a1 = math.radians(i), math.radians(i + (4 if dash < 20 else 5))
            d.line([(cxp + r * math.sin(a0), cyp - r * math.cos(a0)), (cxp + r * math.sin(a1), cyp - r * math.cos(a1))], fill=(20, 20, 20, 230), width=3)
        d.text((cxp + 6, cyp - r - 26), f"{mi} mi", font=font(22, True), fill=(20, 20, 20, 255), stroke_width=3, stroke_fill=(255, 255, 255, 255))
    def band_color(s):
        c = BANDS[0][1]
        for thr, col, _ in BANDS:
            if s >= thr - 1e-6: c = col
        return rgb(c)
    for r in wind_reports:
        x, y = T(r["lon"], r["lat"]); s = 13
        d.polygon([(x, y - s), (x + s, y), (x, y + s), (x - s, y)], fill=(2, 136, 209, 255), outline=(255, 255, 255, 255))
    for r in hail_reports:
        x, y = T(r["lon"], r["lat"]); s = 11
        d.ellipse([x - s, y - s, x + s, y + s], fill=band_color(r["size_in"]) + (255,), outline=(255, 255, 255, 255), width=3)
    # property marker
    d.ellipse([cxp - 17, cyp - 17, cxp + 17, cyp + 17], fill=(255, 255, 255, 255), outline=(0, 0, 0, 255), width=3)
    d.ellipse([cxp - 9, cyp - 9, cxp + 9, cyp + 9], fill=(211, 47, 47, 255))
    d.text((cxp + 24, cyp + 8), "Property", font=font(26, True), fill=(0, 0, 0, 255), stroke_width=4, stroke_fill=(255, 255, 255, 255))
    # legend
    lx, ly, lw, lh = 16, H - 16 - 218, 400, 218
    d.rectangle([lx, ly, lx + lw, ly + lh], fill=(255, 255, 255, 235), outline=(90, 90, 90, 255), width=2)
    d.text((lx + 12, ly + 8), "MESH radar-estimated hail (in.)", font=font(21, True), fill=(0, 0, 0, 255))
    for i, (thr, color, label) in enumerate(BANDS):
        bx = lx + 14 + (i % 4) * 94; by = ly + 44 + (i // 4) * 34
        d.rectangle([bx, by, bx + 24, by + 22], fill=rgb(color) + (255,), outline=(60, 60, 60, 255))
        d.text((bx + 30, by + 1), label, font=font(19), fill=(0, 0, 0, 255))
    d.text((lx + 12, ly + 118), "SPC reports:", font=font(19, True), fill=(0, 0, 0, 255))
    d.ellipse([lx + 150, ly + 119, lx + 172, ly + 141], fill=rgb("#FDD835") + (255,), outline=(255, 255, 255, 255), width=2); d.ellipse([lx + 150, ly + 119, lx + 172, ly + 141], outline=(0, 0, 0, 255))
    d.text((lx + 178, ly + 118), "hail", font=font(19), fill=(0, 0, 0, 255))
    d.polygon([(lx + 250, ly + 118), (lx + 262, ly + 130), (lx + 250, ly + 142), (lx + 238, ly + 130)], fill=(2, 136, 209, 255))
    d.text((lx + 270, ly + 118), "wind", font=font(19), fill=(0, 0, 0, 255))
    d.text((lx + 12, ly + 156), "Dashed rings: 1, 3, 10 mi from property", font=font(18), fill=(0, 0, 0, 255))
    d.text((lx + 12, ly + 184), "" if swath_any else "No MESH hail >= 0.75 in. in this window", font=font(18, True), fill=(120, 0, 0, 255))
    d.rectangle([W - 560, H - 30, W, H], fill=(255, 255, 255, 215))
    d.text((W - 552, H - 26), "Basemap: © OpenStreetMap contributors  |  Hail: NOAA MRMS MESH", font=font(16), fill=(40, 40, 40, 255))
    img = img.resize((W // 2 * 1, H // 2 * 1), Image.LANCZOS) if False else img
    img.save(out_path, optimize=True)
    return out_path
