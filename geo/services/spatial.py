"""
Which map layers a drawn shape or plot touches (FastAPI's spatial_intersect.py and getdpinfo.py).
To add a layer, add one entry to the list.

kind: how the app shows a matched layer — "restriction" (Any restrictions?), "advantage" (Any advantages?)
or "both". Left out = "restriction". note: optional short line the app shows with an advantage.
A new advantage layer needs only its table and one entry here; the app picks it up without an update.
"""
import json
import logging
import re

from django.db import InterfaceError, OperationalError

from common.db import fetch_all
from common.exceptions import ApiError

logger = logging.getLogger(__name__)

# electric_layer's subcategor (OSM labels) -> what the app shows
ELECTRIC_TYPES = {
    "poles_buffer": "Transmission tower",
    "Transmission line (power=line)": "Transmission line",
    "Distribution line (power=minor_line)": "Distribution line",
    "Power cable (power=cable)": "Power cable",
    "Substation": "Substation",
}


def voltage_label(value: str | None) -> str | None:
    """Volts as OSM writes them -> readable: "220000;132000" -> "220 kV / 132 kV", "433" -> "433 V", "0" or empty -> None"""
    volts = [int(v) for v in re.split(r"[;,\-]", value or "") if v.strip().isdigit() and int(v) > 0]
    return " / ".join(f"{v / 1000:g} kV" if v >= 1000 else f"{v} V" for v in volts) or None


def clean_electric(row: dict) -> dict:
    buffer = float(row["buff_dist"] or 0)
    return {
        "type": ELECTRIC_TYPES.get(row["subcategor"], row["subcategor"]),
        "voltage": voltage_label(row["voltage"]),
        "operator": row["operator"],
        "buffer_m": (int(buffer) if buffer.is_integer() else round(buffer, 1)) or None,
    }


def clean_midc(row: dict) -> dict:
    area = row["midc_area"]
    return {
        "name": row["ia_name"],
        "code": row["midccode"],
        "area_ha": round(float(area), 1) if area is not None else None,
    }


# name: shown in the reply; table / geom_col: exact (case-sensitive) names; attributes: columns returned;
# srid: the geometry column's projection, only needed when it is not 4326; kind / note: see the top of this file
SPATIAL_LAYERS = [
    {"name": "TOD Zones", "table": "todzones", "geom_col": "geom", "srid": 32643, "attributes": ["remark", "stationnam", "city"],
     "kind": "both", "note": "FSI may increase near the metro station"},
    {"name": "Aviation Zones", "table": "pune_aviation_data", "geom_col": "geom",
     "attributes": ["zone", "distance", "elevation", "Zone", "Remark", "pheight"], "kind": "restriction"},
    {"name": "Water Body", "table": "Waterbody", "geom_col": "Shape",
     "attributes": ["WB_NAME", "WB_TYPE", "WB_QUALITY", "PROJ_NAME", "REMARK"], "kind": "restriction"},
    {"name": "River", "table": "River_MH", "geom_col": "geom", "attributes": ["RIVNAME", "RIPCODE", "REMARK"], "kind": "restriction"},
    {"name": "Hill Station", "table": "Hill_Station", "geom_col": "geom", "attributes": ["Name", "Type", "Area_In_Ha"], "kind": "restriction"},
    {"name": "congested area", "table": "congested_area", "geom_col": "geom", "attributes": ["congested"], "kind": "restriction"},
    {"name": "restrictions", "table": "restrictions", "geom_col": "geom", "attributes": ["name"], "kind": "restriction"},
    {"name": "Electric Line / Tower Buffer", "table": "electric_layer", "geom_col": "geom", "database": "overlays", "attributes": ["subcategor", "voltage", "operator", "buff_dist"], "kind": "restriction", "clean": clean_electric,"clear_note": "No electric line or tower crosses this plot"},
    {"name": "MIDC Industrial Area", "table": "midc_boundries", "geom_col": "geom", "database": "overlays",
     "attributes": ["ia_name", "midccode", "midc_area"], "kind": "restriction", "clean": clean_midc,
     "clear_note": "Plot is not inside any MIDC industrial area"},
]

