"""Requests and replies (unchanged from FastAPI's models/spatial_models.py and slopeanalysis.py)"""
from typing import Any, Optional

from pydantic import BaseModel, Field


class IntersectRequest(BaseModel):
    geometry: dict
    layers: Optional[list[str]] = None
    srid: Optional[int] = 4326


class LayerResult(BaseModel):
    layer: str
    table: str
    features: list[dict[str, Any]]
    count: int
    # How the app shows it: "restriction", "advantage" or "both" (geo/services/spatial.py); note: optional advantage line
    kind: str = "restriction"
    note: str | None = None


class IntersectResponse(BaseModel):
    geometry_type: str
    layers_checked: int
    layers_matched: int
    results: list[LayerResult]


class ProfileQuery(BaseModel):
    lat1: float = Field(ge=-90, le=90)
    lng1: float = Field(ge=-180, le=180)
    lat2: float = Field(ge=-90, le=90)
    lng2: float = Field(ge=-180, le=180)
    points: int = Field(default=20, ge=2, le=100)  # opentopodata.org answers at most 100
