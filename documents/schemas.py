"""Queries and replies, unchanged from FastAPI's schemas/schemas.py"""
from datetime import datetime

from pydantic import BaseModel, ConfigDict


class PageQuery(BaseModel):
    page: int = 1
    limit: int = 10


class DashboardQuery(BaseModel):
    page: int = 1
    limit: int = 20
    from_date: str | None = None
    to_date: str | None = None
    mobile: str | None = None


class FileInfo(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    filename: str
    original_filename: str
    file_type: str
    created_at: datetime
    uploaded_by: str | None = None


class PropertyDocumentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    gid: str
    district: str
    taluka: str
    village: str
    email: str
    file_7_12: str | None = None
    file_mojni: str | None = None
    file_architecture: str | None = None
    remark: str | None = None
    uploaded_by: str
    created_at: datetime
