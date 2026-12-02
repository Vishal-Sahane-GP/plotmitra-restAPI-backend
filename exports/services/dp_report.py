"""
The development plan (DP) report PDF (/api/dppdf/generate).
Drawing code copied unchanged from FastAPI's routes/exportdp.py, so the reports look exactly the same;
only the fonts folder moved (exports/fonts). Database reads are in exports/queries.py, the route in exports/views.py.
"""
import gzip
import io
import json
import logging
import math
import os
import re
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date

import matplotlib
matplotlib.use("Agg")
import cartopy.crs as ccrs  # noqa: E402
import cartopy.io.img_tiles as cimgt  # noqa: E402
import mapbox_vector_tile  # noqa: E402
import matplotlib.pyplot as plt  # noqa: E402
import matplotlib.ticker as mticker  # noqa: E402
import mercantile  # noqa: E402
import requests  # noqa: E402
from cartopy.io.img_tiles import GoogleTiles  # noqa: E402
from PIL import Image  # noqa: E402
from pydantic import BaseModel  # noqa: E402
from reportlab.lib import colors  # noqa: E402
from reportlab.lib import colors as rl_colors  # noqa: E402
from reportlab.lib.pagesizes import A4, landscape  # noqa: E402
from reportlab.lib.units import cm, mm  # noqa: E402
from reportlab.pdfbase import pdfmetrics  # noqa: E402
from reportlab.pdfbase.ttfonts import TTFont  # noqa: E402
from reportlab.pdfgen import canvas as rl_canvas  # noqa: E402
from reportlab.platypus import Table, TableStyle  # noqa: E402
from shapely.affinity import affine_transform  # noqa: E402
from shapely.geometry import shape  # noqa: E402
from shapely.ops import transform, unary_union  # noqa: E402

logger = logging.getLogger(__name__)

  # ========== SINGLE SOURCE OF TRUTH FOR MAP BOX DIMENSIONS ==========
MAP_BOX_WIDTH_PT = 7.1 * 72     # 504 pt
MAP_BOX_HEIGHT_PT = 7.1 * 72    # 360 pt
MAP_BOX_ASPECT = MAP_BOX_WIDTH_PT / MAP_BOX_HEIGHT_PT   # 1.4
    


# =============================================================================
# FONT SETUP
# =============================================================================

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
FONT_DIR = os.path.join(BASE_DIR, "fonts")
FONT_REGULAR = os.path.join(FONT_DIR, "NotoSansDevanagari-Regular.ttf")
FONT_BOLD = os.path.join(FONT_DIR, "NotoSansDevanagari-Bold.ttf")

def register_devanagari_fonts():
    """Register Devanagari fonts"""
    try:
        pdfmetrics.registerFont(TTFont("DevanagariRegular", FONT_REGULAR))
        pdfmetrics.registerFont(TTFont("DevanariBold", FONT_BOLD))
    except Exception as e:
        print(f"Font registration: {e}")

register_devanagari_fonts()


class PdfRequest(BaseModel):
    gut_number: str
    village: str
    taluka: str
    district: str
    edge_buffer: float = 100.0


class EsriWorldImagery(GoogleTiles):
    def _image_url(self, tile):
        x, y, z = tile
        return f"https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}"


# class GeoserverCachedTiles(GoogleTiles):
#     def _image_url(self, tile):
#         x, y, z = tile
#         y_tms = (2 ** z - 1) - y  # flip Y: XYZ -> TMS
#         return (
#             f"https://geoserver.geopulsea.com/geoserver/gwc/service/tms/1.0.0/"
#             f"dp:dplayers@EPSG:900913@png/{z}/{x}/{y_tms}.png"
#         )





class GeoserverCachedTiles(GoogleTiles):

    def _image_url(self, tile):
        x, y, z = tile
        # print(f"{z}/{x}/{y}")

        y_tms = (2**z - 1) - y

        return (
            # f"https://geoserver.geopulsea.com/geoserver/gwc/service/tms/1.0.0/"
            f"http://localhost:8080/geoserver/gwc/service/tms/1.0.0/"
            f"dp:dplayers@EPSG:900913@png/{z}/{x}/{y_tms}.png"
        )






PLU1_COLOR_MAP = {
    "Afforestation Zone": "#2E7D32", "Agriculture Zone G-1": "#8fff36",
    "Commercial Zone": "#5076f0", "Defence Zone": "#5D4037",
    "Forest Zone": "#1B5E20", "Gaothan": "#FBC02D",
    "Green Belt Zone": "#43A047", "Green Zone G-2": "#66BB6A",
    "Hill Top-Hill Slope Zone": "#81C784", "Industrial Zone": "#B0BEC5",
    "Logistic Zone": "#90A4AE", "MIDC": "#e80adf",
    "Public Semi-Public Zone": "#9575CD", "Public Utility Zone": "#7E57C2",
    "Quarry Zone": "#A1887F", "Residential Zone": "#fdf02a",
    "SEZ": "#607D8B", "Tourism Development Zone": "#00ACC1",
    "Traffic & Transportation Zone": "#ffffff", "Water Body": "#42A5F5",
}
PLU1_DEFAULT_COLOR = "#CCCCCC"


