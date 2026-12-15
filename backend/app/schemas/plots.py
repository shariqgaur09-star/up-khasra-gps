import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import DigitizationMethod, PlotValidationStatus

GeoJSONGeometry = dict[str, Any]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class PlotCreate(_Strict):
    khasra_number: str = Field(min_length=1, max_length=64)
    geometry: GeoJSONGeometry = Field(description="GeoJSON Polygon/MultiPolygon in EPSG:4326")
    auto_repair: bool = Field(
        default=False, description="Repair an invalid geometry (recorded in the audit log)"
    )


class PlotUpdate(_Strict):
    khasra_number: str | None = Field(default=None, min_length=1, max_length=64)
    geometry: GeoJSONGeometry | None = None
    auto_repair: bool = False


class PlotSplit(_Strict):
    line: GeoJSONGeometry = Field(
        description="GeoJSON LineString in EPSG:4326 crossing the plot completely"
    )


class PlotMerge(_Strict):
    plot_ids: list[uuid.UUID] = Field(min_length=2, max_length=50)
    khasra_number: str = Field(min_length=1, max_length=64)


class PlotVerify(_Strict):
    plot_ids: list[uuid.UUID] = Field(min_length=1, max_length=5000)


class PlotImport(_Strict):
    khasra_field: str = Field(
        min_length=1, max_length=64, description="Attribute holding the number"
    )
    source_crs: str | None = Field(
        default=None,
        pattern=r"^[Ee][Pp][Ss][Gg]:\d{4,6}$",
        description="Required when the file has no CRS; must equal the embedded CRS otherwise",
    )
    replace_existing: bool = False


class PlotExtract(_Strict):
    ocr: bool = Field(default=True, description="Read Khasra numbers with OCR (suggestions only)")
    line_threshold: int | None = Field(
        default=None,
        ge=20,
        le=240,
        description="Brightness below which grey/black ink is a "
        "boundary line; omit to choose automatically",
    )
    min_area_px: int = Field(default=40, ge=4, le=100_000)
    replace_existing: bool = False


class PlotProperties(BaseModel):
    plot_id: uuid.UUID
    khasra_number: str
    area_sq_m: float | None
    validation_status: PlotValidationStatus
    digitization_method: DigitizationMethod
    verified_at: datetime | None
    updated_at: datetime


class PlotFeature(BaseModel):
    type: Literal["Feature"] = "Feature"
    id: uuid.UUID
    geometry: GeoJSONGeometry
    properties: PlotProperties


class PlotFeatureCollection(BaseModel):
    type: Literal["FeatureCollection"] = "FeatureCollection"
    map_version_id: uuid.UUID
    crs: Literal["EPSG:4326"] = "EPSG:4326"
    features: list[PlotFeature]


class PlotChangeResult(BaseModel):
    created: list[PlotFeature] = []
    deleted: list[uuid.UUID] = []
    warnings: list[str] = []


class NumberingTask(BaseModel):
    """One interior point per plot, in ``crs``, for an external authority to number."""

    map_version_id: uuid.UUID
    crs: str
    points: list[tuple[uuid.UUID, float, float]]


class NumberingResult(_Strict):
    source: str = Field(min_length=1, max_length=128, examples=["bhunaksha:13200704110216"])
    # (plot_id, number) — number is null/empty where the authority returned no plot.
    results: list[tuple[uuid.UUID, str | None]] = Field(max_length=50_000)


class NumberingSummary(BaseModel):
    numbered: int
    not_found: int
    unknown_plots: int
    merged_pieces: int = 0
    duplicate_numbers: int
    distinct_numbers: int = 0


class VerifyResult(BaseModel):
    verified: int


class PublishRequest(_Strict):
    acknowledge_warnings: bool = Field(
        default=False, description="Required when the validation report has warnings"
    )


class RollbackRequest(_Strict):
    map_version_id: uuid.UUID
