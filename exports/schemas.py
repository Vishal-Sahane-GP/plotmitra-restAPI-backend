"""Request bodies and queries of the export routes (from FastAPI; the limit on edge_buffer is new)"""
from typing import Annotated

from pydantic import BaseModel, Field

# Metres around the plot; the apps send 10 or 20. A very large one would read and draw whole districts.
EdgeBuffer = Annotated[float, Field(ge=0, le=500)]


class KmlRequest(BaseModel):
    gut_number: str
    village: str
    taluka: str
    district: str


class PdfRequest(KmlRequest):
    edge_buffer: EdgeBuffer = 100.0
    use_basemap: bool = True  # False = boundaries only, no satellite photo


class DpPdfRequest(KmlRequest):
    edge_buffer: EdgeBuffer = 100.0


class GutKmlQuery(BaseModel):
    gut: str
    village: str
    taluka: str
    district: str