def fetch_plu1_features_for_tile(z, x, y):
    """Fetch and decode one MVT tile from plu1. Returns list of
    (shapely_geom_in_lonlat, broad_lu) tuples."""
    url = f"https://tiles.geopulsea.com/plu1/{z}/{x}/{y}"
    try:
        r = requests.get(url, timeout=10)
    except Exception as e:
        logger.warning(f"PLU1 tile fetch error {z}/{x}/{y}: {e}")
        return []

    if r.status_code != 200 or not r.content:
        return []

    data = r.content
    try:
        data = gzip.decompress(data)
    except OSError:
        pass  # already raw protobuf, not gzipped

    try:
        decoded = mapbox_vector_tile.decode(data)
    except Exception as e:
        logger.warning(f"PLU1 decode error {z}/{x}/{y}: {e}")
        return []

    layer = decoded.get("plu1")
    if not layer or not layer.get("features"):
        return []

    bounds = mercantile.bounds(x, y, z)

    logger.info(layer["extent"])
    extent = layer.get("extent", 4096)

    x_scale = (bounds.east - bounds.west) / extent
    y_scale = (bounds.south - bounds.north) / extent  # y flips
    matrix = [x_scale, 0, 0, y_scale, bounds.west, bounds.north]

    features = []
    for feat in layer["features"]:
        print(feat.get("properties"))  # look for survey_no / gut_no / parcel id
        break
        try:
            geom = shape(feat["geometry"])
            geom_lonlat = affine_transform(geom, matrix)
            broad_lu = feat.get("properties", {}).get("broad_lu", "")
            features.append((geom_lonlat, broad_lu))
        except Exception as e:
            logger.warning(f"PLU1 feature transform error: {e}")
            continue

    return features


def fetch_plu1_features_for_extent(min_lon, min_lat, max_lon, max_lat, zoom=16, max_workers=12):
    zoom = max(15, min(zoom, 22))
    all_features = []
    tiles = list(mercantile.tiles(min_lon, min_lat, max_lon, max_lat, [zoom]))
    logger.info(f"PLU1: fetching {len(tiles)} tiles at zoom {zoom}")

    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        features = fetch_plu1_features_for_tile(19, x, y)  # use real x,y from your last log
        for geom, broad_lu in features[:3]:
            print(broad_lu, geom.bounds)
            try:
                all_features.extend(future.result())
            except Exception as e:
                logger.warning(f"PLU1 tile fetch failed: {e}")

    logger.info(f"PLU1: {len(all_features)} features decoded")
    return all_features

# def draw_plu1_features(ax, features):
#     """Draw decoded plu1 polygons onto the cartopy axes."""
#     for geom, broad_lu in features:
#         color = PLU1_COLOR_MAP.get(broad_lu, PLU1_DEFAULT_COLOR)
#         if geom.geom_type == "Polygon":
#             polys = [geom]
#         elif geom.geom_type == "MultiPolygon":
#             polys = list(geom.geoms)
#         else:
#             continue
#         for poly in polys:
#             try:
#                 xs, ys = poly.exterior.xy
#                 ax.fill(xs, ys, facecolor=color, edgecolor="black",
#                         linewidth=0.3, alpha=0.5, zorder=1,
#                         transform=ccrs.PlateCarree())
#             except Exception as e:
#                 logger.warning(f"PLU1 draw error: {e}")
#                 continue





def draw_plu1_features(ax, features):
    """Draw each plu1 parcel as its own fill + thin outline,
    matching the MapLibre plu1_fill + plu1_outline layers."""
    for geom, broad_lu in features:
        if geom.is_empty:
            continue
        color = PLU1_COLOR_MAP.get(broad_lu, PLU1_DEFAULT_COLOR)

        polys = [geom] if geom.geom_type == "Polygon" else \
                list(geom.geoms) if geom.geom_type == "MultiPolygon" else []

        for poly in polys:
            try:
                xs, ys = poly.exterior.xy
                ax.fill(xs, ys, facecolor=color, edgecolor="black",
                        linewidth=0.3, alpha=0.6, zorder=1,
                        transform=ccrs.PlateCarree())
                for interior in poly.interiors:
                    ixs, iys = interior.xy
                    ax.fill(ixs, iys, facecolor="white", edgecolor="none",
                            alpha=1.0, zorder=1.1, transform=ccrs.PlateCarree())
            except Exception as e:
                logger.warning(f"PLU1 draw error: {e}")

def calculate_zoom_level(width_meters, fig_width_inch, dpi):
    resolution = width_meters / (fig_width_inch * dpi)  # meters per pixel
    zoom = math.log2(156543.03392 / resolution)
    return round(zoom, 2)


def addline(p, x=70, y=70, texts="abc", fontsize=12, font="Times-Roman", uppercase=False, color='black', align='left'):
    paddingx, paddingy = A4
    x1 = (paddingx * (x / 100))
    y1 = (paddingy * (y / 100))
    
    text_width = p.stringWidth(texts, font, fontsize)
    if align == 'center':
        x1 = x1 - (text_width / 2)
    elif align == 'right':
        x1 = x1 - text_width
    
    p.setFont(font, fontsize)
    p.setFillColor(color)
    texts = texts.upper() if uppercase else texts
    p.drawString(x1, y1, texts)

