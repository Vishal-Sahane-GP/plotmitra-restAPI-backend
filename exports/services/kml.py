"""The gut KML download (/api/kml/generate); built as in FastAPI's routes/exportkml.py"""
import json

import simplekml


def _style_polygon(pol):
    pol.style.polystyle.color = "990000ff"   # blue fill (AABBGGRR)
    pol.style.polystyle.fill = 1
    pol.style.linestyle.color = "ff00ffff"   # yellow outline
    pol.style.linestyle.width = 3


def build_kml(rows) -> bytes:
    kml = simplekml.Kml()
    folder = kml.newfolder(name="Target Gut")

    for row in rows:
        if not row.geojson:
            continue
        geojson = json.loads(row.geojson)
        coords = geojson["coordinates"]
        name = f"Gut {row.guts} | {row.villages} | {row.talukas} | {row.districts}"
        desc = (f"FID: {row.fid}\nGut No: {row.guts}\nVillage: {row.villages}\n"
                f"Taluka: {row.talukas}\nDistrict: {row.districts}")

        if geojson["type"] == "MultiPolygon":
            mg = folder.newmultigeometry(name=name, description=desc)
            for pc in coords:
                pol = mg.newpolygon()
                pol.outerboundaryis = [(c[0], c[1]) for c in pc[0]]
                if len(pc) > 1:
                    pol.innerboundaryis = [[(c[0], c[1]) for c in r] for r in pc[1:]]
                _style_polygon(pol)
        elif geojson["type"] == "Polygon":
            pol = folder.newpolygon(name=name, description=desc)
            pol.outerboundaryis = [(c[0], c[1]) for c in coords[0]]
            if len(coords) > 1:
                pol.innerboundaryis = [[(c[0], c[1]) for c in r] for r in coords[1:]]
            _style_polygon(pol)

    # FastAPI saved this to a temporary file (kml.save) and never deleted it; same text, kept in memory
    return kml.kml().encode("utf-8")
