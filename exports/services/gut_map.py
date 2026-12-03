"""
The gut map PDF (/api/pdf/generate) and the gut KML for Google Earth (/api/pdf/kml).
Drawing code copied unchanged from FastAPI's routes/exportpdf.py, so the PDFs look exactly the same;
only the fonts folder moved (exports/fonts). The routes are in exports/views.py.
"""
import io
import json
import logging
import math
import os
import tempfile

import qrcode
import requests
import simplekml
from PIL import Image

from common.exceptions import ApiError

logger = logging.getLogger(__name__)

BASE_DIR  = os.path.dirname(os.path.abspath(__file__))
FONT_DIR  = os.path.join(BASE_DIR, "fonts")
FONT_REG  = os.path.join(FONT_DIR, "NotoSansDevanagari-Regular.ttf")
FONT_BOLD = os.path.join(FONT_DIR, "NotoSansDevanagari-Bold.ttf")

#  ADD THIS BLOCK — actually registers the fonts with ReportLab
def _register_fonts():
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    if not os.path.exists(FONT_REG) or not os.path.exists(FONT_BOLD):
        raise FileNotFoundError(
            f"Devanagari fonts not found in: {FONT_DIR}\n"
            f"Please place NotoSansDevanagari-Regular.ttf and "
            f"NotoSansDevanagari-Bold.ttf in the fonts/ folder."
        )
    pdfmetrics.registerFont(TTFont("Dev",      FONT_REG))
    pdfmetrics.registerFont(TTFont("Dev-Bold", FONT_BOLD))

_register_fonts()   # ← runs once at import time


# =============================================================================
# TILE / COORDINATE HELPERS
# =============================================================================

def deg2num(lat, lon, zoom):
    lat_r = math.radians(lat)
    n     = 2 ** zoom
    x     = int((lon + 180.0) / 360.0 * n)
    y     = int((1.0 - math.asinh(math.tan(lat_r)) / math.pi) / 2.0 * n)
    return x, y


def num2deg(x, y, zoom):
    n     = 2 ** zoom
    lon   = x / n * 360.0 - 180.0
    lat_r = math.atan(math.sinh(math.pi * (1 - 2 * y / n)))
    return math.degrees(lat_r), lon


def choose_zoom(min_lon, min_lat, max_lon, max_lat, max_tiles=6):
    for zoom in range(18, 10, -1):
        x0, y0 = deg2num(max_lat, min_lon, zoom)
        x1, y1 = deg2num(min_lat, max_lon, zoom)
        if (abs(x1 - x0) + 1) <= max_tiles and (abs(y1 - y0) + 1) <= max_tiles:
            return zoom
    return 12


_TILE_SESSION = requests.Session()
_TILE_SESSION.headers.update({"User-Agent": "Mozilla/5.0 (compatible; GutMapExporter/1.0)"})
_TILE_ADAPTER = requests.adapters.HTTPAdapter(pool_connections=32, pool_maxsize=32)
_TILE_SESSION.mount("https://", _TILE_ADAPTER)
_TILE_SESSION.mount("http://", _TILE_ADAPTER)


def _fetch_one_tile(args):
    url, tx, ty = args
    resp = _TILE_SESSION.get(url, timeout=10)
    resp.raise_for_status()
    return tx, ty, Image.open(io.BytesIO(resp.content)).convert("RGB")


ESRI_TILE_URL = (
    "https://server.arcgisonline.com/ArcGIS/rest/services/"
    "World_Imagery/MapServer/tile/{z}/{y}/{x}"
)
GOOGLE_TILE_URL = "https://mt1.google.com/vt/lyrs=s&x={x}&y={y}&z={z}"


def _fetch_tile_mosaic(min_lon, min_lat, max_lon, max_lat, tile_url, padding=0.002):
    min_lon -= padding;  min_lat -= padding
    max_lon += padding;  max_lat += padding

    zoom   = choose_zoom(min_lon, min_lat, max_lon, max_lat)
    x0, y0 = deg2num(max_lat, min_lon, zoom)
    x1, y1 = deg2num(min_lat, max_lon, zoom)
    x0, x1 = min(x0, x1), max(x0, x1)
    y0, y1 = min(y0, y1), max(y0, y1)

    tile_size = 256
    cols      = x1 - x0 + 1
    rows_cnt  = y1 - y0 + 1
    mosaic    = Image.new("RGB", (cols * tile_size, rows_cnt * tile_size))

    jobs = [
        (tile_url.format(z=zoom, y=ty, x=tx), tx, ty)
        for ty in range(y0, y1 + 1)
        for tx in range(x0, x1 + 1)
    ]

    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=min(16, len(jobs))) as pool:
        for tx, ty, tile in pool.map(_fetch_one_tile, jobs):
            mosaic.paste(tile, ((tx - x0) * tile_size, (ty - y0) * tile_size))

    north, west = num2deg(x0,     y0,     zoom)
    south, east = num2deg(x1 + 1, y1 + 1, zoom)
    return mosaic, (west, south, east, north)