def addlinec(p, x=70, y=70, texts="abc", forntsize=12, font="Times-Roman", uppercase=False, color='black', align='left', wrappwidth=500, underline=False):
    paddingx, paddingy = A4
    x1 = (paddingx * (x / 100))
    y1 = (paddingy * (y / 100))
    
    texts = texts.upper() if uppercase else texts
    
    # --- split into bold/plain chunks first ---
    chunks = []
    for part in re.split(r'(<b>.*?</b>)', texts, flags=re.DOTALL):
        if not part:
            continue
        if part.startswith("<b>") and part.endswith("</b>"):
            chunks.append((part[3:-4], "Times-Bold"))
        else:
            chunks.append((part, font))
    
    # --- word-based wrapping ---
    cursor_x = x1
    line_parts = []
    line_width = 0
    
    for text, fnt in chunks:
        text = text.replace("\t", "    ")
        words = re.findall(r'\S+\s*', text)
        for w in words:
            if not w:
                continue
            word_width = p.stringWidth(w + " ", fnt, forntsize)
            if line_width + word_width > wrappwidth:  # wrap
                # flush current line
                for txt, fontname in line_parts:
                    p.setFont(fontname, forntsize)
                    p.setFillColor(color)
                    p.drawString(cursor_x, y1, txt)
                    cursor_x += p.stringWidth(txt, fontname, forntsize)
                
                # underline if requested
                if underline:
                    descent = forntsize * 0.2
                    p.setStrokeColor(color)
                    p.line(x1, y1 - descent, cursor_x, y1 - descent)
                
                # new line
                y1 -= forntsize * 1.2
                cursor_x = x1
                line_parts = [(w + " ", fnt)]
                line_width = word_width
            else:
                line_parts.append((w + " ", fnt))
                line_width += word_width
    
    if line_parts:
        cursor_x = x1
        for txt, fontname in line_parts:
            p.setFont(fontname, forntsize)
            p.setFillColor(color)
            p.drawString(cursor_x, y1, txt)
            cursor_x += p.stringWidth(txt, fontname, forntsize)
        
        if underline:
            descent = forntsize * 0.2
            p.setStrokeColor(color)
            p.line(x1, y1 - descent, cursor_x, y1 - descent)
    
    return x1, y1, (cursor_x, y1)



def points_to_percent(x_points, y_points):
    paddingx, paddingy = A4  # Assuming A4 is (595.27, 841.89) for A4 portrait
    x_percent = (x_points / paddingx) * 100
    y_percent = (y_points / paddingy) * 100
    return x_percent, y_percent






# GEOMETRY HELPERS
# =============================================================================

def extract_rings(geojson):
    """Extract rings from GeoJSON polygon/multipolygon"""
    t, c = geojson["type"], geojson["coordinates"]
    if t == "Polygon":
        yield c[0], c[1:]
    elif t == "MultiPolygon":
        for poly in c:
            yield poly[0], poly[1:]

def extract_linestrings(geojson):
    """Extract linestrings from GeoJSON"""
    t, c = geojson["type"], geojson["coordinates"]
    if t == "LineString":
        yield c
    elif t == "MultiLineString":
        for line in c:
            yield line

def haversine_m(lon1, lat1, lon2, lat2):
    """Calculate distance in meters using Haversine formula"""
    R = 6371000
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlam = math.radians(lon2 - lon1)
    a = math.sin(dphi/2)**2 + math.cos(phi1)*math.cos(phi2)*math.sin(dlam/2)**2
    return R * 2 * math.atan2(math.sqrt(a), math.sqrt(1-a))

# =============================================================================
# CARTOPY MAP RENDERING WITH BUFFER
# =============================================================================

def calculate_extent_with_margin(min_lon, min_lat, max_lon, max_lat):
    """
    Use feature extent directly with minimal safety margin (1%).
    Fixed image size (8×6.5 inches @100 DPI) handles the scaling automatically.
    
    GIS Principle: Feature extent = actual data bounds
    Scaling: Image size (fixed) + DPI (fixed) = automatic proper scale
    """
    lon_extent = max_lon - min_lon
    lat_extent = max_lat - min_lat
    
    # Only 1% safety margin (not 40-60%)
    safety_margin = 0.01
    
    extent_min_lon = min_lon - (lon_extent * safety_margin)
    extent_max_lon = max_lon + (lon_extent * safety_margin)
    extent_min_lat = min_lat - (lat_extent * safety_margin)
    extent_max_lat = max_lat + (lat_extent * safety_margin)
    
    # Feature size in meters
    feature_m = max(lon_extent, lat_extent) * 111320
   
    
    return extent_min_lon, extent_max_lon, extent_min_lat, extent_max_lat
 



