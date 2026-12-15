"""Public lookup API contract (GPS village/Khasra detection, plots, search)."""

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.schemas.villages import VillageSummary

DISCLAIMER = (
    "Informational only. A GPS match does not establish legal ownership or certified "
    "land boundaries. Verify with official revenue records."
)


class AccuracyClass(StrEnum):
    HIGH = "high"  # 0-5 m
    NORMAL = "normal"  # 5-10 m
    CAUTION = "caution"  # 10-20 m
    IMPROVE = "improve"  # 20-50 m: ask the user to improve the fix
    UNRELIABLE = "unreliable"  # > 50 m: no automatic match is claimed


class LookupStatus(StrEnum):
    MATCH = "match"
    MULTIPLE_CANDIDATES = "multiple_candidates"
    NO_PLOT = "no_plot"
    IMPROVE_ACCURACY = "improve_accuracy"
    ACCURACY_TOO_LOW = "accuracy_too_low"
    AMBIGUOUS_VILLAGE = "ambiguous_village"
    OUTSIDE_COVERAGE = "outside_coverage"


class GpsFix(BaseModel):
    lat: float
    lng: float
    accuracy_m: float
    accuracy_class: AccuracyClass


class PublishedVersionRef(BaseModel):
    map_version_id: uuid.UUID
    version_number: int
    published_at: datetime | None


class MapAccuracy(BaseModel):
    """Kept separate from GPS accuracy on purpose (see docs/ARCHITECTURE.md)."""

    georeference_rmse_m: float | None = Field(description="Control-point fit RMSE")
    checkpoint_rmse_m: float | None = Field(description="Independent check-point RMSE")
    plots_human_verified: bool
    official_record_verified: Literal[False] = Field(
        default=False, description="This system never certifies official land records"
    )


class PlotCandidate(BaseModel):
    plot_id: uuid.UUID
    khasra_number: str
    village_id: str
    contains_point: bool
    distance_m: float


class PlotSummary(BaseModel):
    plot_id: uuid.UUID
    khasra_number: str
    village_id: str
    area_sq_m: float | None


class LookupResponse(BaseModel):
    status: LookupStatus
    message: str
    gps: GpsFix
    village: VillageSummary | None
    village_candidates: list[VillageSummary]
    plot: PlotSummary | None = Field(description="Set only when status is 'match'")
    candidates: list[PlotCandidate]
    map_version: PublishedVersionRef | None
    map_accuracy: MapAccuracy | None
    disclaimer: str = DISCLAIMER


class VillageDetectResponse(BaseModel):
    status: Literal["found", "ambiguous", "not_found", "accuracy_too_low"]
    gps: GpsFix
    village: VillageSummary | None
    village_candidates: list[VillageSummary]


class NeighbourPlot(BaseModel):
    plot_id: uuid.UUID
    khasra_number: str


class PlotDetail(BaseModel):
    plot_id: uuid.UUID
    khasra_number: str
    village: VillageSummary
    area_sq_m: float | None
    geometry: dict[str, Any]
    label_point: list[float] = Field(description="[lng, lat] inside the plot, for labels")
    neighbours: list[NeighbourPlot]
    map_version: PublishedVersionRef
    map_accuracy: MapAccuracy
    disclaimer: str = DISCLAIMER


class SearchMatch(BaseModel):
    plot_id: uuid.UUID
    khasra_number: str
    match: Literal["exact", "prefix"]


class SearchResponse(BaseModel):
    village_id: str
    query: str
    items: list[SearchMatch]


class MapImage(BaseModel):
    url: str
    # MapLibre image source order: top-left, top-right, bottom-right, bottom-left ([lng, lat]).
    coordinates: list[list[float]]


class VillageMapResponse(BaseModel):
    village_id: str
    map_version: PublishedVersionRef
    bbox: list[float] = Field(description="[west, south, east, north] of the published plots")
    plots_url: str
    image: MapImage | None = Field(description="Georeferenced cadastral raster, if any")
    source_crs: str | None
    map_accuracy: MapAccuracy
    attribution: str