def fetch_esri_satellite(min_lon, min_lat, max_lon, max_lat, padding=0.002):
    return _fetch_tile_mosaic(min_lon, min_lat, max_lon, max_lat, ESRI_TILE_URL, padding)


def fetch_google_satellite(min_lon, min_lat, max_lon, max_lat, padding=0.002):
    return _fetch_tile_mosaic(min_lon, min_lat, max_lon, max_lat, GOOGLE_TILE_URL, padding)


# =============================================================================
# GEOMETRY HELPERS
# =============================================================================

def extract_rings(geojson):
    t, c = geojson["type"], geojson["coordinates"]
    if t == "Polygon":
        yield c[0], c[1:]
    elif t == "MultiPolygon":
        for poly in c:
            yield poly[0], poly[1:]


def extract_linestrings(geojson):
    t, c = geojson["type"], geojson["coordinates"]
    if t == "LineString":
        yield c
    elif t == "MultiLineString":
        for line in c:
            yield line


def _hex_rgb(hex_str):
    hex_str = hex_str.lstrip("#")
    return tuple(int(hex_str[i:i + 2], 16) / 255.0 for i in (0, 2, 4))


AREA_RGB  = _hex_rgb("#FFC928")   # target gut polygon outline
LABEL_RGB = _hex_rgb("#5A4300")   # target gut number label


# =============================================================================
# PDF BUILDER
# =============================================================================

