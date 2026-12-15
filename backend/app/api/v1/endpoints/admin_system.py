"""Admin: users & roles (super_admin), audit log (admin), map jobs and draft map view."""

import uuid
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, status
from pydantic import BaseModel, ConfigDict, Field
from pyproj import Transformer
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.api.deps import (
    get_actor_context,
    get_db,
    get_settings_dep,
    require_admin,
    require_roles,
    require_staff,
)
from app.core.config import Settings
from app.core.errors import NotFoundError, UnprocessableError
from app.models.enums import RoleName
from app.models.system import ProcessingJob
from app.repositories.map_repository import MapRepository
from app.schemas.common import Page, Pagination, pagination_params
from app.schemas.maps import JobOut
from app.services.admin_service import AuditQueryService, UserAdminService, user_out
from app.services.audit_service import RequestContext
from app.services.auth_service import AuthService

router = APIRouter(
    prefix="/admin", tags=["admin: users, audit, jobs"], dependencies=[Depends(require_staff)]
)
require_super_admin = require_roles(RoleName.SUPER_ADMIN)


class UserOut(BaseModel):
    id: uuid.UUID
    email: str
    full_name: str
    roles: list[str]
    is_active: bool
    last_login_at: datetime | None
    created_at: datetime


class UserCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    email: str = Field(max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    full_name: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=12, max_length=1024)
    roles: list[RoleName] = Field(min_length=1)


class UserUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    roles: list[RoleName] | None = Field(default=None, min_length=1)
    is_active: bool | None = None


class AuditEntry(BaseModel):
    id: int
    occurred_at: datetime
    actor_email: str | None
    action: str
    entity_type: str
    entity_id: str | None
    before: dict[str, Any] | None
    after: dict[str, Any] | None
    ip_address: str | None
    request_id: str | None


class DraftMapView(BaseModel):
    """Everything an editor map needs for a (draft or published) raster version."""

    map_version_id: uuid.UUID
    bbox: list[float] | None
    image: dict[str, Any] | None
    source_crs: str | None


# ------------------------------------------------------------------ users
@router.get("/users", response_model=list[UserOut], dependencies=[Depends(require_super_admin)])
def list_users(db: Session = Depends(get_db)) -> list[UserOut]:
    return [UserOut(**user_out(u)) for u in UserAdminService(db).all_users()]


@router.post(
    "/users",
    response_model=UserOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_super_admin)],
)
def create_user(
    body: UserCreate,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
    ctx: RequestContext = Depends(get_actor_context),
) -> UserOut:
    try:
        user = AuthService(db, settings).create_user(
            body.email, body.full_name, body.password, body.roles, ctx
        )
    except ValueError as exc:
        raise UnprocessableError(str(exc)) from exc
    return UserOut(**user_out(user))


@router.patch(
    "/users/{user_id}", response_model=UserOut, dependencies=[Depends(require_super_admin)]
)
def update_user(
    user_id: uuid.UUID,
    body: UserUpdate,
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_actor_context),
) -> UserOut:
    user = UserAdminService(db).update(user_id, body.roles, body.is_active, ctx)
    return UserOut(**user_out(user))


# ------------------------------------------------------------------ audit
@router.get(
    "/audit-logs",
    response_model=Page[AuditEntry],
    dependencies=[Depends(require_admin)],
    summary="Audit trail, newest first",
)
def audit_logs(
    page: Pagination = Depends(pagination_params),
    entity_type: Annotated[str | None, Query(max_length=64)] = None,
    entity_id: Annotated[str | None, Query(max_length=64)] = None,
    action: Annotated[str | None, Query(max_length=64, description="Prefix, e.g. 'map.'")] = None,
    db: Session = Depends(get_db),
) -> Page[AuditEntry]:
    items, total = AuditQueryService(db).search(
        page.limit, page.offset, entity_type, entity_id, action
    )
    return Page(
        items=[AuditEntry(**i) for i in items], total=total, limit=page.limit, offset=page.offset
    )


# ------------------------------------------------------------------ jobs & editor map
@router.get(
    "/maps/{map_id}/jobs", response_model=list[JobOut], summary="Processing jobs of a map version"
)
def map_jobs(map_id: uuid.UUID, db: Session = Depends(get_db)) -> list[JobOut]:
    jobs = db.scalars(
        select(ProcessingJob)
        .where(ProcessingJob.map_version_id == map_id)
        .order_by(ProcessingJob.created_at.desc(), ProcessingJob.started_at.desc().nulls_last())
        .limit(50)
    )
    return [JobOut.model_validate(j) for j in jobs]


@router.get(
    "/maps/{map_id}/view",
    response_model=DraftMapView,
    summary="Georeferenced image corners and extent for the editor map",
)
def map_view(map_id: uuid.UUID, db: Session = Depends(get_db)) -> DraftMapView:
    version = MapRepository(db).get_version(map_id)
    if version is None:
        raise NotFoundError("Map version not found")
    params = version.transformation_params or {}
    gt = params.get("geotransform")
    meta = version.source_metadata or {}
    image = None
    corners: list[list[float]] = []
    if gt and version.source_crs and version.preview_key and meta.get("width"):
        to_ll = Transformer.from_crs(version.source_crs, "EPSG:4326", always_xy=True)
        w, h = float(meta["width"]), float(meta["height"])
        for px, py in ((0, 0), (w, 0), (w, h), (0, h)):
            lng, lat = to_ll.transform(
                gt[0] + gt[1] * px + gt[2] * py, gt[3] + gt[4] * px + gt[5] * py
            )
            corners.append([lng, lat])
        image = {"url": f"/api/v1/admin/maps/{map_id}/preview", "coordinates": corners}
    bbox: list[float] | None = None
    if corners:
        lngs, lats = [c[0] for c in corners], [c[1] for c in corners]
        bbox = [min(lngs), min(lats), max(lngs), max(lats)]
    else:
        ext = db.execute(
            text(
                "SELECT ST_XMin(e), ST_YMin(e), ST_XMax(e), ST_YMax(e) FROM "
                "(SELECT ST_Extent(geometry) e FROM khasra_plots WHERE map_version_id = :v) s"
            ),
            {"v": map_id},
        ).one()
        if ext[0] is not None:
            bbox = [float(v) for v in ext]
    return DraftMapView(
        map_version_id=version.id, bbox=bbox, image=image, source_crs=version.source_crs
    )
