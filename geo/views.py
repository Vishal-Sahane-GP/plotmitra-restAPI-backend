"""
Map layers from GeoServer (WMS), height profile between two points, and which layers a shape touches
(FastAPI's wms.py, slopeanalysis.py, spatial_intersect.py, getdpinfo.py)
"""
import logging
from math import atan2, cos, radians, sin, sqrt

import requests
from django.conf import settings
from django.db import transaction
from django.http import HttpResponse
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.services.tokens import get_current_user, get_current_user_for_image
from accounts.services.users import get_user
from common.exceptions import ApiError
from common.validation import parse_body, parse_query
from geo.schemas import IntersectRequest, IntersectResponse, ProfileQuery
from geo.services import spatial
from payments.services.limits import use_feature

logger = logging.getLogger(__name__)


class Wms(APIView):
    """
    Passes map image requests on to the GeoServer on the same machine, for logged-in users only.
    The token may also come as ?token=..., because map tiles are loaded like images, without headers.
    """

    def get(self, request):
        get_current_user_for_image(request)
        params = request.query_params.dict()
        params.pop("token", None)
        try:
            answer = requests.get(settings.GEOSERVER_WMS_URL, params=params, timeout=30)
        except requests.RequestException as e:
            logger.warning("GeoServer unreachable: %s", e)
            raise ApiError(502, "The map is not available right now. Please try again in a few minutes.")
        return HttpResponse(answer.content, status=answer.status_code,
                            content_type=answer.headers.get("content-type", "image/png"))


def distance_m(lat1, lng1, lat2, lng2) -> float:
    lat1, lng1, lat2, lng2 = map(radians, [lat1, lng1, lat2, lng2])
    a = sin((lat2 - lat1) / 2) ** 2 + cos(lat1) * cos(lat2) * sin((lng2 - lng1) / 2) ** 2
    return 6371000 * 2 * atan2(sqrt(a), sqrt(1 - a))


def evenly_spaced(start: float, stop: float, count: int) -> list[float]:
    """The same numbers numpy.linspace gave"""
    if count == 1:
        return [start]
    step = (stop - start) / (count - 1)
    values = [i * step + start for i in range(count)]
    if values:
        values[-1] = stop
    return values


def ground_heights(locations: str) -> list[dict]:
    """opentopodata.org's answer for "lat,lng|lat,lng|..."; a readable error when it cannot give one"""
    try:
        answer = requests.get(f"{settings.ELEVATION_API_URL}?locations={locations}", timeout=5)
        answer.raise_for_status()
        results = answer.json()["results"]
    except (requests.RequestException, ValueError, KeyError) as e:
        logger.warning("Elevation service failed: %s", type(e).__name__)
        raise ApiError(503, "Elevation service is not available right now. Please try again in a few minutes.")
    if not results or any(r["elevation"] is None for r in results):
        raise ApiError(404, "No elevation data for this area.")
    return results


class SlopeProfile(APIView):
    """Ground height at evenly spaced points from A to B (from opentopodata.org)"""

    def get(self, request):
        current_user = get_current_user(request)
        query = parse_query(request, ProfileQuery)
        user = get_user(current_user)

        lats = evenly_spaced(query.lat1, query.lat2, query.points)
        lngs = evenly_spaced(query.lng1, query.lng2, query.points)
        locations = "|".join(f"{lat},{lng}" for lat, lng in zip(lats, lngs))
        with transaction.atomic():  # a failed lookup is undone, so it does not use up a free try
            use_feature(user.id, "elevation")
            results = ground_heights(locations)

        total = distance_m(query.lat1, query.lng1, query.lat2, query.lng2)
        points = [{
            "lat": r["location"]["lat"],
            "lng": r["location"]["lng"],
            "elevation": r["elevation"],
            "distance": i * (total / (query.points - 1)),
        } for i, r in enumerate(results)]
        return Response({
            "points": points,
            "total_distance": total,
            "min_elevation": min(p["elevation"] for p in points),
            "max_elevation": max(p["elevation"] for p in points),
        })


class SpatialIntersect(APIView):
    def post(self, request):
        current_user = get_current_user(request)
        body = parse_body(request, IntersectRequest)
        use_feature(get_user(current_user).id, "spatial")
        layers = spatial.chosen_layers(body.geometry, body.layers, spatial.SPATIAL_LAYERS)
        results, hits = [], 0
        for layer in layers:
            r = spatial.intersect_layer(layer, body.geometry, body.srid)
            if r["count"]:
                results.append(r)  # as today: kind "restriction"
                hits += 1
            elif layer.get("clear_note"):  # nothing found: the layer's reassurance, shown as an advantage
                results.append({"layer": layer["name"], "table": layer["table"], "features": [], "count": 0,
                                "kind": "advantage", "note": layer["clear_note"]})
        # Through the reply model as FastAPI did (numeric columns in features become text there)
        return Response(IntersectResponse(
            geometry_type=body.geometry["type"],
            layers_checked=len(layers),
            layers_matched=hits,
            results=results,
        ).model_dump(mode="json"))


class SpatialLayers(APIView):
    def get(self, request):
        get_current_user(request)
        return Response({"total": len(spatial.SPATIAL_LAYERS), "layers": [
            {"name": l["name"], "table": l["table"], "attributes": l["attributes"]} for l in spatial.SPATIAL_LAYERS
        ]})


class DpIntersect(APIView):
    """Development plan / regional plan zone, DP road yes/no"""

    def post(self, request):
        current_user = get_current_user(request)
        body = parse_body(request, IntersectRequest)
        use_feature(get_user(current_user).id, "spatial")
        layers = spatial.chosen_layers(body.geometry, body.layers, spatial.DP_LAYERS)
        results = [spatial.intersect_layer(layer, body.geometry, body.srid) for layer in layers]
        return Response({"geometry_type": body.geometry["type"], **spatial.dp_summary(results, layers)})


class DpLayers(APIView):
    def get(self, request):
        get_current_user(request)
        return Response({"total": len(spatial.DP_LAYERS), "layers": [{
            "name": l["name"], "table": l["table"], "mode": l["mode"], "attributes": l["attributes"],
            "short_key": l["short_key"],
        } for l in spatial.DP_LAYERS]})
