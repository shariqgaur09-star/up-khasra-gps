"""Public Khasra lookup, search and plot detail (published data only)."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy.orm import Session

from app.api.deps import get_db, get_settings_dep
from app.api.v1.endpoints.villages import VILLAGE_ID_PATTERN, Accuracy, Lat, Lng, no_store
from app.core.config import Settings
from app.core.metrics import LOOKUPS
from app.schemas.lookup import LookupResponse, PlotDetail, SearchResponse
from app.services.lookup_service import LookupService
from app.services.public_map_service import PublicMapService

router = APIRouter(prefix="/khasra", tags=["khasra"])


@router.get(
    "/lookup",
    response_model=LookupResponse,
    summary="Identify the Khasra plot at a GPS position",
    description=(
        "Returns an explicit `status` and a candidate list. `plot` is set only for "
        "`match`: exactly one plot contains the point, no other plot is within the GPS "
        "accuracy radius, and accuracy is within the configured limits. Informational "
        "only — not a legal record."
    ),
)
def lookup(
    lat: Lat,
    lng: Lng,
    accuracy: Accuracy,
    response: Response,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
) -> LookupResponse:
    no_store(response)
    result = LookupService(db, settings).lookup(lat, lng, accuracy)
    LOOKUPS.labels(result.status.value).inc()
    return result


@router.get(
    "/search",
    response_model=SearchResponse,
    summary="Search a village's published plots by Khasra number (exact, then prefix)",
)
def search(
    village_id: Annotated[str, Query(min_length=3, max_length=64, pattern=VILLAGE_ID_PATTERN)],
    number: Annotated[str, Query(min_length=1, max_length=64)],
    response: Response,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
) -> SearchResponse:
    response.headers["Cache-Control"] = f"public, max-age={settings.public_cache_max_age_s}"
    return PublicMapService(db, settings).search(village_id, number)


@router.get(
    "/{plot_id}",
    response_model=PlotDetail,
    summary="A published plot with its village, neighbours and map accuracy",
)
def plot_detail(
    plot_id: uuid.UUID,
    response: Response,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
) -> PlotDetail:
    response.headers["Cache-Control"] = f"public, max-age={settings.public_cache_max_age_s}"
    return PublicMapService(db, settings).plot_detail(plot_id)