def calculate_extent_with_fixed_aspect(min_lon, min_lat, max_lon, max_lat, 
                                         fig_width_in, fig_height_in, 
                                         safety_margin=0.05):
    """
    Adjust the extent so its aspect ratio matches the fixed figure's aspect ratio.
    Expands the shorter dimension symmetrically around the data's center,
    rather than stretching/distorting the actual features.
    """
    target_aspect = fig_width_in / fig_height_in  # e.g. 8 / 6.5

    lon_extent = max_lon - min_lon
    lat_extent = max_lat - min_lat

    center_lon = (min_lon + max_lon) / 2
    center_lat = (min_lat + max_lat) / 2

    # Correct for the fact that 1° longitude != 1° latitude in real-world distance
    meters_per_deg_lon = 111320 * math.cos(math.radians(center_lat))
    meters_per_deg_lat = 111320

    # Convert extents to meters to compare "true" ground distance, not raw degrees
    lon_extent_m = lon_extent * meters_per_deg_lon
    lat_extent_m = lat_extent * meters_per_deg_lat

    current_aspect_m = lon_extent_m / lat_extent_m

    if current_aspect_m < target_aspect:
        # Data is too "tall" relative to target -> widen longitude span
        new_lon_extent_m = lat_extent_m * target_aspect
        new_lon_extent = new_lon_extent_m / meters_per_deg_lon
        min_lon = center_lon - new_lon_extent / 2
        max_lon = center_lon + new_lon_extent / 2
    else:
        # Data is too "wide" relative to target -> extend latitude span
        new_lat_extent_m = lon_extent_m / target_aspect
        new_lat_extent = new_lat_extent_m / meters_per_deg_lat
        min_lat = center_lat - new_lat_extent / 2
        max_lat = center_lat + new_lat_extent / 2

    # Apply a small safety margin on top so features aren't flush against the frame
    lon_span = max_lon - min_lon
    lat_span = max_lat - min_lat
    min_lon -= lon_span * safety_margin
    max_lon += lon_span * safety_margin
    min_lat -= lat_span * safety_margin
    max_lat += lat_span * safety_margin

    return min_lon, max_lon, min_lat, max_lat

def add_scale_bar(ax, extent_min_lon, extent_max_lon, extent_min_lat, extent_max_lat):
    """
    Draw a simple scale bar (bottom-center) showing real-world distance,
    accounting for longitude compression at this latitude.
    """
    # Reference latitude = center of the map extent
    ref_lat = (extent_min_lat + extent_max_lat) / 2

    # Meters per degree of longitude at this latitude
    meters_per_deg_lon = 111320 * math.cos(math.radians(ref_lat))

    # Total map width in meters
    map_width_m = (extent_max_lon - extent_min_lon) * meters_per_deg_lon

    # Pick a "nice" round bar length (~15-20% of map width)
    target_m = map_width_m * 0.18
    magnitude = 10 ** math.floor(math.log10(target_m))
    nice_steps = [1, 2, 5, 10]
    bar_length_m = min(nice_steps, key=lambda x: abs(x * magnitude - target_m)) * magnitude

    # Convert bar length back to degrees longitude
    bar_length_deg = bar_length_m / meters_per_deg_lon

    # Position: bottom-center of the map, in data coordinates
    x_start = extent_min_lon + (extent_max_lon - extent_min_lon) * 0.38
    x_end = x_start + bar_length_deg
    y_pos = extent_min_lat + (extent_max_lat - extent_min_lat) * 0.04

    # Draw the bar (black line with end ticks)
    ax.plot([x_start, x_end], [y_pos, y_pos], color='black', linewidth=2,
             transform=ccrs.PlateCarree(), zorder=150)
    tick_h = (extent_max_lat - extent_min_lat) * 0.006
    for x in [x_start, x_end]:
        ax.plot([x, x], [y_pos - tick_h, y_pos + tick_h], color='black',
                 linewidth=2, transform=ccrs.PlateCarree(), zorder=150)

    # Label
    if bar_length_m >= 1000:
        label = f"{bar_length_m/1000:.1f} km"
    else:
        label = f"{bar_length_m:.0f} m"

    ax.text((x_start + x_end) / 2, y_pos + tick_h * 3, label,
             fontsize=8, fontweight='bold', color='black',
             ha='center', va='bottom', zorder=150,
             transform=ccrs.PlateCarree(),
             bbox=dict(boxstyle='round,pad=0.15', facecolor='white',
                        edgecolor='black', linewidth=0.6, alpha=0.85))

    # print(f"Scale bar added: {label}")