# mode "exists": only Yes/No. value_field becomes the "zone"; layers with the same group are joined into one.
DP_LAYERS = [
    {"name": "Development Plan (DP)", "table": "DP", "geom_col": "geom", "attributes": ["landuse"],
     "mode": "attributes", "short_key": "dp", "value_field": "landuse", "group": "landuse"},
    {"name": "Regional Plan (RP)", "table": "RP", "geom_col": "geom", "attributes": ["ZONE"],
     "mode": "attributes", "short_key": "rp", "value_field": "ZONE", "group": "rp"},
    {"name": "DP Roads", "table": "DPROADS", "geom_col": "geom", "attributes": [],
     "mode": "exists", "short_key": "dproads", "value_field": "intersect", "group": "dproads"},
    {"name": "PLU Zone", "table": "plu1", "geom_col": "geom", "attributes": ["broad_lu"],
     "mode": "attributes", "short_key": "plu", "value_field": "broad_lu", "group": "landuse"},
]


def chosen_layers(geometry: dict, wanted: list[str] | None, layers: list[dict]) -> list[dict]:
    if "type" not in geometry or "coordinates" not in geometry:
        raise ApiError(422, "Invalid GeoJSON. Must have 'type' and 'coordinates'.")
    if not wanted:
        return layers
    wanted = [name.lower() for name in wanted]
    found = [layer for layer in layers if layer["name"].lower() in wanted]
    if not found:
        raise ApiError(400, f"No matching layers. Available: {[layer['name'] for layer in layers]}")
    return found


def intersect_layer(layer: dict, geometry: dict, srid: int | None) -> dict:
    """The layer's rows under the shape. A broken layer (missing table) counts as no match, as before."""
    table, geom = layer["table"], layer["geom_col"]
    # A fixed number, not ST_SRID("{geom}"): that is worked out per row, and PostgreSQL then cannot use the map index
    shape = f'ST_Transform(ST_SetSRID(ST_GeomFromGeoJSON(%(geojson)s), %(srid)s), {layer.get("srid", 4326)})'
    params = {"geojson": json.dumps(geometry), "srid": srid}
    try:
        if layer.get("mode") == "exists":
            found = fetch_all(layer.get("database", "bpmc"), f"""
                SELECT EXISTS (SELECT 1 FROM "public"."{table}" WHERE ST_Intersects("{geom}", {shape})) AS found
            """, params)[0]["found"]
            features, count = [{"intersect": "Yes" if found else "No"}], 1 if found else 0
        else:
            columns = ", ".join(f'"{c}"' for c in layer["attributes"])
            features = fetch_all(layer.get("database", "bpmc"), f"""
                SELECT {columns} FROM "public"."{table}" WHERE ST_Intersects("{geom}", {shape})
            """, params)
            if layer.get("clean"):  # readable values; one line in several segments then gives identical rows, kept once
                unique = {json.dumps(row, sort_keys=True, default=str): row for row in map(layer["clean"], features)}
                features = list(unique.values())
            count = len(features)
    except (OperationalError, InterfaceError):
        raise  # database down or too slow: "no match" would wrongly say that nothing restricts the plot
    except Exception as e:  # each query is its own transaction here, so the other layers still run
        logger.warning("Layer %s failed: %s", layer["name"], e)
        features, count = [], 0
    return {"layer": layer["name"], "table": table, "features": features, "count": count,
            "kind": layer.get("kind", "restriction"), "note": layer.get("note")}


def dp_summary(results: list[dict], layers: list[dict]) -> dict:
    """e.g. {"landuse": {"zone": "Residential, Residential Zone"}, "dproads": {"zone": "Yes"}}; groups without a match left out"""
    by_name = {r["layer"]: r for r in results}
    grouped: dict[str, list[str]] = {}
    for layer in layers:
        result = by_name.get(layer["name"])
        if not result or result["count"] == 0:
            continue
        if layer["mode"] == "exists":
            grouped.setdefault(layer["group"], []).append("Yes")
            continue
        field = layer["value_field"]
        grouped.setdefault(layer["group"], []).extend(sorted({
            str(f.get(field)) for f in result["features"] if f.get(field) is not None and "error" not in f
        }))
    return {group: {"zone": ", ".join(values)} for group, values in grouped.items()}
