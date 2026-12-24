"""Requests and replies (unchanged from FastAPI's schemas/schemas.py and the routes' query parameters)"""
from datetime import datetime
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


class VisitCreate(BaseModel):
    user_agent: Optional[str] = None
    referrer: Optional[str] = None
    entry_url: str
    screen_width: Optional[int] = None
    screen_height: Optional[int] = None
    language: Optional[str] = None
    timezone: Optional[str] = None
    user_id: Optional[int] = None  # ignored: the user comes from the token


class EventCreate(BaseModel):
    session_id: str
    event_type: str
    event_category: str
    event_name: str
    event_data: Optional[Dict[str, Any]] = None
    latitude: Optional[float] = Field(None, ge=-90, le=90)
    longitude: Optional[float] = Field(None, ge=-180, le=180)
    zoom_level: Optional[float] = None


class SessionHeartbeat(BaseModel):
    session_id: str
    duration: int = Field(..., ge=0)


class VisitResponse(BaseModel):
    session_id: str
    ip_address: str
    country: Optional[str] = None
    city: Optional[str] = None
    created_at: datetime
    user_id: Optional[int] = None


class EventResponse(BaseModel):
    id: int
    event_type: str
    event_name: str
    created_at: datetime


class AnalyticsStats(BaseModel):
    total_visits: int
    unique_visitors: int
    total_events: int
    avg_session_duration: float
    top_countries: List[Dict[str, Any]]
    top_cities: List[Dict[str, Any]]
    popular_layers: List[Dict[str, Any]]
    popular_searches: List[Dict[str, Any]]
    visits_by_hour: List[Dict[str, int]]
    visits_trend: List[Dict[str, Any]]


class LiveStats(BaseModel):
    active_sessions: int
    visits_today: int
    events_today: int
    top_active_regions: List[Dict[str, Any]]
    active_users: list = []


# ── query parameters ──────────────────────────────────────────────────────────

class OverviewQuery(BaseModel):
    days: int = Field(default=30, ge=0, le=3650)


class DailyUsersQuery(BaseModel):
    date: Optional[str] = None
    limit: int = 100


class DailyUsersRangeQuery(BaseModel):
    from_date: str
    to_date: str
    limit: int = 100


class PeriodQuery(BaseModel):
    from_date: Optional[str] = None
    to_date: Optional[str] = None


class DaysQuery(BaseModel):
    """registrations, sessions: 1–90 days, 14 by default"""
    days: int = Field(default=14, ge=1, le=90)


class EventDaysQuery(BaseModel):
    days: int = Field(default=7, ge=1, le=90)


class RetentionQuery(BaseModel):
    days: int = Field(default=14, ge=1, le=30)


class LocationsQuery(PeriodQuery):
    from_time: Optional[str] = None
    to_time: Optional[str] = None


class PointsQuery(PeriodQuery):
    mobile: Optional[str] = None
    limit: int = Field(default=50000, ge=1, le=200000)


class UserLocationsQuery(LocationsQuery):
    limit: int = Field(default=500, ge=1, le=5000)


class UserIdPath(BaseModel):
    user_id: int