def draw_asr_rate_table(p, x, y_top, width, asr_data):
    if not asr_data:
        logger.info("No ASR data to render")
        return y_top

    urban = asr_data.get("urban_rates") or []
    rural = asr_data.get("rural_rates") or []

    if urban:
        data = [["Subdivision", "Survey Key", "Open Land", "Residential", "Office", "Shop", "Industrial", "Unit"]]
        for row in urban:
            data.append([
                str(row.get("subdivision", "")),
                str(row.get("survey_key", "")),
                str(row.get("open_land", "")),
                str(row.get("residential", "")),
                str(row.get("office", "")),
                str(row.get("shop", "")),
                str(row.get("industrial", "")),
                str(row.get("unit", "")),
            ])
        col_widths = [width * w for w in (0.22, 0.13, 0.11, 0.13, 0.11, 0.11, 0.11, 0.08)]

        table = Table(data, colWidths=col_widths)
        table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), rl_colors.HexColor("#2c3e50")),
            ('TEXTCOLOR', (0, 0), (-1, 0), rl_colors.white),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),   # header row only — English
            ('FONTSIZE', (0, 0), (-1, -1), 7),
            ('GRID', (0, 0), (-1, -1), 0.5, rl_colors.black),
            ('ROWBACKGROUNDS', (0, 1), (-1, -1), [rl_colors.white, rl_colors.HexColor("#f2f2f2")]),
            ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('TOPPADDING', (0, 0), (-1, -1), 4),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
            ('FONTNAME', (0, 1), (-1, -1), 'DevanagariRegular'),  # ALL data rows, ALL columns — last rule wins, nothing overwrites it
        ]))

    elif rural:
        data = [["Assessment Type", "Range", "Rate", "Unit"]]
        for row in rural:
            data.append([
                str(row.get("assessment_type", "")),
                str(row.get("assessment_range", "")),
                str(row.get("rate", "")),
                str(row.get("unit", "")),
            ])
        col_widths = [width * w for w in (0.35, 0.25, 0.20, 0.20)]

        table = Table(data, colWidths=col_widths)
        table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), rl_colors.HexColor("#2c3e50")),
            ('TEXTCOLOR', (0, 0), (-1, 0), rl_colors.white),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),   # header row only — English
            ('FONTSIZE', (0, 0), (-1, -1), 7),
            ('GRID', (0, 0), (-1, -1), 0.5, rl_colors.black),
            ('ROWBACKGROUNDS', (0, 1), (-1, -1), [rl_colors.white, rl_colors.HexColor("#f2f2f2")]),
            ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('TOPPADDING', (0, 0), (-1, -1), 4),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
            ('FONTNAME', (0, 1), (-1, -1), 'DevanagariRegular'),  # ALL data rows, ALL columns — last rule wins, nothing overwrites it
        ]))
    else:
        logger.info("No ASR rate rows to render (both urban and rural empty)")
        return y_top

    table_w, table_h = table.wrapOn(p, width, 500)
    table_y = y_top - table_h
    table.drawOn(p, x, table_y)

    return table_y






