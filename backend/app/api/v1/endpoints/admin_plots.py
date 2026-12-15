"""Admin APIs for digitization, validation, publication and rollback."""

import uuid
from typing import Any

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.orm import Session

from app.api.deps import (
    get_actor_context,
    get_db,
    get_dispatcher,
    get_settings_dep,
    require_admin,
    require_map_editor,
    require_roles,
    require_staff,
)
from app.api.v1.endpoints.villages import VillageIdPath
from app.core.config import Settings
from app.models.enums import RoleName
from app.schemas.maps import JobOut, MapVersionOut
from app.schemas.plots import (
    NumberingResult,
    NumberingSummary,
    NumberingTask,
    PlotChangeResult,
    PlotCreate,
    PlotExtract,
    PlotFeature,
    PlotFeatureCollection,
    PlotImport,
    PlotMerge,
    PlotSplit,
    PlotUpdate,
    PlotVerify,
    PublishRequest,
    RollbackRequest,
    VerifyResult,
)
from app.services.audit_service import RequestContext
from app.services.digitization_service import DigitizationService
from app.services.job_service import JobDispatcher
from app.services.publication_service import PublicationService
from app.services.validation_service import ValidationService

router = APIRouter(
    prefix="/admin",
    tags=["admin: digitization & publication"],
    dependencies=[Depends(require_staff)],
)
require_reviewer = require_roles(RoleName.REVIEWER, RoleName.ADMIN)


# ------------------------------------------------------------------ plots
@router.get(
    "/maps/{map_id}/plots",
    response_model=PlotFeatureCollection,
    summary="All Khasra plots of a map version (GeoJSON, EPSG:4326)",
)
def list_plots(map_id: uuid.UUID, db: Session = Depends(get_db)) -> PlotFeatureCollection:
    return DigitizationService(db).list_plots(map_id)


@router.post(
    "/maps/{map_id}/plots",
    response_model=PlotFeature,
    status_code=status.HTTP_201_CREATED,
    summary="Digitize a plot",
    dependencies=[Depends(require_map_editor)],
)
def create_plot(
    map_id: uuid.UUID,
    body: PlotCreate,
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_actor_context),
) -> PlotFeature:
    return DigitizationService(db).create(map_id, body, ctx)


@router.patch(
    "/plots/{plot_id}",
    response_model=PlotFeature,
    summary="Edit a plot's number and/or geometry (resets verification)",
    dependencies=[Depends(require_map_editor)],
)
def update_plot(
    plot_id: uuid.UUID,
    body: PlotUpdate,
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_actor_context),
) -> PlotFeature:
    return DigitizationService(db).update(plot_id, body, ctx)


@router.delete(
    "/plots/{plot_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a plot",
    dependencies=[Depends(require_map_editor)],
)
def delete_plot(
    plot_id: uuid.UUID,
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_actor_context),
) -> Response:
    DigitizationService(db).delete(plot_id, ctx)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/plots/{plot_id}/split",
    response_model=PlotChangeResult,
    summary="Split a plot along a line",
    dependencies=[Depends(require_map_editor)],
)
def split_plot(
    plot_id: uuid.UUID,
    body: PlotSplit,
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_actor_context),
) -> PlotChangeResult:
    return DigitizationService(db).split(plot_id, body, ctx)


@router.post(
    "/maps/{map_id}/plots/merge",
    response_model=PlotChangeResult,
    summary="Merge adjacent plots into one",
    dependencies=[Depends(require_map_editor)],
)
def merge_plots(
    map_id: uuid.UUID,
    body: PlotMerge,
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_actor_context),
) -> PlotChangeResult:
    return DigitizationService(db).merge(map_id, body, ctx)


@router.post(
    "/maps/{map_id}/plots/verify",
    response_model=VerifyResult,
    summary="Reviewer confirms plots match the source map (four-eyes: not your own edits)",
    dependencies=[Depends(require_reviewer)],
)
def verify_plots(
    map_id: uuid.UUID,
    body: PlotVerify,
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_actor_context),
) -> VerifyResult:
    return VerifyResult(verified=DigitizationService(db).verify(map_id, body.plot_ids, ctx))


@router.post(
    "/maps/{map_id}/digitization",
    response_model=JobOut,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Import plots from a GeoJSON/Shapefile map version (as unverified plots)",
    dependencies=[Depends(require_map_editor)],
)
def import_plots(
    map_id: uuid.UUID,
    body: PlotImport,
    db: Session = Depends(get_db),
    dispatcher: JobDispatcher = Depends(get_dispatcher),
    ctx: RequestContext = Depends(get_actor_context),
) -> JobOut:
    return JobOut.model_validate(
        DigitizationService(db, dispatcher).start_import(map_id, body, ctx)
    )


@router.post(
    "/maps/{map_id}/plots/extract",
    response_model=JobOut,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Automatically detect plot outlines (and OCR numbers) in a georeferenced image map",
    dependencies=[Depends(require_map_editor)],
)
def extract_plots(
    map_id: uuid.UUID,
    body: PlotExtract,
    db: Session = Depends(get_db),
    dispatcher: JobDispatcher = Depends(get_dispatcher),
    ctx: RequestContext = Depends(get_actor_context),
) -> JobOut:
    return JobOut.model_validate(
        DigitizationService(db, dispatcher).start_extraction(map_id, body, ctx)
    )


@router.get(
    "/maps/{map_id}/plots/numbering-task",
    response_model=NumberingTask,
    summary="One interior point per plot (map CRS), to be numbered by the authority's map",
    dependencies=[Depends(require_map_editor)],
)
def numbering_task(map_id: uuid.UUID, db: Session = Depends(get_db)) -> NumberingTask:
    return DigitizationService(db).numbering_task(map_id)


@router.post(
    "/maps/{map_id}/plots/numbering",
    response_model=NumberingSummary,
    summary="Apply plot numbers returned by the authority for the numbering-task points",
    dependencies=[Depends(require_map_editor)],
)
def apply_numbering(
    map_id: uuid.UUID,
    body: NumberingResult,
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_actor_context),
) -> NumberingSummary:
    return DigitizationService(db).apply_numbering(map_id, body, ctx)


# ------------------------------------------------------------------ validation / publication
@router.post(
    "/maps/{map_id}/validate",
    response_model=dict[str, Any],
    summary="Validate geometry and numbering; store and return the report",
    dependencies=[Depends(require_roles(RoleName.ADMIN, RoleName.GIS_OPERATOR, RoleName.REVIEWER))],
)
def validate_map(
    map_id: uuid.UUID,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
    ctx: RequestContext = Depends(get_actor_context),
) -> dict[str, Any]:
    return ValidationService(db, settings).validate(map_id, ctx)


@router.post(
    "/maps/{map_id}/publish",
    response_model=MapVersionOut,
    summary="Publish a validated map version; it becomes the village's lookup data",
    dependencies=[Depends(require_admin)],
)
def publish_map(
    map_id: uuid.UUID,
    body: PublishRequest,
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_actor_context),
) -> MapVersionOut:
    version = PublicationService(db).publish(map_id, body.acknowledge_warnings, ctx)
    return MapVersionOut.model_validate(version)


@router.post(
    "/villages/{village_id}/rollback",
    response_model=MapVersionOut,
    summary="Restore a previously published (superseded) map version",
    dependencies=[Depends(require_admin)],
)
def rollback_village(
    village_id: VillageIdPath,
    body: RollbackRequest,
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_actor_context),
) -> MapVersionOut:
    version = PublicationService(db).rollback(village_id, body.map_version_id, ctx)
    return MapVersionOut.model_validate(version)
