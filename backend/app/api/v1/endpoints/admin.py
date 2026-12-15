"""Administrative APIs. Every route requires an authenticated staff user;
individual routes narrow the allowed roles further."""

import shutil
import tempfile
import uuid
from pathlib import Path as FsPath
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session
from starlette.background import BackgroundTask

from app.api.deps import (
    get_actor_context,
    get_db,
    get_dispatcher,
    get_rate_limiter,
    get_settings_dep,
    get_storage,
    require_admin,
    require_map_editor,
    require_staff,
)
from app.api.v1.endpoints.villages import VILLAGE_ID_PATTERN, AdminCode, VillageIdPath
from app.core.config import Settings
from app.core.errors import NotFoundError
from app.core.rate_limit import RateLimiter
from app.models.enums import OnboardingStatus
from app.repositories.geography_repository import VillageFilters
from app.schemas.common import Page, Pagination, pagination_params
from app.schemas.georeferencing import (
    ControlPointOut,
    ControlPointsReplace,
    ExtentGeoreferenceRequest,
    GeoreferenceRequest,
    GeoreferenceResult,
)
from app.schemas.maps import JobOut, MapUploadResponse, MapVersionOut, VillageMapOut
from app.schemas.villages import VillageCreate, VillageDetail, VillageSummary, VillageUpdate
from app.services.audit_service import RequestContext
from app.services.georeferencing_service import GeoreferencingService
from app.services.job_service import JobDispatcher, JobService
from app.services.map_service import MapService, MapSheetInfo
from app.services.storage import ObjectStorage
from app.services.village_service import VillageService

router = APIRouter(prefix="/admin", tags=["admin"], dependencies=[Depends(require_staff)])


# ---------------------------------------------------------------- villages
@router.get(
    "/villages", response_model=Page[VillageSummary], summary="List villages incl. inactive"
)
def admin_list_villages(
    page: Pagination = Depends(pagination_params),
    state: AdminCode = None,
    district: AdminCode = None,
    tehsil: AdminCode = None,
    status_: Annotated[OnboardingStatus | None, Query(alias="status")] = None,
    q: Annotated[str | None, Query(min_length=1, max_length=64)] = None,
    db: Session = Depends(get_db),
) -> Page[VillageSummary]:
    filters = VillageFilters(
        state_code=state,
        district_code=district,
        tehsil_code=tehsil,
        onboarding_status=status_,
        include_inactive=True,
        search=q,
    )
    items, total = VillageService(db).list(filters, page.limit, page.offset)
    return Page(items=items, total=total, limit=page.limit, offset=page.offset)


@router.post(
    "/villages",
    response_model=VillageDetail,
    status_code=status.HTTP_201_CREATED,
    summary="Create village metadata (starts in pending_map, without geometry)",
    dependencies=[Depends(require_admin)],
)
def create_village(
    body: VillageCreate,
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_actor_context),
) -> VillageDetail:
    return VillageService(db).create(body, ctx)


@router.put(
    "/villages/{village_id}",
    response_model=VillageDetail,
    summary="Update village metadata (partial; aliases replace the full list)",
    dependencies=[Depends(require_admin)],
)
def update_village(
    village_id: VillageIdPath,
    body: VillageUpdate,
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_actor_context),
) -> VillageDetail:
    return VillageService(db).update(village_id, body, ctx)


@router.get(
    "/villages/{village_id}/maps",
    response_model=list[VillageMapOut],
    summary="Map sheets and their versions for a village",
)
def list_village_maps(
    village_id: VillageIdPath,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
    storage: ObjectStorage = Depends(get_storage),
) -> list[VillageMapOut]:
    maps = MapService(db, settings, storage).list_for_village(village_id)
    return [VillageMapOut.model_validate(m) for m in maps]


# ---------------------------------------------------------------- maps
@router.post(
    "/maps/upload",
    response_model=MapUploadResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Upload an original cadastral map (PDF/JPEG/PNG/TIFF/GeoJSON/Shapefile ZIP)",
    description=(
        "Stores the original permanently, creates a new map version and queues background "
        "processing. Pass `village_map_id` to add a new version of an existing sheet; "
        "otherwise a new sheet is created and `title` is required."
    ),
    dependencies=[Depends(require_map_editor)],
)
def upload_map(
    file: Annotated[UploadFile, File(description="Original map file")],
    village_id: Annotated[str, Form(min_length=3, max_length=64, pattern=VILLAGE_ID_PATTERN)],
    village_map_id: Annotated[uuid.UUID | None, Form()] = None,
    title: Annotated[str | None, Form(min_length=1, max_length=255)] = None,
    sheet_reference: Annotated[str | None, Form(max_length=128)] = None,
    source_authority: Annotated[str | None, Form(max_length=255)] = None,
    source_description: Annotated[str | None, Form(max_length=4000)] = None,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
    storage: ObjectStorage = Depends(get_storage),
    dispatcher: JobDispatcher = Depends(get_dispatcher),
    limiter: RateLimiter = Depends(get_rate_limiter),
    ctx: RequestContext = Depends(get_actor_context),
) -> MapUploadResponse:
    limit, window = settings.rate_limit_upload
    limiter.hit("upload-user", str(ctx.actor_id), limit, window)
    sheet = MapSheetInfo(
        village_map_id=village_map_id,
        title=title,
        sheet_reference=sheet_reference,
        source_authority=source_authority,
        source_description=source_description,
    )
    version, job = MapService(db, settings, storage, dispatcher).upload(
        village_id, file.filename or "", file.file, sheet, ctx
    )
    return MapUploadResponse(
        map_version=MapVersionOut.model_validate(version), job=JobOut.model_validate(job)
    )