def generate_cartopy_map_with_buffer(target_rows, edge_rows, buffer_geojson, 
                                    min_lon, min_lat, max_lon, max_lat, 
                                    gut_number, village, buffer_metres):
    t0 = time.time()
    logger.info(f"\n Rendering Cartopy map (Target Boundary)...")

    FIG_WIDTH_IN = 12
    FIG_HEIGHT_IN = FIG_WIDTH_IN / MAP_BOX_ASPECT
    DPI = 100

    extent_min_lon, extent_max_lon, extent_min_lat, extent_max_lat = \
        calculate_extent_with_fixed_aspect(
            min_lon, min_lat, max_lon, max_lat,
            FIG_WIDTH_IN, FIG_HEIGHT_IN,
            safety_margin=0.05
        )

    fig = plt.figure(figsize=(FIG_WIDTH_IN, FIG_HEIGHT_IN), dpi=DPI)
    ax = plt.axes(projection=ccrs.PlateCarree())

    fig.subplots_adjust(left=0.03, right=0.97, top=0.97, bottom=0.03)

    ax.set_extent([extent_min_lon, extent_max_lon, extent_min_lat, extent_max_lat],
                  crs=ccrs.PlateCarree())
    ax.axis('off')

    t_setup = time.time()
    logger.info(f"MAP_RENDER figure_setup={t_setup - t0:.2f}s")

    # ========== SATELLITE BASEMAP (Esri tiles) ==========
    t_wms = t_setup  # fallback in case tile/wms blocks raise before assigning
    try:
        tiler = EsriWorldImagery()

        width_meters = (extent_max_lon - extent_min_lon) * 111320 * math.cos(
            math.radians((extent_min_lat + extent_max_lat) / 2)
        )
        dpi = 100
        zoom = calculate_zoom_level(width_meters, FIG_WIDTH_IN, dpi)
        zoom = max(1, min(int(zoom), 19))

        ax.add_image(tiler, zoom, zorder=0)
        t_tiles = time.time()
        logger.info(f"MAP_RENDER esri_tiles={t_tiles - t_setup:.2f}s (zoom={zoom})")

        try:
            gwc_tiler = GeoserverCachedTiles()
            ax.add_image(gwc_tiler, zoom, zorder=1, alpha=1)
            t_wms = time.time()
            logger.info(f"MAP_RENDER gwc_layer={t_wms - t_tiles:.2f}s")
            logger.info("GWC cached layer added")
        except Exception as e:
            t_wms = time.time()
            logger.warning(f"GWC layer error: {e}")

        try:
            t_plu1_start = time.time()
            # plu1_features = fetch_plu1_features_for_extent(
            #     extent_min_lon, extent_min_lat, extent_max_lon, extent_max_lat,
            #     zoom=16
            # )

            # plu1_features = fetch_plu1_features_for_extent(
            #     extent_min_lon, extent_min_lat, extent_max_lon, extent_max_lat,
            #     zoom=zoom   # use higher zoom = less geometry simplification
            # )

            plu1_features = fetch_plu1_features_for_extent(
                extent_min_lon, extent_min_lat, extent_max_lon, extent_max_lat,
                zoom=min(zoom + 1, 19)   # one level higher than satellite, cap at 19
            )
            draw_plu1_features(ax, plu1_features)
            logger.info(f"MAP_RENDER plu1_layer={time.time() - t_plu1_start:.2f}s ({len(plu1_features)} features)")
        except Exception as e:
            logger.warning(f"PLU1 layer error: {e}")
    except Exception as e:
        t_wms = time.time()
        logger.warning(f"Basemap error: {e}")

    # ========== LAT/LON GRID ==========
    

    gl = ax.gridlines(
        crs=ccrs.PlateCarree(),
        draw_labels=True,
        linewidth=1.0,
        color='white',
        alpha=0.9,
        linestyle='--',
        zorder=1
    )

    gl.top_labels = True
    gl.right_labels = True

    gl.xformatter = mticker.FuncFormatter(lambda x, _: f"{x:.4f}°")
    gl.yformatter = mticker.FuncFormatter(lambda y, _: f"{y:.4f}°")

    gl.xlocator = mticker.MaxNLocator(nbins=4)
    gl.ylocator = mticker.MaxNLocator(nbins=4)

    gl.xlabel_style = {'size': 12, 'color': 'black'}
    gl.ylabel_style = {'size': 12, 'color': 'black', 'rotation': 90}

    logger.info("Lat/Lon grid added (decimal degrees)")

    try:
        # ax.background_patch.set_facecolor('#e6f2ff')
        ax.set_facecolor('#e6f2ff')
    except Exception as e:
        logger.warning(f"Tile error: {e}")

    t_grid = time.time()
    logger.info(f"MAP_RENDER gridlines={t_grid - t_wms:.2f}s")

    # ========== LAYER 1: ADJACENT GUT BOUNDARIES (RED DASHED) ==========
    for row in edge_rows:
        geojson_str = row[5]
        label_geojson_str = row[6]
        label = str(row[1])
        if geojson_str:
            try:
                gj = json.loads(geojson_str)
                geom = shape(gj)

                if geom.geom_type == 'MultiLineString':
                    for line in geom.geoms:
                        coords = list(line.coords)
                        xs, ys = zip(*coords)
                        ax.plot(xs, ys, color='red', linewidth=1, zorder=2,
                               linestyle='--', transform=ccrs.PlateCarree())
                elif geom.geom_type == 'LineString':
                    coords = list(geom.coords)
                    xs, ys = zip(*coords)
                    ax.plot(xs, ys, color='red', linewidth=2, zorder=2,
                           linestyle='--', transform=ccrs.PlateCarree())

                mid = None
                if label_geojson_str:
                    try:
                        label_gj = json.loads(label_geojson_str)
                        label_pt = shape(label_gj)
                        mid = label_pt
                    except Exception as e:
                        logger.warning(f"Label point error: {e}")

                if mid is None:
                    if geom.geom_type == 'MultiLineString':
                        longest = max(geom.geoms, key=lambda g: g.length)
                        mid = longest.interpolate(0.5, normalized=True)
                    elif geom.geom_type == 'LineString':
                        mid = geom.interpolate(0.5, normalized=True)

                if mid:
                    ax.text(mid.x, mid.y, f"Gut {label}",
                           fontsize=8, fontweight='bold', color='darkred',
                           ha='center', va='center', zorder=50,
                           transform=ccrs.PlateCarree(),
                           bbox=dict(boxstyle='round,pad=0.2', facecolor='white',
                                    edgecolor='red', alpha=0.85, linewidth=0.3))

            except Exception as e:
                logger.warning(f" Edge error: {e}")

    # ========== LAYER 2: TARGET POLYGON (BLUE) ==========
    for row in target_rows:
        if row.geojson:
            try:
                gj = json.loads(row.geojson)
                geom = shape(gj)

                if geom.geom_type == 'Polygon':
                    xs, ys = geom.exterior.xy
                    ax.plot(xs, ys, color='blue', linewidth=3, zorder=5,
                           transform=ccrs.PlateCarree())

                elif geom.geom_type == 'MultiPolygon':
                    largest = max(geom.geoms, key=lambda g: g.area)
                    xs, ys = largest.exterior.xy
                    ax.plot(xs, ys, color='blue', linewidth=3, zorder=5,
                           transform=ccrs.PlateCarree())

                c = geom.centroid
                ax.text(c.x, c.y, f"Gut {row.guts}",
                       fontsize=12, fontweight='bold', color='darkblue',
                       ha='center', va='center', zorder=100,
                       transform=ccrs.PlateCarree(),
                       bbox=dict(boxstyle='round,pad=0.35', facecolor='white',
                                edgecolor='darkblue', linewidth=1.5, alpha=0.9))

            except Exception as e:
                logger.warning(f"Polygon error: {e}")

    # ========== SCALE BAR ==========
    add_scale_bar(ax, extent_min_lon, extent_max_lon, extent_min_lat, extent_max_lat)

    t_vector = time.time()
    logger.info(f"MAP_RENDER vector_drawing={t_vector - t_grid:.2f}s")

    # Convert to PNG
    buf = io.BytesIO()
    plt.savefig(buf, format='png', dpi=100, pad_inches=0.0005)
    plt.close(fig)

    t_save = time.time()
    logger.info(f"MAP_RENDER savefig={t_save - t_vector:.2f}s | total_map_render={t_save - t0:.2f}s")

    buf.seek(0)
    map_image = Image.open(buf)
    map_image.load()
    return map_image



# =============================================================================
# CANVAS TEXT RENDERING HELPERS
# =============================================================================