def build_pdf(target_rows, edge_rows, gut, village, taluka, district, buffer_metres, use_basemap=True, kml_url=None) -> str:
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.units import cm
    from reportlab.pdfgen import canvas as rl_canvas

    # ── collect geometries ──────────────────────────────────────────────────
    all_geojsons = []
    for row in target_rows:
        if row.geojson:
            all_geojsons.append(("target", json.loads(row.geojson), row))
    for row in edge_rows:
        if row.geojson:
            all_geojsons.append(("edge", json.loads(row.geojson), row))

    if not all_geojsons:
        raise ValueError("No geometry to render.")

    target_row0    = target_rows[0]
    perimeter_m    = target_row0.perimeter_m or 0.0
    centroid_lon   = target_row0.centroid_lon
    centroid_lat   = target_row0.centroid_lat
    google_maps_url = f"https://www.google.com/maps?q={centroid_lat},{centroid_lon}"

    # bbox from target polygon only
    all_lons, all_lats = [], []
    for kind, gj, _ in all_geojsons:
        if kind != "target":
            continue
        for outer, _ in extract_rings(gj):
            for coord in outer:
                all_lons.append(coord[0])
                all_lats.append(coord[1])

    min_lon, max_lon = min(all_lons), max(all_lons)
    min_lat, max_lat = min(all_lats), max(all_lats)

    # ── page layout ─────────────────────────────────────────────────────────
    PAGE_W, PAGE_H = A4

    # Tight margins — map fills the full landscape area
    MARGIN_L = 1.0 * cm
    MARGIN_R = 1.0 * cm
    MARGIN_T = 3.4 * cm   # title band + info table
    MARGIN_B = 1.7 * cm   # room for map + disclaimer footer below it

    # Map width fills the page; height is capped relative to width so the
    # rectangle isn't a full page-tall column on portrait pages. Anchored to
    # the top (right below the header) — leftover space collects at the
    # bottom, above the footer.
    MAP_X   = MARGIN_L
    MAP_W   = PAGE_W - MARGIN_L - MARGIN_R
    MAX_MAP_H_FRAC = 0.75   # map height <= 75% of map width
    MAP_H   = min(PAGE_H - MARGIN_T - MARGIN_B, MAP_W * MAX_MAP_H_FRAC)
    MAP_Y   = PAGE_H - MARGIN_T - MAP_H

    lat_c        = (min_lat + max_lat) / 2
    m_per_deg_lon = math.cos(math.radians(lat_c)) * 111320.0
    m_per_deg_lat = 111320.0

    # Same tight framing for both modes: small gap around the target polygon,
    # then scale UNIFORMLY (one scale factor for x and y) to fit the map panel.
    # No stretching to fill the full page aspect — that was both the cause of
    # the earlier zoom-out (lots of padding needed to match a landscape page)
    # and the "tilt" (non-uniform x/y stretch skews the imagery).
    GAP_FRAC = 0.10   # 10% breathing room around the target polygon
    lon_gap = (max_lon - min_lon) * GAP_FRAC
    lat_gap = (max_lat - min_lat) * GAP_FRAC
    min_lon -= lon_gap; max_lon += lon_gap
    min_lat -= lat_gap; max_lat += lat_gap

    sat_tmp = None
    if use_basemap:
        try:
            sat_img, tile_bounds = fetch_google_satellite(min_lon, min_lat, max_lon, max_lat)
        except Exception as e:
            logger.warning(f"Satellite tile fetch failed: {e}")
            raise ApiError(503, "The satellite photo could not be loaded. Please try again in a few minutes.")

        img_w, img_h = sat_img.size
        sat_tmp = tempfile.NamedTemporaryFile(suffix=".png", delete=False, prefix="sat_")
        sat_tmp.close()
        sat_img.save(sat_tmp.name, "PNG")

        # tile_bounds is the mosaic's true extent (snapped to tile edges,
        # close to but not exactly the requested bbox) — use it for scaling
        # so the drawn image is never stretched off its real aspect ratio.
        west, south, east, north = tile_bounds
        geo_w_m = (east - west) * m_per_deg_lon
        geo_h_m = (north - south) * m_per_deg_lat
        # cover-fit (max, not min): fills the rectangle completely, no gaps —
        # any overflow beyond the panel is cropped by the clip-path below.
        scale   = max(MAP_W / geo_w_m, MAP_H / geo_h_m)

        drawn_w = geo_w_m * scale
        drawn_h = geo_h_m * scale
        off_x   = MAP_X + (MAP_W - drawn_w) / 2
        off_y   = MAP_Y + (MAP_H - drawn_h) / 2
        pts_per_metre = scale

        def geo_pt(lon, lat):
            """Geographic lon/lat → ReportLab point (bottom-left origin)."""
            x_m = (lon - west)  * m_per_deg_lon
            y_m = (lat - south) * m_per_deg_lat
            return off_x + x_m * scale, off_y + y_m * scale
    else:
        # plain plan-view: no photo, so use the target bbox directly (already
        # padded above) — leftover space is centred/letterboxed, invisible
        # against the plain white background.
        geo_w_m = (max_lon - min_lon) * m_per_deg_lon
        geo_h_m = (max_lat - min_lat) * m_per_deg_lat
        # cover-fit (max, not min): fills the rectangle completely, no gaps —
        # any overflow beyond the panel is cropped by the clip-path below.
        scale   = max(MAP_W / geo_w_m, MAP_H / geo_h_m)

        drawn_w = geo_w_m * scale
        drawn_h = geo_h_m * scale
        off_x   = MAP_X + (MAP_W - drawn_w) / 2
        off_y   = MAP_Y + (MAP_H - drawn_h) / 2
        pts_per_metre = scale

        def geo_pt(lon, lat):
            """Geographic lon/lat → ReportLab point (bottom-left origin)."""
            x_m = (lon - min_lon) * m_per_deg_lon
            y_m = (lat - min_lat) * m_per_deg_lat
            return off_x + x_m * scale, off_y + y_m * scale

    pdf_tmp = tempfile.NamedTemporaryFile(suffix=".pdf", delete=False, prefix="gut_")
    pdf_tmp.close()
    c = rl_canvas.Canvas(pdf_tmp.name, pagesize=A4)

    # ── 1. basemap — satellite photo, or a plain white plan-view background ──
    # Cover-fit can draw the image larger than the panel, so clip to the
    # fixed map rectangle to keep it (and everything drawn after it) fully
    # contained — nothing spills past the frame.
    c.saveState()
    map_clip = c.beginPath()
    map_clip.rect(MAP_X, MAP_Y, MAP_W, MAP_H)
    c.clipPath(map_clip, stroke=0, fill=0)

    c.setFillColorRGB(1, 1, 1)
    c.rect(MAP_X, MAP_Y, MAP_W, MAP_H, fill=1, stroke=0)

    if use_basemap:
        c.drawImage(sat_tmp.name, off_x, off_y, width=drawn_w, height=drawn_h,
                    preserveAspectRatio=False)
    c.restoreState()   # end map-rectangle clip (background/image)

    # ── clip everything below to the fixed map rectangle ─────────────────────
    # Adjacent gut boundaries are now drawn in full (not clipped to a buffer
    # zone), so without this they can extend past the map panel's edges.
    c.saveState()
    clip_path = c.beginPath()
    clip_path.rect(MAP_X, MAP_Y, MAP_W, MAP_H)
    c.clipPath(clip_path, stroke=0, fill=0)

    # ── 2. adjacent gut boundaries (white) — drawn first, underneath ─────────
    for kind, gj, row in all_geojsons:
        if kind != "edge":
            continue
        for line_coords in extract_linestrings(gj):
            pts = [geo_pt(co[0], co[1]) for co in line_coords]
            if len(pts) < 2:
                continue
            c.saveState()
            c.setStrokeColorRGB(1, 1, 1)
            c.setLineWidth(0.9)
            p = c.beginPath()
            p.moveTo(*pts[0])
            for pt in pts[1:]:
                p.lineTo(*pt)
            c.drawPath(p, fill=0, stroke=1)
            c.restoreState()

        # label inside the neighbouring parcel's own polygon (not on the edge)
        if row.label_lon is not None and row.label_lat is not None:
            mid  = geo_pt(row.label_lon, row.label_lat)
            label = f"{row.guts}"
            c.saveState()
            # white halo for readability
            c.setFont("Dev-Bold", 7)
            c.setFillColorRGB(1, 1, 1)
            for dx, dy in [(-1,0),(1,0),(0,-1),(0,1)]:
                c.drawCentredString(mid[0]+dx, mid[1]+dy, label)
            c.setFillColorRGB(0.75, 0, 0)
            c.drawCentredString(mid[0], mid[1], label)
            c.restoreState()

    # ── 3. target gut polygon (outline only, no fill) — drawn last, ON TOP ───
    for kind, gj, row in all_geojsons:
        if kind != "target":
            continue
        for outer, _ in extract_rings(gj):
            pts = [geo_pt(co[0], co[1]) for co in outer]
            if len(pts) < 3:
                continue
            p = c.beginPath()
            p.moveTo(*pts[0])
            for pt in pts[1:]:
                p.lineTo(*pt)
            p.close()
            c.saveState()
            c.setStrokeColorRGB(*AREA_RGB)
            c.setLineWidth(0.9)
            c.drawPath(p, fill=0, stroke=1)
            c.restoreState()

    # ── 4. target gut label ────────────────────────────────────────────────
    # ST_PointOnSurface (not the bbox centre or plain centroid) so the label
    # always lands inside the polygon, even for concave/L-shaped parcels.
    label_lon = target_row0.label_lon if target_row0.label_lon is not None else (min_lon + max_lon) / 2
    label_lat = target_row0.label_lat if target_row0.label_lat is not None else (min_lat + max_lat) / 2
    lx, ly = geo_pt(label_lon, label_lat)
    label_target = f"{gut}"
    c.saveState()
    c.setFont("Dev-Bold", 11)
    # white halo
    c.setFillColorRGB(1, 1, 1)
    for dx, dy in [(-1,0),(1,0),(0,-1),(0,1),(-1,-1),(1,1),(-1,1),(1,-1)]:
        c.drawCentredString(lx+dx, ly+dy, label_target)
    c.setFillColorRGB(*LABEL_RGB)
    c.drawCentredString(lx, ly, label_target)
    c.restoreState()

    c.restoreState()   # end map-rectangle clip

    # ── 5. map border ────────────────────────────────────────────────────────
    c.saveState()
    c.setStrokeColorRGB(0.15, 0.15, 0.15)
    c.setLineWidth(1.2)
    c.rect(MAP_X, MAP_Y, MAP_W, MAP_H, fill=0, stroke=1)
    c.restoreState()

    # ── 5b. compass edge labels — NORTH/SOUTH/EAST/WEST in white, with a dark
    #        halo so they stay legible against imagery or a plain background ──
    def _compass_label(x, y, text, rotate=0):
        c.saveState()
        c.translate(x, y)
        if rotate:
            c.rotate(rotate)
        c.setFont("Helvetica-Bold", 13)
        for dx, dy in [(-1,0),(1,0),(0,-1),(0,1),(-1,-1),(1,1),(-1,1),(1,-1)]:
            c.setFillColorRGB(0, 0, 0)
            c.drawCentredString(dx, dy, text)
        c.setFillColorRGB(1, 1, 1)
        c.drawCentredString(0, 0, text)
        c.restoreState()

    _compass_label(MAP_X + MAP_W / 2, MAP_Y + MAP_H - 1.1 * cm, "NORTH")
    _compass_label(MAP_X + MAP_W / 2, MAP_Y + 1.0 * cm,         "SOUTH")
    _compass_label(MAP_X + MAP_W - 1.0 * cm, MAP_Y + MAP_H / 2, "EAST",  rotate=-90)
    _compass_label(MAP_X + 1.0 * cm,         MAP_Y + MAP_H / 2, "WEST",  rotate=90)

    # ── 7. scale bar  (inside map, bottom-left corner) ───────────────────────
    # pts_per_metre stays correct whether the map fills MAP_W exactly
    # (basemap mode) or is centred/letterboxed (plain plan-view).
    map_m  = MAP_W / pts_per_metre
    bar_m  = max(50, round(map_m * 0.15 / 50) * 50)
    bar_pt = bar_m * pts_per_metre

    sb_x = MAP_X + 0.6 * cm
    sb_y = MAP_Y + 0.55 * cm

    # white backing pill
    c.saveState()
    c.setFillColorRGB(1, 1, 1, alpha=0.75)
    c.roundRect(sb_x - 0.2*cm, sb_y - 0.35*cm,
                bar_pt + 0.4*cm, 0.85*cm, 3, fill=1, stroke=0)
    # alternating black/white segments (2 halves)
    half = bar_pt / 2
    c.setFillColorRGB(0, 0, 0)
    c.rect(sb_x,        sb_y, half, 4, fill=1, stroke=0)
    c.setFillColorRGB(1, 1, 1)
    c.rect(sb_x + half, sb_y, half, 4, fill=1, stroke=0)
    # border around full bar
    c.setStrokeColorRGB(0, 0, 0)
    c.setLineWidth(0.8)
    c.rect(sb_x, sb_y, bar_pt, 4, fill=0, stroke=1)
    # tick labels
    c.setFillColorRGB(0, 0, 0)
    c.setFont("Helvetica", 6.5)
    c.drawCentredString(sb_x,           sb_y - 6, "0")
    mid_label = f"{int(bar_m/2)} m" if bar_m < 1000 else f"{bar_m/2000:.1f} km"
    c.drawCentredString(sb_x + half,    sb_y - 6, mid_label)
    end_label = f"{int(bar_m)} m"   if bar_m < 1000 else f"{bar_m/1000:.1f} km"
    c.drawCentredString(sb_x + bar_pt, sb_y - 6, end_label)
    c.restoreState()

    # ── 8. title block — clean white header, accent rule instead of navy band ─
    title_y = PAGE_H - MARGIN_T
    ACCENT_RGB = (0.29, 0.25, 0.90)   # matches the gut outline colour

    c.saveState()
    # plain white background (page default) — just a thin accent rule under it
    c.setStrokeColorRGB(*ACCENT_RGB)
    c.setLineWidth(1.5)
    c.line(MARGIN_L, title_y, PAGE_W - MARGIN_R, title_y)

    # small accent tick beside the title, for a touch of colour without a full band
    c.setFillColorRGB(*ACCENT_RGB)
    c.rect(PAGE_W / 2 - 5.3 * cm, PAGE_H - 1.35 * cm, 0.22 * cm, 0.55 * cm, fill=1, stroke=0)

    # Title line 1 — "Revenue Map — Gut No. X"  (dark, large)
    c.setFillColorRGB(0.10, 0.10, 0.12)
    c.setFont("Helvetica-Bold", 16)
    c.drawCentredString(PAGE_W / 2, PAGE_H - 1.15 * cm,
                        f"REVENUE MAP — GUT NO. {gut}".upper())
    c.restoreState()

    # ── 8b. info table — Survey No. / Village / Taluka / District / State ────
    from reportlab.platypus import Table, TableStyle
    from reportlab.lib import colors

    info_data = [
        ["Survey No.", "Village", "Taluka", "District", "State"],
        [gut, village, taluka, district, "Maharashtra"],
    ]
    table_w   = PAGE_W - MARGIN_L - MARGIN_R
    col_w     = table_w / 5
    info_tbl  = Table(info_data, colWidths=[col_w] * 5)
    info_tbl.setStyle(TableStyle([
        ("GRID",        (0, 0), (-1, -1), 0.8, colors.black),
        ("FONTNAME",    (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTNAME",    (0, 1), (-1, 1), "Dev"),
        ("FONTSIZE",    (0, 0), (-1, -1), 9),
        ("ALIGN",       (0, 0), (-1, -1), "CENTER"),
        ("VALIGN",      (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING",  (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ]))
    tbl_w, tbl_h = info_tbl.wrapOn(c, table_w, 100)
    table_top_y  = PAGE_H - 1.7 * cm   # just below the title line
    info_tbl.drawOn(c, MARGIN_L, table_top_y - tbl_h)

    # ── 9. legend  (inside map, bottom-right) ────────────────────────────────
    leg_w  = 3.6 * cm
    leg_h  = 1.8 * cm
    leg_x  = MAP_X + MAP_W - leg_w - 0.3 * cm
    leg_y  = MAP_Y + 0.3 * cm

    c.saveState()
    c.setFillColorRGB(1, 1, 1, alpha=0.88)
    c.setStrokeColorRGB(0.4, 0.4, 0.4)
    c.setLineWidth(0.5)
    c.roundRect(leg_x, leg_y, leg_w, leg_h, 4, fill=1, stroke=1)

    # header
    c.setFillColorRGB(0, 0, 0)
    c.setFont("Helvetica-Bold", 7.5)
    c.drawString(leg_x + 0.25*cm, leg_y + leg_h - 0.4*cm, "Legend")

    row_y1 = leg_y + leg_h - 0.85 * cm   # first legend row
    row_y2 = leg_y + leg_h - 1.35 * cm   # second legend row

    # swatch 1 — target gut (gold outline, visible directly on white)
    c.setStrokeColorRGB(*AREA_RGB)
    c.setLineWidth(1.2)
    c.rect(leg_x + 0.25*cm, row_y1 - 0.05*cm, 0.45*cm, 0.35*cm, fill=0, stroke=1)
    c.setFillColorRGB(0, 0, 0)
    c.setFont("Helvetica", 7.5)
    c.drawString(leg_x + 0.85*cm, row_y1, f"Gut ({gut})")

    # swatch 2 — adjacent gut boundary (white; light chip behind it for
    # contrast against the legend's own white background)
    c.setFillColorRGB(0.85, 0.85, 0.85)
    c.rect(leg_x + 0.20*cm, row_y2 + 0.02*cm, 0.55*cm, 0.20*cm, fill=1, stroke=0)
    c.setStrokeColorRGB(1, 1, 1)
    c.setLineWidth(0.9)
    c.line(leg_x + 0.25*cm, row_y2 + 0.12*cm,
           leg_x + 0.70*cm, row_y2 + 0.12*cm)
    c.setFillColorRGB(0, 0, 0)
    c.setFont("Helvetica", 7.5)
    c.drawString(leg_x + 0.85*cm, row_y2, "Adjacent Gut")
    c.restoreState()

    # ── 9b. info panel + QR code (below the map, above the disclaimer) ───────
    from reportlab.platypus import Paragraph
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.utils import ImageReader

    length_str = f"{perimeter_m:.2f} Mtr"
    area_sqm   = target_row0.area_sqm or 0.0
    area_str   = f"{area_sqm / 4046.8564224:.3f} Acre"

    link_style = ParagraphStyle(
        "gmap_link", fontName="Helvetica-Bold", fontSize=8.5,
        textColor=colors.HexColor("#1a56db"), alignment=1,  # centre
    )
    gmap_para = Paragraph(
        f'<u><link href="{google_maps_url}">Google Map</link></u>', link_style
    )

    # QR encodes the public KML link (opens the boundary in Google Earth) when
    # available; falls back to the plain Maps pin link if no kml_url was given.
    qr_target = kml_url or google_maps_url
    qr_caption = "Scan to open in Google Earth" if kml_url else "Scan for location"
    qr_buf = io.BytesIO()
    qrcode.make(qr_target).save(qr_buf, format="PNG")
    qr_buf.seek(0)
    qr_img = ImageReader(qr_buf)
    qr_size = 2.1 * cm

    panel_x  = MAP_X
    panel_w  = MAP_W   # full map width now that the QR sits below, not beside
    panel_y_top = MAP_Y - 0.4 * cm   # just below the map rectangle

    # single row: Perimeter Length | Area | Latitude | Longitude | Google Map
    # (link spans both header+value rows since it has no label/value pair)
    info_panel_data = [
        ["Perimeter Length", "Area", "Latitude", "Longitude", gmap_para],
        [length_str, area_str, f"{centroid_lat:.4f}", f"{centroid_lon:.4f}", ""],
    ]
    col_w = panel_w / 5
    panel_tbl = Table(info_panel_data, colWidths=[col_w] * 5)
    panel_tbl.setStyle(TableStyle([
        ("SPAN", (4, 0), (4, 1)),
        ("GRID",        (0, 0), (-1, -1), 0.7, colors.black),
        ("BACKGROUND",  (0, 0), (-1, -1), colors.white),
        ("FONTNAME",    (0, 0), (3, 0), "Helvetica-Bold"),
        ("FONTNAME",    (0, 1), (3, 1), "Helvetica"),
        ("FONTSIZE",    (0, 0), (-1, -1), 8),
        ("ALIGN",       (0, 0), (-1, -1), "CENTER"),
        ("VALIGN",      (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING",  (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]))
    pw, ph = panel_tbl.wrapOn(c, panel_w, 200)
    panel_tbl.drawOn(c, panel_x, panel_y_top - ph)

    # QR code below the panel — scan to open the same Google Maps location
    c.saveState()
    c.setFillColorRGB(1, 1, 1)
    c.setStrokeColorRGB(0.4, 0.4, 0.4)
    c.setLineWidth(0.5)
    qr_x = panel_x + (panel_w - qr_size) / 2   # centred under the table
    qr_y = panel_y_top - ph - 0.3 * cm - qr_size
    c.rect(qr_x - 0.1 * cm, qr_y - 0.1 * cm, qr_size + 0.2 * cm, qr_size + 0.2 * cm,
           fill=1, stroke=1)
    c.drawImage(qr_img, qr_x, qr_y, width=qr_size, height=qr_size)
    c.setFont("Helvetica", 6)
    c.setFillColorRGB(0.2, 0.2, 0.2)
    c.drawCentredString(qr_x + qr_size / 2, qr_y - 0.3 * cm, qr_caption)
    c.restoreState()

    # ── 10. disclaimer footer (below the info panel / QR block) ──────────────
    block_bottom_y = qr_y - 0.5 * cm   # QR now sits below the table, so it's the lowest element
    disclaimer_lines = [
        "Plotmitra do not guarantee the correctness of the data. Data provided in this report is sourced from information available in the public domain.",
        "This data is to be used for information purposes only and cannot be used for any legal purpose.",
    ]
    c.saveState()
    c.setFont("Helvetica", 6.5)
    c.setFillColorRGB(0.40, 0.40, 0.42)
    fy = block_bottom_y - 0.4 * cm
    for line in disclaimer_lines:
        c.drawCentredString(PAGE_W / 2, fy, line)
        fy -= 0.35 * cm
    c.restoreState()

    c.save()

    # cleanup
    if sat_tmp is not None:
        try:
            os.unlink(sat_tmp.name)
        except Exception:
            pass

    return pdf_tmp.name




def _build_gut_kml(gut, village, taluka, district, geojson: dict) -> bytes:
    kml = simplekml.Kml()
    kml.document.name = f"Gut {gut}"

    for outer, holes in extract_rings(geojson):
        poly = kml.newpolygon(name=f"Gut {gut}")
        poly.outerboundaryis = [(lon, lat) for lon, lat in outer]
        if holes:
            poly.innerboundaryis = [[(lon, lat) for lon, lat in ring] for ring in holes]
        poly.style.linestyle.color = simplekml.Color.rgb(255, 201, 40)   # #FFC928
        poly.style.linestyle.width = 3
        poly.style.polystyle.fill = 0

    return kml.kml().encode("utf-8")