@router.get("/maps/{map_id}", response_model=MapVersionOut, summary="A map version")
def get_map_version(
    map_id: uuid.UUID,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
    storage: ObjectStorage = Depends(get_storage),
) -> MapVersionOut:
    return MapVersionOut.model_validate(MapService(db, settings, storage).get_version(map_id))


@router.post(
    "/maps/{map_id}/process",
    response_model=JobOut,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Re-run background processing for a map version (e.g. after a failure)",
    dependencies=[Depends(require_map_editor)],
)
def reprocess_map(
    map_id: uuid.UUID,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
    storage: ObjectStorage = Depends(get_storage),
    dispatcher: JobDispatcher = Depends(get_dispatcher),
    ctx: RequestContext = Depends(get_actor_context),
) -> JobOut:
    job = MapService(db, settings, storage, dispatcher).reprocess(map_id, ctx)
    return JobOut.model_validate(job)


@router.get(
    "/maps/{map_id}/preview",
    response_class=FileResponse,
    summary="PNG preview of the processed raster (pixel space, for placing control points)",
    responses={200: {"content": {"image/png": {}}}},
)
def get_map_preview(
    map_id: uuid.UUID,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
    storage: ObjectStorage = Depends(get_storage),
) -> FileResponse:
    version = MapService(db, settings, storage).get_version(map_id)
    if not version.preview_key:
        raise NotFoundError("No preview available for this map version")
    tmpdir = tempfile.mkdtemp(prefix="preview-")
    path = FsPath(tmpdir) / "preview.png"
    try:
        storage.download_to(version.preview_key, path)
    except Exception:
        shutil.rmtree(tmpdir, ignore_errors=True)
        raise
    return FileResponse(
        path,
        media_type="image/png",
        headers={"Cache-Control": "private, max-age=300"},
        background=BackgroundTask(shutil.rmtree, tmpdir, ignore_errors=True),
    )


# ---------------------------------------------------------------- georeferencing
@router.get(
    "/maps/{map_id}/control-points",
    response_model=list[ControlPointOut],
    summary="Ground control points and check points, with saved residuals",
)
def list_control_points(
    map_id: uuid.UUID,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
) -> list[ControlPointOut]:
    points = GeoreferencingService(db, settings).list_control_points(map_id)
    return [ControlPointOut.model_validate(p) for p in points]


@router.post(
    "/maps/{map_id}/control-points",
    response_model=list[ControlPointOut],
    summary="Replace all control/check points of a map version",
    description=(
        "Replaces the full set. Pixel coordinates: origin at the image's top-left corner, "
        "y downwards. Ground coordinates: x = longitude/easting, y = latitude/northing, in "
        "the given `ground_crs` (`EPSG:<code>`). Any previous georeferencing of this version "
        "is invalidated."
    ),
    dependencies=[Depends(require_map_editor)],
)
def replace_control_points(
    map_id: uuid.UUID,
    body: ControlPointsReplace,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
    ctx: RequestContext = Depends(get_actor_context),
) -> list[ControlPointOut]:
    points = GeoreferencingService(db, settings).replace_control_points(map_id, body.points, ctx)
    return [ControlPointOut.model_validate(p) for p in points]


@router.post(
    "/maps/{map_id}/georeference",
    response_model=GeoreferenceResult,
    summary="Fit and (unless dry_run) save the georeferencing; queues GeoTIFF generation",
    description=(
        "`affine`: least-squares fit on control points into an explicit metric projected "
        "`target_crs`; residuals and check-point RMSE in metres. `embedded`: confirm the "
        "file's own GeoTIFF/GeoPDF georeferencing (`target_crs` must equal it), validated "
        "with check points. Saving is refused (422) unless thresholds are met."
    ),
    dependencies=[Depends(require_map_editor)],
)
def georeference_map(
    map_id: uuid.UUID,
    body: GeoreferenceRequest,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
    dispatcher: JobDispatcher = Depends(get_dispatcher),
    ctx: RequestContext = Depends(get_actor_context),
) -> GeoreferenceResult:
    return GeoreferencingService(db, settings, dispatcher).georeference(map_id, body, ctx)


@router.post(
    "/maps/{map_id}/georeference/extent",
    response_model=GeoreferenceResult,
    summary="Georeference an exact map export (e.g. Bhu-Naksha) from its known extent",
    dependencies=[Depends(require_map_editor)],
)
def georeference_map_extent(
    map_id: uuid.UUID,
    body: ExtentGeoreferenceRequest,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
    dispatcher: JobDispatcher = Depends(get_dispatcher),
    ctx: RequestContext = Depends(get_actor_context),
) -> GeoreferenceResult:
    return GeoreferencingService(db, settings, dispatcher).georeference_from_extent(
        map_id, body, ctx
    )


# ---------------------------------------------------------------- jobs
@router.get("/jobs/{job_id}", response_model=JobOut, summary="Processing job status")
def get_job(job_id: uuid.UUID, db: Session = Depends(get_db)) -> JobOut:
    return JobOut.model_validate(JobService(db).get(job_id))