def points_to_percent(x_points, y_points):
    """Convert points to page percentage"""
    paddingx, paddingy = (A4)
    return (x_points / paddingx) * 100, (y_points / paddingy) * 100

# =============================================================================
# PDF GENERATION
# =============================================================================

def generate_pdf_with_cartopy_map(
    gut_number: str,
    village: str,
    taluka: str,
    district: str,
    edge_buffer: float,
    map_image,
    asr_data: dict = None  ,
    spatial_matches: list = None, 
) -> str:
    """Generate PDF with text header + embedded Cartopy map"""
    


    map_width = MAP_BOX_WIDTH_PT    # ✅ same source, guaranteed consistent
    map_height = MAP_BOX_HEIGHT_PT
    map_x = 45
    map_y = 250
    
    # Save map temporarily
    map_tmp = tempfile.NamedTemporaryFile(suffix=".png", delete=False)
    map_image.save(map_tmp.name, "PNG")
    map_tmp.close()
    
    # Create PDF
    pdf_tmp = tempfile.NamedTemporaryFile(suffix=".pdf", delete=False)
    pdf_path = pdf_tmp.name
    pdf_tmp.close()
    
    p = rl_canvas.Canvas(pdf_path, pagesize=(A4))
    width, height =(A4)
    
    # ========== HEADER SECTION ==========
    startingx = 40
    # Title at top
    addline(p, x=50, y=95, texts="FEASIBILITY REPORT", fontsize=18, font="Times-Bold", color='black', align='center')
    # gutname = {gut_number}
    gutname = f"Gut No: {gut_number}"  # ✅ This creates a STRING
    a,b,(xp1,yp1) = addlinec(p, x=10, y=92, texts=gutname,forntsize=12,font="Times-Roman",color='black',align='center',wrappwidth=300,underline=False, uppercase=False)
    # xp1,yp1 = c
    x_percent, y_percent = points_to_percent(xp1,yp1)
    txt = f"Village:- {village}"
    a,b,(xp1,yp1) =addlinec(p,x=x_percent +4 , y=y_percent, texts=txt, color='black', align='center' ,uppercase=False, wrappwidth =300, font = "DevanagariRegular")

    x_percent, y_percent = points_to_percent(xp1,yp1)
    txt = f"Taluka:- {taluka}"
    a,b,(xp1,yp1) =addlinec(p,x=x_percent +4 , y=y_percent, texts=txt, color='black', align='center' ,uppercase=False, wrappwidth =300, font = "DevanagariRegular")

    x_percent, y_percent = points_to_percent(xp1,yp1)
    txt = f"District:- {district}"
    a,b,(xp1,yp1) =addlinec(p,x=x_percent +4 , y=y_percent, texts=txt, color='black', align='center' ,uppercase=False, wrappwidth =300, font = "DevanagariRegular")
    
    
    try:

        img_w_px, img_h_px = map_image.size
        actual_aspect = img_w_px / img_h_px
        # print(f"Image: {img_w_px}x{img_h_px}px, aspect={actual_aspect:.4f} (expected {MAP_BOX_ASPECT:.4f})")
        p.drawImage(map_tmp.name,
                   x=map_x,
                   y=map_y,
                   width=map_width,
                   height=map_height,
                   preserveAspectRatio=True)
        # print("Cartopy map embedded")
        p.setStrokeColor(colors.black)
        p.setLineWidth(1.5)
        # p.rect(map_x, map_y, map_width, map_height, stroke=1, fill=0)
        # print("Border drawn around map box")


        # ========== LEGEND (BOTTOM-LEFT OF RECTANGLE) ==========
        legend_x = map_x + 20
        legend_y = map_y + 32
        legend_w = 130
        legend_h = 32

        p.setFillColor(colors.white)
        p.setStrokeColor(colors.black)
        p.setLineWidth(0.8)
        p.rect(legend_x, legend_y, legend_w, legend_h, stroke=1, fill=1)

        # Gut Boundary swatch (blue outline box)
        swatch_x = legend_x + 6
        swatch_y1 = legend_y + legend_h - 12
        p.setStrokeColor(colors.blue)
        p.setLineWidth(1.5)
        p.rect(swatch_x, swatch_y1 - 5, 14, 8, stroke=1, fill=0)
        p.setFillColor(colors.black)
        p.setFont("Helvetica", 7)
        p.drawString(swatch_x + 20, swatch_y1 - 3, "Gut Boundary")

        # Adjacent Boundaries swatch (red dashed line)
        swatch_y2 = legend_y + 8
        p.setStrokeColor(colors.red)
        p.setLineWidth(1.5)
        p.setDash(3, 2)
        p.line(swatch_x, swatch_y2, swatch_x + 14, swatch_y2)
        p.setDash()  # reset dash
        p.setFillColor(colors.black)
        p.drawString(swatch_x + 20, swatch_y2 - 2, "Adjacent Boundaries")

        # print("Legend drawn at bottom-left of rectangle")

        # ========== NORTH ARROW (BOTTOM-RIGHT OF RECTANGLE) ==========
        arrow_cx = map_x + map_width - 40
        arrow_cy = map_y + 50
        radius = 18

        # Outer circle background
        p.setFillColor(colors.white)
        p.setStrokeColor(colors.black)
        p.setLineWidth(1.2)
        p.circle(arrow_cx, arrow_cy, radius, stroke=1, fill=1)

        # Solid triangular arrowhead (pointing up), sitting in the upper half of the circle
        arrow_path = p.beginPath()
        arrow_path.moveTo(arrow_cx, arrow_cy + radius - 3)        # tip
        arrow_path.lineTo(arrow_cx - 3, arrow_cy + 1)             # bottom-left
        arrow_path.lineTo(arrow_cx + 3, arrow_cy + 1)             # bottom-right
        arrow_path.close()
        p.setFillColor(colors.black)
        p.setStrokeColor(colors.black)
        p.drawPath(arrow_path, stroke=1, fill=1)

        # Shaft connecting arrowhead down toward center
        p.setLineWidth(1.8)
        p.line(arrow_cx, arrow_cy + 2, arrow_cx, arrow_cy - 4)

        # "N" label below the arrow, clearly separated
        p.setFillColor(colors.black)
        p.setFont("Helvetica-Bold", 8)
        p.drawCentredString(arrow_cx, arrow_cy - radius + 4, "N")

        # print("North arrow drawn at bottom-right of rectangle")

    except Exception as e:
        print(f" Map embedding error: {e}")



    # ========== ASR RATE TABLE (BELOW THE RECTANGLE) ==========
    table_top_y = map_y - 15   # small gap below the map rectangle
    table_x = map_x
    table_width = map_width

    if asr_data:
        logger.info(f"{asr_data} -------------------------------")
        p.setFont("Helvetica-Bold", 10)
        p.setFillColor(colors.black)
        p.drawString(table_x, table_top_y, f"ASR Rates ({asr_data.get('year', '')})")
        table_top_y -= 14

        table_top_y = draw_asr_rate_table(p, table_x, table_top_y, table_width, asr_data)   # ✅ reassigned
    else:
        p.setFont("Helvetica", 9)
        p.setFillColor(colors.grey)
        p.drawString(table_x, table_top_y, "ASR rate data not available")
        table_top_y -= 20   # ✅ advance even in the no-data case



    if spatial_matches:
        table_top_y -= 15  # gap below previous table
        p.setFont("Helvetica-Bold", 10)
        p.setFillColor(colors.HexColor("#8B0000"))
        p.drawString(table_x, table_top_y, "Restrictions / Zones Intersecting This Plot")
        table_top_y -= 14
        table_top_y = draw_spatial_intersect_table(p, table_x, table_top_y, table_width, spatial_matches)
        




    footer_text = "Note: this report is generated for general understanding, not recommended for any government use."
    p.setFont("Helvetica-Oblique", 6)
    p.setFillColor(colors.grey)
    p.drawCentredString(width / 2, 20, footer_text)  # 20pt from bottom edge

  
    try:
        os.unlink(map_tmp.name)
    except:
        pass

    p.save()  # ADD THIS LINE
    # print(f"PDF saved: {pdf_path}\n")
    return pdf_path



