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


class IntersectResponse(BaseModel):
    geometry_type: str
    layers_checked: int
    layers_matched: int
    results: list[LayerResult]


class ProfileQuery(BaseModel):
    lat1: float
    lng1: float
    lat2: float
    lng2: float
    points: int = Field(default=20, ge=2, le=100)  # opentopodata.org answers at most 100
