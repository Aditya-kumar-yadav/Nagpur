from pydantic import BaseModel, Field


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


class IngestCommitRequest(BaseModel):
    user_id: str
    items: list[IngestCommitItem]


class UserNodeOut(BaseModel):
    id: str
    factory_name: str
    node_type: str
    contact_number: str
    address: str
    lat: float
    lng: float

    model_config = {"from_attributes": True}


class SearchResultItem(BaseModel):
    user_id: str
    factory_name: str
    node_type: str
    contact_number: str
    address: str
    lat: float
    lng: float
    canonical_sku: str
    brand: str
    category: str
    specs: str
    quantity: int
    is_exact_match: bool
    straight_km: float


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
