"""Query parameters and the land rate reply (reply unchanged from FastAPI's models/asr_models.py)"""
from pydantic import BaseModel, ConfigDict, Field


class VillageSearchQuery(BaseModel):
    q: str = Field(min_length=3)
    district: str | None = None
    taluka: str | None = None


class GutSearchQuery(BaseModel):
    """A village from the village search (villagesmh names) and the start of a gut number"""
    model_config = ConfigDict(str_strip_whitespace=True)

    village: str = Field(min_length=1, max_length=100)
    taluka: str = Field(min_length=1, max_length=100)
    district: str = Field(min_length=1, max_length=100)
    q: str = Field(default="", max_length=10, pattern=r"^[0-9/]*$")


class LookupQuery(BaseModel):
    district: str | None = None
    taluka: str | None = None
    village: str | None = None
    gut: str | None = None


class OwnersQuery(BaseModel):
    district_name: str
    taluka_name: str
    village_name: str
    gut_number: str


class DistrictsQuery(BaseModel):
    year: str | None = None


class TalukasQuery(BaseModel):
    district: str
    year: str


class VillagesQuery(BaseModel):
    taluka: str
    district: str
    year: str | None = None


class VillageYearQuery(BaseModel):
    village: str
    taluka: str
    district: str
    year: str


class RatesQuery(BaseModel):
    survey_no: str | None = None
    village: str
    taluka: str
    district: str
    year: str | None = None


class UrbanRate(BaseModel):
    subdivision: str | None
    survey_key: str | None
    open_land: float | None
    residential: float | None
    office: float | None
    shop: float | None
    industrial: float | None
    unit: str | None


class RuralRate(BaseModel):
    assessment_type: str | None
    assessment_range: str | None
    rate: float | None
    unit: str | None


class InfRate(BaseModel):
    location: str | None
    division_no: str | None
    subdivision: str | None
    rate: float | None
    unit: str | None


class RateLookupResponse(BaseModel):
    year: str
    district: str
    taluka: str
    taluka_matched: str
    taluka_match_type: str
    village: str
    village_matched: str
    village_match_type: str
    survey_no: str | None = None
    match_type: str
    urban_rates: list[UrbanRate]
    rural_rates: list[RuralRate]
    inf_rates: list[InfRate]
