"""Bodies and replies, unchanged from FastAPI's schemas (schemas.py, user.py, feedback.py)"""
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class BookmarkCreate(BaseModel):
    label: str
    gut: str | None = None
    village: str | None = None
    taluka: str | None = None
    district: str | None = None
    village_en: str | None = None
    taluka_en: str | None = None
    district_en: str | None = None
    lng: float | None = None
    lat: float | None = None
    zoom: float | None = None


class BookmarkRename(BaseModel):
    label: str


class BookmarkPath(BaseModel):
    bookmark_id: int


class BookmarkResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    label: str
    gut: str | None = None
    village: str | None = None
    taluka: str | None = None
    district: str | None = None
    village_en: str | None = None
    taluka_en: str | None = None
    district_en: str | None = None
    lng: float | None = None
    lat: float | None = None
    zoom: float | None = None
    created_at: datetime


class LocationUpdate(BaseModel):
    latitude: float = Field(..., ge=-90, le=90, allow_inf_nan=False)
    longitude: float = Field(..., ge=-180, le=180, allow_inf_nan=False)
    accuracy: float = Field(..., ge=0, allow_inf_nan=False)  # metres


class FeedbackMeta(BaseModel):
    source: Literal["profile", "prompt"] | None = None
    platform: str | None = Field(None, max_length=20)
    app_version: str | None = Field(None, max_length=20)
    user_agent: str | None = Field(None, max_length=500)
    screen: str | None = Field(None, max_length=20)
    language: str | None = Field(None, max_length=20)
    submitted_at: datetime | None = None


class FeedbackIn(BaseModel):
    rating: Literal["excellent", "good", "average", "poor"]
    feature: Literal[
        "Maps & layers",
        "Land Insights & reports",
        "Search & saved plots",
        "App speed",
        "Other",
    ] | None = None
    details: str | None = Field(None, max_length=500)
    mobile: str | None = None  # accepted but ignored: the mobile comes from the token
    meta: FeedbackMeta = FeedbackMeta()


class FeedbackReportIn(BaseModel):
    """Help & feedback (app): "Report a problem", "Land details are wrong", "Suggest an idea".
    "Rate PlotMitra" keeps using FeedbackIn / POST v1/feedback."""
    type: Literal["problem", "data", "idea"]
    topic: str | None = Field(None, max_length=50)
    details: str = Field(..., min_length=1, max_length=500)
    meta: FeedbackMeta = FeedbackMeta()
