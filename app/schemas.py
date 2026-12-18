import math
from datetime import datetime
from pydantic import BaseModel, Field, model_validator


class MatchCandidate(BaseModel):
    canonical_sku: str
    brand: str
    specs: str = ""
    score: float


class ExtractedPartItem(BaseModel):
    raw_text: str
    part_name: str
    brand: str = "Generic"
    model_code: str = ""
    canonical_sku: str
    part_code_normalized: str = ""
    category: str = "Industrial Spare"
    specs: str = ""
    quantity: int = Field(default=1, ge=1)
    confidence: float = Field(default=0.9, ge=0.0, le=1.0)
    needs_review: bool = False
    source_type: str = "whatsapp_text"
    extraction_model: str = "rapidfuzz-hybrid"
    raw_json_payload: str = "{}"
    equivalents: list[str] = Field(default_factory=list)
    candidates: list[MatchCandidate] = Field(default_factory=list)


class IngestCommitItem(BaseModel):
    raw_text: str
    canonical_sku: str
    part_code_normalized: str = ""
    brand: str = "Generic"
    category: str = "Industrial Spare"
    specs: str = ""
    quantity: int = Field(default=1, ge=1)
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    source_type: str = "whatsapp_text"
    extraction_model: str = "rapidfuzz-hybrid"
    raw_json_payload: str = "{}"


class NewOwnerIn(BaseModel):
    clerk_user_id: str | None = None
    factory_name: str = Field(..., min_length=2, max_length=200)
    node_type: str = Field(default="factory", pattern="^(factory|dealer|repair_shop)$")
    contact_number: str = Field(..., min_length=5, max_length=40)
    gst_number: str = Field(default="", max_length=40)
    address: str = Field(default="", max_length=300)
    lat: float
    lng: float
    location_source: str = Field(default="gps_pin", pattern="^(gps_pin|geocoded|manual_cluster|seeded)$")

    @model_validator(mode="after")
    def validate_coords_and_phone(self) -> "NewOwnerIn":
        if math.isnan(self.lat) or math.isnan(self.lng):
            raise ValueError("Coordinates cannot be NaN")
        if self.lat == 0.0 and self.lng == 0.0:
            raise ValueError("Coordinates cannot be (0, 0)")
        if not (-90.0 <= self.lat <= 90.0 and -180.0 <= self.lng <= 180.0):
            raise ValueError("Coordinates out of valid lat/lng bounds")

        digits = "".join(ch for ch in self.contact_number if ch.isdigit())
        if len(digits) == 12 and digits.startswith("91"):
            digits = digits[2:]
        if len(digits) != 10:
            raise ValueError("Indian phone number must be exactly 10 digits")
        self.contact_number = f"+91-{digits}"
        return self


class UserLocationUpdateIn(BaseModel):
    lat: float
    lng: float
    address: str | None = None
    location_source: str = Field(default="gps_pin", pattern="^(gps_pin|geocoded|manual_cluster|seeded)$")

    @model_validator(mode="after")
    def validate_coords(self) -> "UserLocationUpdateIn":
        if math.isnan(self.lat) or math.isnan(self.lng) or (self.lat == 0.0 and self.lng == 0.0):
            raise ValueError("Invalid coordinates")
        if not (-90.0 <= self.lat <= 90.0 and -180.0 <= self.lng <= 180.0):
            raise ValueError("Coordinates out of bounds")
        return self


class IngestCommitRequest(BaseModel):
    user_id: str | None = None
    new_owner: NewOwnerIn | None = None
    items: list[IngestCommitItem]

    @model_validator(mode="after")
    def check_owner(self) -> "IngestCommitRequest":
        if not self.user_id and not self.new_owner:
            raise ValueError("Either user_id or new_owner must be provided")
        return self


class AuthLoginIn(BaseModel):
    email: str = Field(..., min_length=3, max_length=200)
    password: str = Field(..., min_length=4, max_length=200)


class AuthSignupIn(NewOwnerIn):
    email: str = Field(..., min_length=3, max_length=200)
    password: str = Field(..., min_length=4, max_length=200)


class UserNodeOut(BaseModel):
    id: str
    clerk_user_id: str | None = None
    email: str | None = None
    factory_name: str
    node_type: str
    contact_number: str
    gst_number: str = ""
    address: str
    lat: float
    lng: float
    location_source: str = "seeded"
    location_verified: bool = False
    outside_cluster_warning: bool = False

    model_config = {"from_attributes": True}


class GeocodeResultOut(BaseModel):
    lat: float
    lng: float
    display_name: str
    provider: str


class SearchResultItem(BaseModel):
    user_id: str
    factory_name: str
    node_type: str
    contact_number: str
    address: str
    lat: float
    lng: float
    location_source: str = "seeded"
    location_verified: bool = False
    canonical_sku: str
    brand: str
    category: str
    specs: str
    quantity: int
    is_exact_match: bool
    straight_km: float
    created_at: datetime | None = None


class SearchResponse(BaseModel):
    query: str
    resolved_sku: str
    group_id: str | None
    equivalents: list[str]
    results: list[SearchResultItem]


class TrafficSegment(BaseModel):
    congestion: str  # clear | moderate | heavy
    color: str       # #10B981 | #F59E0B | #EF4444
    coordinates: list[list[float]]  # [[lng, lat], ...]


class RouteResponse(BaseModel):
    provider: str  # mapbox | google | osrm | haversine
    distance_km: float
    duration_minutes: float
    traffic_summary: str
    geometry: dict  # GeoJSON LineString
    segments: list[TrafficSegment]