def draw_spatial_intersect_table(p, x, y_top, width, spatial_matches):
    """
    Draw a table listing which restriction/zone layers the gut intersects with.
    For Aviation Zones, also show allowed height from MSL based on elevation.
    Anchored so its TOP edge is at y_top. Returns bottom y-coordinate.
    """
    if not spatial_matches:
        return y_top

    data = [["Layer", "Matched Features"]]
    for result in spatial_matches:
        summary_parts = []

        if result.layer == "Aviation Zones":
            # Special handling — include elevation/allowed height info
            for feature in result.features[:3]:
                if "error" in feature:
                    continue
                zone = feature.get("zone") or feature.get("Zone") or ""
                elevation = feature.get("elevation")
                pheight = feature.get("pheight")

                parts = []
                if zone:
                    parts.append(str(zone))
                if elevation is not None:
                    parts.append(f"Allowed height from MSL: {elevation}")
                elif pheight is not None:
                    parts.append(f"Permissible height: {pheight}")

                if parts:
                    summary_parts.append(" | ".join(parts))
        else:
            for feature in result.features[:3]:
                if "error" in feature:
                    continue
                label = next((str(v) for v in feature.values() if v), "")
                if label:
                    summary_parts.append(label)

        summary = ", ".join(summary_parts) if summary_parts else f"{result.count} feature(s)"
        if result.count > 3:
            summary += f" (+{result.count - 3} more)"

        data.append([result.layer, summary])

    col_widths = [width * 0.3, width * 0.7]

    table = Table(data, colWidths=col_widths)
    table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), rl_colors.HexColor("#8B0000")),
        ('TEXTCOLOR', (0, 0), (-1, 0), rl_colors.white),
        ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
        ('FONTSIZE', (0, 0), (-1, -1), 7),
        ('GRID', (0, 0), (-1, -1), 0.5, rl_colors.black),
        ('ROWBACKGROUNDS', (0, 1), (-1, -1), [rl_colors.white, rl_colors.HexColor("#fdecea")]),
        ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('TOPPADDING', (0, 0), (-1, -1), 4),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
        ('FONTNAME', (0, 1), (-1, -1), 'DevanagariRegular'),
    ]))

    table_w, table_h = table.wrapOn(p, width, 500)
    table_y = y_top - table_h
    table.drawOn(p, x, table_y)

    return table_y
