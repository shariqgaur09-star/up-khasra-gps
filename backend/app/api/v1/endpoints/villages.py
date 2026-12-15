"""Public, read-only village metadata. Only active villages are visible."""

import shutil
import tempfile
from pathlib import Path as FsPath
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path, Query, Request, Response
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session
from starlette.background import BackgroundTask

from app.api.deps import get_db, get_settings_dep, get_storage
from app.core.config import Settings
from app.core.errors import NotFoundError, UnprocessableError
from app.models.enums import OnboardingStatus
from app.repositories.geography_repository import VillageFilters
from app.schemas.common import Page, Pagination, pagination_params
from app.schemas.lookup import VillageDetectResponse, VillageMapResponse
from app.schemas.villages import VillageDetail, VillageSummary
from app.services.lookup_service import LookupService
from app.services.public_map_service import PublicMapService
from app.services.storage import ObjectStorage
from app.services.village_service import VillageService

router = APIRouter(prefix="/villages", tags=["villages"])

VILLAGE_ID_PATTERN = r"^[A-Z0-9]+(-[A-Z0-9]+)*$"
VillageIdPath = Annotated[
    str, Path(min_length=3, max_length=64, pattern=VILLAGE_ID_PATTERN, description="Village code")
]
AdminCode = Annotated[str | None, Query(max_length=16, pattern=r"^[A-Z0-9-]+$")]


Lat = Annotated[float, Query(ge=-90, le=90, description="Latitude (WGS 84)")]
Lng = Annotated[float, Query(ge=-180, le=180, description="Longitude (WGS 84)")]
Accuracy = Annotated[
    float, Query(gt=0, le=100_000, description="Device-reported GPS accuracy radius, metres")
]


def _cache(response: Response, settings: Settings) -> None:
    response.headers["Cache-Control"] = f"public, max-age={settings.public_cache_max_age_s}"


def no_store(response: Response) -> None:
    # Locations are personal data: never cache lookup responses anywhere.
    response.headers["Cache-Control"] = "no-store"


def _versioned(request: Request, response: Response, version_id: str) -> bool:
    """Published versions are immutable, so the version id is a strong ETag.
    Returns True when the client's copy is current (caller should answer 304)."""
    etag = f'"{version_id}"'
    response.headers["ETag"] = etag
    response.headers["Cache-Control"] = "public, max-age=300"
    return request.headers.get("if-none-match") == etag


def _cache_headers(response: Response) -> dict[str, str]:
    # Only the caching headers: copying all headers would carry over Content-Length: 0
    # from an empty probe response and truncate the file.
    return {k: response.headers[k] for k in ("etag", "cache-control") if k in response.headers}


def _parse_bbox(bbox: str | None) -> tuple[float, float, float, float] | None:
    if bbox is None:
        return None
    try:
        w, s, e, n = (float(v) for v in bbox.split(","))
    except ValueError as exc:
        raise UnprocessableError("bbox must be 'west,south,east,north'") from exc
    if not (-180 <= w < e <= 180 and -90 <= s < n <= 90):
        raise UnprocessableError("bbox is out of range or inverted")
    return w, s, e, n


@router.get(
    "/detect",
    response_model=VillageDetectResponse,
    summary="Identify the village at a GPS position (published villages only)",
)
def detect_village(
    lat: Lat,
    lng: Lng,
    accuracy: Accuracy,
    response: Response,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
) -> VillageDetectResponse:
    no_store(response)
    return LookupService(db, settings).detect_village(lat, lng, accuracy)


@router.get("", response_model=Page[VillageSummary], summary="List villages")
def list_villages(
    response: Response,
    page: Pagination = Depends(pagination_params),
    state: AdminCode = None,
    district: AdminCode = None,
    tehsil: AdminCode = None,
    status: OnboardingStatus | None = None,
    published_only: bool = False,
    q: Annotated[
        str | None, Query(min_length=1, max_length=64, description="Name/code/alias")
    ] = None,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
) -> Page[VillageSummary]:
    filters = VillageFilters(
        state_code=state,
        district_code=district,
        tehsil_code=tehsil,
        onboarding_status=status,
        published_only=published_only,
        search=q,
    )
    items, total = VillageService(db).list(filters, page.limit, page.offset)
    _cache(response, settings)
    return Page(items=items, total=total, limit=page.limit, offset=page.offset)


@router.get(
    "/{village_id}/map",
    response_model=VillageMapResponse,
    summary="Published map of a village: extent, plot layer URL, raster overlay",
)
def village_map(
    village_id: VillageIdPath,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
) -> VillageMapResponse | Response:
    result = PublicMapService(db, settings).village_map(village_id, "/api/v1")
    if _versioned(request, response, str(result.map_version.map_version_id)):
        return Response(status_code=304, headers=_cache_headers(response))
    return result


@router.get(
    "/{village_id}/map/image",
    response_class=FileResponse,
    summary="Cadastral raster preview of the published map (PNG)",
    responses={200: {"content": {"image/png": {}}}},
)
def village_map_image(
    village_id: VillageIdPath,
    request: Request,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
    storage: ObjectStorage = Depends(get_storage),
) -> Response:
    _, version = PublicMapService(db, settings).published(village_id)
    if not version.preview_key:
        raise NotFoundError("This published map has no raster image")
    probe = Response()
    if _versioned(request, probe, str(version.id)):
        return Response(status_code=304, headers=_cache_headers(probe))
    tmpdir = tempfile.mkdtemp(prefix="pubimg-")
    path = FsPath(tmpdir) / "map.png"
    try:
        storage.download_to(version.preview_key, path)
    except Exception:
        shutil.rmtree(tmpdir, ignore_errors=True)
        raise
    return FileResponse(
        path,
        media_type="image/png",
        headers=_cache_headers(probe),
        background=BackgroundTask(shutil.rmtree, tmpdir, ignore_errors=True),
    )


@router.get(
    "/{village_id}/plots",
    summary="Published Khasra plots (GeoJSON, EPSG:4326)",
    response_model=dict[str, Any],
)
def village_plots(
    village_id: VillageIdPath,
    request: Request,
    response: Response,
    bbox: Annotated[str | None, Query(max_length=100, description="west,south,east,north")] = None,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
) -> Any:
    data = PublicMapService(db, settings).plots_geojson(village_id, _parse_bbox(bbox))
    if bbox is None and _versioned(request, response, data["map_version_id"]):
        return Response(status_code=304, headers=_cache_headers(response))
    if bbox is not None:
        _cache(response, settings)
    return data


@router.get("/{village_id}", response_model=VillageDetail, summary="Village metadata")
def get_village(
    village_id: VillageIdPath,
    response: Response,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
) -> VillageDetail:
    detail = VillageService(db).get(village_id)
    _cache(response, settings)
    return detail
