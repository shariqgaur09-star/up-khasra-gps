import uuid
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import TransformationMethod
from app.schemas.common import ORMModel
from app.schemas.maps import JobOut

EpsgCode = Annotated[str, Field(pattern=r"^[Ee][Pp][Ss][Gg]:\d{4,6}$", examples=["EPSG:32644"])]


class ControlPointIn(BaseModel):
    """A ground control point (or an independent check point).

    ``pixel_x``/``pixel_y`` use the GDAL convention: origin at the top-left corner of the
    image, x = column, y = row (downwards). ``ground_x``/``ground_y`` are in
    ``ground_crs``: x is longitude/easting, y is latitude/northing — never lat-first.
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    label: str | None = Field(default=None, max_length=64)
    pixel_x: float = Field(ge=0)
    pixel_y: float = Field(ge=0)
    ground_x: float
    ground_y: float
    ground_crs: EpsgCode
    is_check_point: bool = False


class ControlPointsReplace(BaseModel):
    model_config = ConfigDict(extra="forbid")

    points: list[ControlPointIn] = Field(max_length=500)


class ControlPointOut(ORMModel):
    id: uuid.UUID
    label: str | None
    pixel_x: float
    pixel_y: float
    ground_x: float
    ground_y: float
    ground_crs: str
    is_check_point: bool
    residual_x: float | None
    residual_y: float | None
    residual_m: float | None


class GeoreferenceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target_crs: EpsgCode = Field(
        description="CRS the map is georeferenced into. Must be given explicitly; for "
        "'affine' it must be a metric projected CRS (e.g. a UTM zone)."
    )
    method: TransformationMethod = TransformationMethod.AFFINE
    dry_run: bool = Field(
        default=False, description="Only compute residuals; save nothing and start no job"
    )


class ExtentGeoreferenceRequest(BaseModel):
    """The image is an exact map export covering ``bbox`` (e.g. a Bhu-Naksha WMS
    export): its corners are the extent corners, north up."""

    model_config = ConfigDict(extra="forbid")

    bbox: tuple[float, float, float, float] = Field(
        description="min_x, min_y, max_x, max_y of the image edges in `crs`"
    )
    crs: EpsgCode = Field(description="Metric projected CRS of the extent, e.g. EPSG:32644")


class PointResidual(BaseModel):
    id: uuid.UUID
    label: str | None
    is_check_point: bool
    residual_x_m: float
    residual_y_m: float
    residual_m: float


class Thresholds(BaseModel):
    max_rmse_m: float
    max_checkpoint_rmse_m: float
    min_check_points: int


class GeoreferenceResult(BaseModel):
    method: TransformationMethod
    target_crs: str
    metric_crs: str = Field(description="CRS in which residuals (metres) were computed")
    control_point_count: int
    check_point_count: int
    rmse_m: float | None = Field(description="Fit RMSE over control points (None for embedded)")
    checkpoint_rmse_m: float | None = Field(description="RMSE over independent check points")
    max_residual_m: float | None
    points: list[PointResidual]
    transformation_params: dict[str, Any]
    thresholds: Thresholds
    acceptable: bool
    problems: list[str] = Field(description="Reasons the georeferencing cannot be saved")
    warnings: list[str]
    saved: bool
    job: JobOut | None = None
    note: Literal[
        "Residuals measure agreement with the control/check points only. They do not "
        "certify the accuracy of the cadastral map or of any boundary."
    ] = (
        "Residuals measure agreement with the control/check points only. They do not "
        "certify the accuracy of the cadastral map or of any boundary."
    )
