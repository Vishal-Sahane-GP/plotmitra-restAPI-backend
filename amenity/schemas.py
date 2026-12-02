"""Requests, unchanged from FastAPI's routes/amenity_space.py"""
from pydantic import BaseModel, Field


class SurveySubmission(BaseModel):
    feature_id: str
    village_name: str
    survey_no: str | None = None
    cts_no: str | None = None
    is_area_correct: bool
    is_developed: bool
    actual_use: str
    is_on_reservation: bool | None = None
    latitude: float | None = None
    longitude: float | None = None
    remarks: str | None = None


class FeatureForm(BaseModel):
    """Form fields for adding and changing an amenity space; photos come beside them"""
    village_name: str
    address: str
    area_sqm: float
    developed: str  # "yes" / "no"
    actual_use: str
    category: str | None = None
    use_remark: str | None = None
    handover_date: str | None = None  # YYYY-MM-DD
    reservation: str  # "yes" / "no"
    reservation_type: str | None = None  # both required when reservation is "yes"
    reservation_area: str | None = None
    polygon: str  # GeoJSON Polygon (longitude, latitude) as text


class SampleQuery(BaseModel):
    limit: int = Field(default=5, ge=1, le=50)
