"""Bhu-Naksha sync: admin endpoints and the token-authenticated browser relay."""

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, Path
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import (
    get_actor_context,
    get_db,
    get_dispatcher,
    get_settings_dep,
    get_storage,
    require_map_editor,
)
from app.core.config import Settings
from app.services.audit_service import RequestContext
from app.services.bhunaksha_sync import SyncService
from app.services.job_service import JobDispatcher
from app.services.storage import ObjectStorage

router = APIRouter(tags=["bhunaksha-sync"])

Token = Annotated[str, Path(min_length=20, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")]


class SyncCreate(BaseModel):
    gis_code: str = Field(pattern=r"^\d{14}$", examples=["13200704110216"])


class SyncCreated(BaseModel):
    sync_id: uuid.UUID
    relay_url_path: str
    expires_at: str


@router.post(
    "/admin/villages/{village_id}/bhunaksha-sync",
    response_model=SyncCreated,
    summary="Start an automatic Bhu-Naksha import; returns the one-time relay code",
    dependencies=[Depends(require_map_editor)],
)
def start_sync(
    village_id: str,
    body: SyncCreate,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
    storage: ObjectStorage = Depends(get_storage),
    ctx: RequestContext = Depends(get_actor_context),
) -> SyncCreated:
    sync, token = SyncService(db, settings, storage).create(village_id, body.gis_code, ctx)
    return SyncCreated(
        sync_id=sync.id,
        relay_url_path=f"/api/v1/relay/{token}",
        expires_at=sync.expires_at.isoformat(),
    )


@router.get(
    "/admin/bhunaksha-sync/{sync_id}",
    response_model=dict[str, Any],
    summary="Progress and final report of a sync",
    dependencies=[Depends(require_map_editor)],
)
def sync_status(
    sync_id: uuid.UUID,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
    storage: ObjectStorage = Depends(get_storage),
) -> dict[str, Any]:
    service = SyncService(db, settings, storage)
    sync = service.get(sync_id)
    view = service._view(sync)
    view.pop("batch", None)
    view["map_version_id"] = str(sync.map_version_id) if sync.map_version_id else None
    return view


@router.get("/relay/{token}/next", response_model=dict[str, Any], include_in_schema=False)
def relay_next(
    token: Token,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
    storage: ObjectStorage = Depends(get_storage),
    dispatcher: JobDispatcher = Depends(get_dispatcher),
) -> dict[str, Any]:
    return SyncService(db, settings, storage, dispatcher).next_batch(token)


@router.post("/relay/{token}/results", response_model=dict[str, Any], include_in_schema=False)
def relay_results(
    token: Token,
    body: Annotated[dict[str, Any], Body()],
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
    storage: ObjectStorage = Depends(get_storage),
    dispatcher: JobDispatcher = Depends(get_dispatcher),
) -> dict[str, Any]:
    return SyncService(db, settings, storage, dispatcher).submit(token, body)
