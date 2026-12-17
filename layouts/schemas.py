"""Request of POST /api/layouts/nearby"""
from typing import Annotated, Literal

from pydantic import BaseModel, Field

Longitude = Annotated[float, Field(ge=-180, le=180)]
Latitude = Annotated[float, Field(ge=-90, le=90)]


class Point(BaseModel):
    """GeoJSON point: [longitude, latitude], in that order"""

    type: Literal["Point"]
    coordinates: tuple[Longitude, Latitude]


class NearbyRequest(BaseModel):
    geometry: Point
    radius_m: int = Field(default=1000, ge=1, le=10_000)
