"""Automatic village import from UP Bhu-Naksha, relayed through an administrator's browser.

Bhu-Naksha has no published API and is protected by a captcha, so the server never
contacts it. Instead an administrator opens the village in Bhu-Naksha and runs the
"Khasra GPS sync" bookmarklet with a one-time code. The bookmarklet asks this service
for small batches of requests (village extent, map images, "which plot is at x, y",
"where is plot n"), performs them in the administrator's own session — two at a time —
and posts the answers back. This service drives the whole pipeline:

  extent → map tiles → mosaic → upload → georeference (exact extent) → trace plots
  → number every shape from Bhu-Naksha → merge pieces → locate missing numbers
  → close-up images → confirm regions with Bhu-Naksha → add missing plots
  → verify random points against Bhu-Naksha → report

Heavy image work runs in the worker (``bhunaksha_sync`` jobs). Every plot number comes
from Bhu-Naksha's own answer; nothing is guessed. Results stay draft and unverified.
"""

import base64
import hashlib
import io
import json
import math
import re
import secrets
import tempfile
import uuid
from collections.abc import Callable
from contextlib import AbstractContextManager, suppress
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import structlog
from geoalchemy2.shape import from_shape, to_shape
from pyproj import Transformer
from shapely import wkt
from shapely.geometry import MultiPolygon
from shapely.geometry.base import BaseGeometry
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import (
    AppError,
    ConflictError,
    InvalidStateError,
    NotFoundError,
    UnprocessableError,
)
from app.models import KhasraAttribute, KhasraPlot, MapVersion, ProcessingJob, SyncSession
from app.models.enums import (
    DigitizationMethod,
    JobStatus,
    JobType,
    PlotValidationStatus,
    ProcessingStatus,
    PublicationStatus,
    SyncStatus,
)
from app.models.geography import API_SRID
from app.repositories.geography_repository import GeographyRepository
from app.repositories.map_repository import JobRepository, MapRepository
from app.schemas.georeferencing import ExtentGeoreferenceRequest
from app.schemas.plots import NumberingResult, PlotExtract
from app.services.audit_service import AuditService, RequestContext
from app.services.digitization_service import DigitizationService
from app.services.georeferencing_service import GeoreferencingService
from app.services.job_service import JobDispatcher
from app.services.map_service import MapService, MapSheetInfo
from app.services.storage import ObjectStorage
from app.spatial.bhunaksha import (
    BhunakshaImageError,
    Detail,
    Grid,
    Regions,
    assemble_plot,
    detail_regions,
    detail_request,
    export_filename,
    export_grid,
    stitch,
    write_png,
)
from app.spatial.extraction import boundary_mask, read_pnm, text_ink, word_boxes
from app.spatial.gdal import GdalTools
from app.spatial.geometry import (
    UNLABELLED_PREFIX,
    GeometryError,
    geodesic_area_sq_m,
    normalize_khasra_number,
    to_multipolygon,
)

logger = structlog.get_logger(__name__)

TOKEN_TTL = timedelta(hours=3)
RELAY_IDLE_TTL = timedelta(hours=1)
GIS_CODE_RE = re.compile(r"^\d{14}$")
SHEET_TITLE = "Bhu-Naksha (automatic sync)"
SOURCE_AUTHORITY = "UP Bhu-Naksha (upbhunaksha.gov.in)"
POINT_BATCH = 40
TILE_BATCH = 4
VERIFY_POINTS = 600
MAX_BBOX_ERROR_M = 1.5
# Gaps smaller than this (text inside plots, hairline slivers) go to the neighbour with
# the longest shared edge; larger gaps are assigned by asking Bhu-Naksha.
SMALL_GAP_M2 = 20.0

_GAPS_SQL = """
WITH u AS (SELECT ST_Union(geometry) g FROM khasra_plots WHERE map_version_id = :v),
outer_ AS (SELECT ST_Union(ST_MakePolygon(ST_ExteriorRing((d).geom))) g
           FROM (SELECT ST_Dump(g) d FROM u) x),
gaps AS (SELECT (ST_Dump(ST_Difference(outer_.g, u.g))).geom h FROM outer_, u)
SELECT ST_AsText(h), ST_Area(h::geography),
       ST_X(ST_Transform(ST_PointOnSurface(h), :srid)),
       ST_Y(ST_Transform(ST_PointOnSurface(h), :srid))
FROM gaps WHERE ST_GeometryType(h) = 'ST_Polygon' AND ST_Area(h::geography) > 0.01
"""

_GAP_BOXES_SQL = """
WITH u AS (SELECT ST_Union(geometry) g FROM khasra_plots WHERE map_version_id = :v),
outer_ AS (SELECT ST_Union(ST_MakePolygon(ST_ExteriorRing((d).geom))) g
           FROM (SELECT ST_Dump(g) d FROM u) x),
gaps AS (SELECT (ST_Dump(ST_Difference(outer_.g, u.g))).geom h FROM outer_, u)
SELECT CAST(ST_Transform(h, :srid)::box2d AS text) FROM gaps
WHERE ST_GeometryType(h) = 'ST_Polygon' AND ST_Area(h::geography) >= :min
"""

_NEIGHBOUR_SQL = """
SELECT k.id FROM khasra_plots k
WHERE k.map_version_id = :v
  AND ST_Intersects(k.geometry, ST_Buffer(ST_GeomFromText(:h, 4326), 1e-7))
ORDER BY ST_Length(ST_Intersection(ST_Boundary(ST_GeomFromText(:h, 4326)),
                                   ST_Buffer(k.geometry, 1e-7))) DESC
LIMIT 1
"""

# A plot the authority names, even if the gap is a detached piece of it (long roads and
# channels are drawn as several pieces). Merged numbers match by any part: "88" matches
# "88@1645" and "483@1631" matches "483".
_NAMED_PLOT_SQL = """
SELECT k.id FROM khasra_plots k
WHERE k.map_version_id = :v
  AND string_to_array(k.khasra_number, '@') && string_to_array(CAST(:number AS text), '@')
ORDER BY k.khasra_number = :number DESC,
         ST_Distance(k.geometry, ST_GeomFromText(:h, 4326))
LIMIT 1
"""

_ABSORB_SQL = """
UPDATE khasra_plots k
SET geometry = ST_Multi(ST_CollectionExtract(ST_MakeValid(
        ST_Union(k.geometry, ST_GeomFromText(:h, 4326))), 3)),
    validation_status = 'unverified', verified_by = NULL, verified_at = NULL
WHERE k.id = :pid
"""
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"

# Stage → (progress at start, progress at end)
_PROGRESS: dict[str, tuple[int, int]] = {
    "extent": (0, 2),
    "tiles": (2, 15),
    "stitching": (15, 18),
    "upload": (18, 19),
    "converting": (19, 22),
    "georeferencing": (22, 25),
    "extracting": (25, 28),
    "labelling": (28, 30),
    "numbering": (30, 55),
    "locating": (55, 58),
    "details": (58, 66),
    "analysing": (66, 68),
    "probing": (68, 88),
    "assembling": (88, 89),
    "filling": (89, 91),
    "verifying": (91, 100),
    "done": (100, 100),
}
_MESSAGES = {
    "extent": "Reading the village extent",
    "tiles": "Downloading the village map",
    "stitching": "Joining map tiles",
    "upload": "Storing the map",
    "converting": "Processing the map image",
    "georeferencing": "Georeferencing from the exact extent",
    "extracting": "Tracing plot boundaries",
    "labelling": "Finding plot labels",
    "numbering": "Numbering every plot from Bhu-Naksha",
    "locating": "Locating plots not traced yet",
    "details": "Downloading close-ups of those plots",
    "analysing": "Analysing close-ups",
    "probing": "Confirming plot regions with Bhu-Naksha",
    "assembling": "Adding the remaining plots",
    "filling": "Closing gaps between plots",
    "verifying": "Checking random GPS points against Bhu-Naksha",
    "done": "Finished",
}


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _now() -> datetime:
    return datetime.now(UTC)


def _parse_json(text_: str | None) -> dict[str, Any] | None:
    if not text_ or not text_.strip():
        return None
    try:
        data = json.loads(text_)
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def _kide(answer: dict[str, Any]) -> str | None:
    data = _parse_json(answer.get("text")) if answer.get("ok") else None
    value = (data or {}).get("kide")
    return str(value).strip() or None if value is not None else None


MAX_CLOSEUP_SPAN_M = 280.0  # keeps close-ups at 0.1 m/pixel (3000 px incl. margins)


def merge_boxes(
    boxes: list[list[float]], *, max_growth: float = 1.5, max_span: float = MAX_CLOSEUP_SPAN_M
) -> list[list[float]]:
    """Combine overlapping boxes when the combined box is not much larger than both and
    still fits one sharp close-up."""

    def area(b: list[float]) -> float:
        return max(b[2] - b[0], 0) * max(b[3] - b[1], 0)

    out = [list(b) for b in boxes]
    changed = True
    while changed:
        changed = False
        for i in range(len(out)):
            for j in range(i + 1, len(out)):
                a, b = out[i], out[j]
                if a[0] > b[2] or b[0] > a[2] or a[1] > b[3] or b[1] > a[3]:
                    continue
                u = [min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])]
                fits = u[2] - u[0] <= max_span and u[3] - u[1] <= max_span
                if fits and area(u) <= max_growth * (area(a) + area(b)):
                    out[i] = u
                    del out[j]
                    changed = True
                    break
            if changed:
                break
    return out


def split_box(box: list[float], max_span: float = MAX_CLOSEUP_SPAN_M) -> list[list[float]]:
    """Tiles of at most ``max_span`` metres covering ``box``."""
    nx = max(1, math.ceil((box[2] - box[0]) / max_span))
    ny = max(1, math.ceil((box[3] - box[1]) / max_span))
    w, h = (box[2] - box[0]) / nx, (box[3] - box[1]) / ny
    return [
        [box[0] + i * w, box[1] + j * h, box[0] + (i + 1) * w, box[1] + (j + 1) * h]
        for j in range(ny)
        for i in range(nx)
    ]


def number_parts(number: str) -> list[str]:
    """Bhu-Naksha joins plots merged in its records as e.g. ``636@1649``."""
    return [p for p in number.split("@") if p]


def missing_numbers(found: set[str], tail: int = 50) -> list[str]:
    """Integer plot numbers not found: gaps from 1 to the highest one seen, plus the next
    ``tail`` numbers (the highest-numbered plots may be the ones not traced)."""
    parts = {p for n in found for p in number_parts(n)}
    ints = [int(p) for p in parts if p.isdigit()]
    if not ints:
        return []
    return [str(i) for i in range(1, max(ints) + tail + 1) if str(i) not in parts]


class SyncService:
    def __init__(
        self,
        session: Session,
        settings: Settings,
        storage: ObjectStorage,
        dispatcher: JobDispatcher | None = None,
    ) -> None:
        self._s = session
        self._settings = settings
        self._storage = storage
        self._dispatcher = dispatcher
        self._audit = AuditService(session)
        self._jobs = JobRepository(session)

    # ------------------------------------------------------------------ admin side
    def create(
        self, village_code: str, gis_code: str, ctx: RequestContext
    ) -> tuple[SyncSession, str]:
        if not GIS_CODE_RE.fullmatch(gis_code):
            raise UnprocessableError("gis_code must be the 14-digit Bhu-Naksha village code")
        village = GeographyRepository(self._s).get_village_by_code(village_code)
        if village is None:
            raise NotFoundError(f"Village {village_code!r} not found")
        token = secrets.token_urlsafe(24)
        sync = SyncSession(
            id=uuid.uuid4(),
            village_id=village.id,
            token_sha256=_hash(token),
            gis_code=gis_code,
            stage="extent",
            message=_MESSAGES["extent"],
            state={"village_code": village.village_code},
            created_by=ctx.actor_id,
            expires_at=_now() + TOKEN_TTL,
        )
        self._s.add(sync)
        self._s.flush()
        self._audit.record(
            ctx,
            "bhunaksha.sync.start",
            "village",
            village.village_code,
            after={"sync_id": str(sync.id), "gis_code": gis_code},
        )
        return sync, token

    def get(self, sync_id: uuid.UUID) -> SyncSession:
        sync = self._s.get(SyncSession, sync_id)
        if sync is None:
            raise NotFoundError("Sync session not found")
        return sync

    # ------------------------------------------------------------------ relay side
    def _by_token(self, token: str) -> SyncSession:
        sync = self._s.scalar(
            select(SyncSession)
            .where(SyncSession.token_sha256 == _hash(token))
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if sync is None or sync.expires_at < _now():
            raise NotFoundError("Unknown or expired sync code")
        # Sliding expiry: an active relay keeps its code alive.
        sync.expires_at = max(sync.expires_at, _now() + RELAY_IDLE_TTL)
        return sync

    def next_batch(self, token: str) -> dict[str, Any]:
        sync = self._by_token(token)
        if sync.status is SyncStatus.ACTIVE:
            try:
                self._advance(sync)
            except (AppError, BhunakshaImageError) as exc:
                self._fail(sync, getattr(exc, "message", str(exc)))
        return self._view(sync)

    def submit(self, token: str, body: dict[str, Any]) -> dict[str, Any]:
        sync = self._by_token(token)
        state = dict(sync.state)
        batch = state.get("batch")
        if sync.status is not SyncStatus.ACTIVE or not batch:
            return self._view(sync)
        if body.get("batch_id") != batch["id"]:
            raise ConflictError("Stale batch; ask for the next batch")
        answers = {str(r.get("id")): r for r in body.get("results") or [] if isinstance(r, dict)}
        state.pop("batch")
        sync.state = state
        try:
            self._record(sync, batch, answers)
        except (AppError, BhunakshaImageError) as exc:
            self._fail(sync, getattr(exc, "message", str(exc)))
        self._s.flush()
        return self._view(sync)

    # ------------------------------------------------------------------ state machine
    def _view(self, sync: SyncSession) -> dict[str, Any]:
        batch = (sync.state or {}).get("batch")
        return {
            "sync_id": str(sync.id),
            "status": sync.status.value,
            "stage": sync.stage,
            "progress": sync.progress,
            "message": sync.message,
            "gis_code": sync.gis_code,
            "batch": batch,
            "wait": sync.status is SyncStatus.ACTIVE and batch is None,
            "report": sync.report,
        }

    def _set_stage(self, sync: SyncSession, stage: str, fraction: float = 0.0) -> None:
        sync.stage = stage
        lo, hi = _PROGRESS[stage]
        sync.progress = int(lo + (hi - lo) * max(0.0, min(fraction, 1.0)))
        sync.message = _MESSAGES[stage]

    def _fail(self, sync: SyncSession, message: str) -> None:
        state = dict(sync.state)
        state.pop("batch", None)
        sync.state = state
        sync.status = SyncStatus.FAILED
        sync.message = message[:2000]
        logger.warning("bhunaksha_sync_failed", sync_id=str(sync.id), error=message)

    def _issue(self, sync: SyncSession, requests: list[dict[str, Any]]) -> None:
        state = dict(sync.state)
        state["batch"] = {"id": uuid.uuid4().hex, "requests": requests}
        sync.state = state

    def _advance(self, sync: SyncSession) -> None:
        """Move through stages that need no browser answers; issue the next batch."""
        for _ in range(20):
            if sync.status is not SyncStatus.ACTIVE or (sync.state or {}).get("batch"):
                return
            stage_before = sync.stage
            handler: Callable[[SyncSession], None] = getattr(self, f"_stage_{sync.stage}")
            handler(sync)
            if sync.stage == stage_before:
                return

    def _record(
        self, sync: SyncSession, batch: dict[str, Any], answers: dict[str, dict[str, Any]]
    ) -> None:
        handler: Callable[[SyncSession, dict[str, Any], dict[str, dict[str, Any]]], None] = getattr(
            self, f"_answers_{sync.stage}"
        )
        handler(sync, batch, answers)

    def _update(self, sync: SyncSession, **values: Any) -> dict[str, Any]:
        state = dict(sync.state)
        state.update(values)
        sync.state = state
        return state

    # ---- extent
    def _stage_extent(self, sync: SyncSession) -> None:
        g = sync.gis_code
        self._issue(
            sync, [{"id": "extent", "kind": "extent", "gis_levels": f"{g[:3]},{g[3:8]},{g[8:]}"}]
        )

    def _answers_extent(
        self, sync: SyncSession, _: dict[str, Any], answers: dict[str, dict[str, Any]]
    ) -> None:
        ext = _parse_json((answers.get("extent") or {}).get("text"))
        if not ext or not str(ext.get("crs", "")).upper().startswith("EPSG:"):
            raise UnprocessableError(
                "Bhu-Naksha did not return the village extent; check the gis code"
            )
        grid = export_grid(
            float(ext["xmin"]), float(ext["ymin"]), float(ext["xmax"]), float(ext["ymax"])
        )
        self._update(
            sync,
            crs=str(ext["crs"]).upper(),
            extent=[ext["xmin"], ext["ymin"], ext["xmax"], ext["ymax"]],
            grid=grid.to_dict(),
            tiles_done=[],
        )
        self._set_stage(sync, "tiles")

    # ---- tiles
    def _tile_keys(self, grid: Grid) -> list[str]:
        return [f"{tx}_{ty}" for ty in range(grid.rows) for tx in range(grid.cols)]

    def _stage_tiles(self, sync: SyncSession) -> None:
        state = sync.state
        grid = Grid.from_dict(state["grid"])
        done = set(state.get("tiles_done", []))
        keys = [k for k in self._tile_keys(grid) if k not in done]
        if not keys:
            self._start_job(sync, "stitch", {"grid": state["grid"], "tiles": self._tile_keys(grid)})
            self._set_stage(sync, "stitching")
            return
        requests = []
        for key in keys[:TILE_BATCH]:
            tx, ty = (int(v) for v in key.split("_"))
            requests.append(
                {
                    "id": key,
                    "kind": "wms",
                    "bbox": list(grid.tile_bbox(tx, ty)),
                    "width": grid.tile,
                    "height": grid.tile,
                    "crs": state["crs"],
                }
            )
        self._issue(sync, requests)

    def _store_png(self, key: str, answer: dict[str, Any] | None) -> bool:
        if not answer or not answer.get("ok") or not answer.get("png"):
            return False
        try:
            data = base64.b64decode(answer["png"], validate=True)
        except ValueError:
            return False
        if not data.startswith(PNG_MAGIC) or len(data) > 30 * 1024 * 1024:
            return False
        with tempfile.NamedTemporaryFile(suffix=".png") as tmp:
            tmp.write(data)
            tmp.flush()
            self._storage.put_file(key, Path(tmp.name), "image/png")
        return True

    def _answers_tiles(
        self, sync: SyncSession, batch: dict[str, Any], answers: dict[str, dict[str, Any]]
    ) -> None:
        done = list(sync.state.get("tiles_done", []))
        for req in batch["requests"]:
            if self._store_png(f"sync/{sync.id}/tiles/{req['id']}.png", answers.get(req["id"])):
                done.append(req["id"])
        state = self._update(sync, tiles_done=done)
        total = len(self._tile_keys(Grid.from_dict(state["grid"])))
        self._set_stage(sync, "tiles", len(done) / total)

    # ---- worker jobs
    def _start_job(self, sync: SyncSession, step: str, params: dict[str, Any]) -> None:
        if self._dispatcher is None:
            raise InvalidStateError("No job queue available")
        job = ProcessingJob(
            id=uuid.uuid4(),
            job_type=JobType.BHUNAKSHA_SYNC,
            status=JobStatus.QUEUED,
            map_version_id=sync.map_version_id,
            village_id=sync.village_id,
            created_by=sync.created_by,
            params={"sync_id": str(sync.id), "step": step} | params,
            celery_task_id=None,
        )
        self._s.add(job)
        job.celery_task_id = str(job.id)
        self._update(sync, job_id=str(job.id))
        self._s.commit()
        self._dispatcher.dispatch(job.id)

    def _job(self, sync: SyncSession) -> ProcessingJob | None:
        job_id = sync.state.get("job_id")
        return self._jobs.get(uuid.UUID(job_id)) if job_id else None

    def _job_done(self, sync: SyncSession) -> dict[str, Any] | None:
        job = self._job(sync)
        if job is None:
            raise InvalidStateError("Lost track of the processing job")
        if job.status is JobStatus.FAILED or job.status is JobStatus.CANCELLED:
            raise InvalidStateError(f"{job.job_type.value} failed: {job.error_message}")
        if job.status is not JobStatus.SUCCEEDED:
            return None
        return job.result or {}

    # ---- stitch / upload / convert / georeference / extract
    def _stage_stitching(self, sync: SyncSession) -> None:
        if self._job_done(sync) is not None:
            self._set_stage(sync, "upload")

    def _ctx(self, sync: SyncSession) -> RequestContext:
        return RequestContext(actor_id=sync.created_by, ip_address=None, request_id=None)

    def _stage_upload(self, sync: SyncSession) -> None:
        state = sync.state
        grid = Grid.from_dict(state["grid"])
        name = export_filename(sync.gis_code, state["crs"], grid)
        maps = MapRepository(self._s)
        sheet_id = self._s.scalar(
            text(
                "SELECT id FROM village_maps WHERE village_id = :v AND title = :t "
                "ORDER BY created_at LIMIT 1"
            ),
            {"v": sync.village_id, "t": SHEET_TITLE},
        )
        with tempfile.TemporaryDirectory() as tmp:
            mosaic = Path(tmp) / "mosaic.png"
            self._storage.download_to(f"sync/{sync.id}/mosaic.png", mosaic)
            service = MapService(self._s, self._settings, self._storage, self._dispatcher)
            try:
                version, _ = service.upload(
                    state["village_code"],
                    name,
                    io.BytesIO(mosaic.read_bytes()),
                    MapSheetInfo(
                        village_map_id=sheet_id,
                        title=None if sheet_id else SHEET_TITLE,
                        source_authority=SOURCE_AUTHORITY,
                        source_description=f"Automatic sync of Bhu-Naksha village {sync.gis_code}",
                    ),
                    self._ctx(sync),
                )
                version_id = version.id
            except ConflictError as exc:
                existing = (exc.details or {}).get("map_version_id")
                if not existing:
                    raise
                version_id = uuid.UUID(existing)
        uploaded = maps.get_version(version_id)
        if uploaded is None or uploaded.publication_status is not PublicationStatus.DRAFT:
            raise InvalidStateError(
                "This exact map is already published; create a new draft to re-sync"
            )
        sync = self._reload(sync)
        sync.map_version_id = version_id
        self._update(sync, version_id=str(version_id))
        self._set_stage(sync, "converting")

    def _reload(self, sync: SyncSession) -> SyncSession:
        fresh = self._s.get(SyncSession, sync.id, with_for_update=True, populate_existing=True)
        if fresh is None:
            raise NotFoundError("Sync session disappeared")
        return fresh

    def _version(self, sync: SyncSession) -> MapVersion:
        version = MapRepository(self._s).get_version(uuid.UUID(sync.state["version_id"]))
        if version is None:
            raise InvalidStateError("Map version disappeared")
        self._s.refresh(version)
        return version

    def _stage_converting(self, sync: SyncSession) -> None:
        version = self._version(sync)
        status = version.processing_status
        if status is ProcessingStatus.FAILED:
            raise InvalidStateError("Map processing failed; see the map version's jobs")
        if status is ProcessingStatus.GEOREFERENCED:
            self._set_stage(sync, "georeferencing")
            return
        if status is not ProcessingStatus.CONVERTED:
            return
        grid = Grid.from_dict(sync.state["grid"])
        GeoreferencingService(self._s, self._settings, self._dispatcher).georeference_from_extent(
            version.id,
            ExtentGeoreferenceRequest(
                bbox=(grid.x0, grid.y0, grid.x1, grid.y1), crs=sync.state["crs"]
            ),
            self._ctx(sync),
        )
        sync = self._reload(sync)
        self._set_stage(sync, "georeferencing")

    def _stage_georeferencing(self, sync: SyncSession) -> None:
        version = self._version(sync)
        if version.processing_status is not ProcessingStatus.GEOREFERENCED:
            if JobRepository(self._s).active_for_version(version.id) is None and (
                version.processing_status is ProcessingStatus.CONVERTED
            ):
                raise InvalidStateError("Georeferencing failed; see the map version's jobs")
            return
        job = DigitizationService(self._s, self._dispatcher).start_extraction(
            version.id, PlotExtract(ocr=False, replace_existing=True), self._ctx(sync)
        )
        sync = self._reload(sync)
        self._update(sync, job_id=str(job.id))
        self._set_stage(sync, "extracting")

    def _stage_extracting(self, sync: SyncSession) -> None:
        if self._job_done(sync) is None:
            return
        version = self._version(sync)
        self._start_job(
            sync,
            "labels",
            {
                "raster_key": version.processed_raster_key,
                "geotransform": (version.transformation_params or {}).get("geotransform"),
            },
        )
        self._set_stage(sync, "labelling")

    def _stage_labelling(self, sync: SyncSession) -> None:
        result = self._job_done(sync)
        if result is None:
            return
        task = DigitizationService(self._s).numbering_task(self._version(sync).id)
        # Each printed plot number lies inside its own plot: asking Bhu-Naksha at every
        # label reveals shapes that actually contain more than one plot.
        labels = [[f"L{i}", x, y] for i, (x, y) in enumerate(result["labels"])]
        self._update(
            sync,
            points=[[str(p), x, y] for p, x, y in task.points],
            labels=labels,
            answers={},
        )
        self._set_stage(sync, "numbering")

    # ---- point questions (numbering, probing, verification)
    def _point_requests(
        self, sync: SyncSession, points: list[list[Any]], answered: dict[str, Any], key: int = 0
    ) -> bool:
        """Issue the next "plot at x, y" batch; False when every point is answered."""
        pending = [p for p in points if str(p[key]) not in answered]
        if not pending:
            return False
        self._issue(
            sync,
            [
                {"id": str(p[key]), "kind": "plot_at_xy", "x": p[-2], "y": p[-1]}
                for p in pending[:POINT_BATCH]
            ],
        )
        return True

    def _collect(
        self,
        sync: SyncSession,
        batch: dict[str, Any],
        answers: dict[str, dict[str, Any]],
        field: str,
    ) -> dict[str, Any]:
        got = dict(sync.state.get(field, {}))
        for req in batch["requests"]:
            answer = answers.get(req["id"])
            if answer is not None and answer.get("ok"):
                got[req["id"]] = _kide(answer)
        self._update(sync, **{field: got})
        return got

    # ---- numbering
    def _stage_numbering(self, sync: SyncSession) -> None:
        if self._point_requests(
            sync, sync.state["points"] + sync.state.get("labels", []), sync.state["answers"]
        ):
            return
        answers: dict[str, str | None] = sync.state["answers"]
        version = self._version(sync)
        digitizer = DigitizationService(self._s)
        summary = digitizer.apply_numbering(
            version.id,
            NumberingResult(
                source=f"bhunaksha:{sync.gis_code}",
                results=[(uuid.UUID(pid), answers.get(pid)) for pid, _, _ in sync.state["points"]],
            ),
            self._ctx(sync),
        )
        # Shapes where Bhu-Naksha has no plot (outside the village) are removed.
        removed = 0
        for plot in self._s.scalars(
            select(KhasraPlot).where(
                KhasraPlot.map_version_id == version.id,
                KhasraPlot.khasra_number.like(f"{UNLABELLED_PREFIX}%"),
            )
        ):
            self._s.delete(plot)
            removed += 1
        self._s.flush()
        conflicts = self._label_conflicts(sync, version.id)
        found = set(self._numbers(version.id)) | {
            str(answers[lid]) for lid, _, _ in sync.state.get("labels", []) if answers.get(lid)
        }
        missing = missing_numbers(found)
        self._update(
            sync,
            numbering=summary.model_dump()
            | {"removed_without_plot": removed, "label_conflicts": len(conflicts)},
            conflicts=conflicts,
            missing=missing,
            located={},
            points=[],
            labels=[],
            answers={},
        )
        self._set_stage(sync, "locating")

    def _label_conflicts(self, sync: SyncSession, version_id: uuid.UUID) -> list[list[float]]:
        """Bounding boxes (CRS) of shapes holding a label of a different plot."""
        answers = sync.state["answers"]
        srid = int(sync.state["crs"].split(":")[1])
        boxes: dict[str, list[float]] = {}
        for lid, x, y in sync.state.get("labels", []):
            number = answers.get(lid)
            if not number:
                continue
            row = self._s.execute(
                text(
                    """
                    SELECT k.id, k.khasra_number, ST_XMin(b), ST_YMin(b), ST_XMax(b), ST_YMax(b)
                    FROM (SELECT ST_Transform(ST_SetSRID(ST_MakePoint(:x, :y), :srid), 4326) p) q
                    LEFT JOIN khasra_plots k
                      ON k.map_version_id = :v AND ST_Contains(k.geometry, q.p)
                    LEFT JOIN LATERAL (SELECT ST_Transform(k.geometry, :srid)::box2d b) bb ON true
                    """
                ),
                {"x": x, "y": y, "srid": srid, "v": version_id},
            ).first()
            if row is None or row[0] is None:
                boxes[f"label-{lid}"] = [x - 15, y - 15, x + 15, y + 15]
            elif set(number_parts(number)).isdisjoint(number_parts(row[1])):
                boxes[str(row[0])] = [float(row[2]), float(row[3]), float(row[4]), float(row[5])]
        return list(boxes.values())

    def _numbers(self, version_id: uuid.UUID) -> list[str]:
        return list(
            self._s.scalars(
                select(KhasraPlot.khasra_number).where(KhasraPlot.map_version_id == version_id)
            )
        )

    def _answers_numbering(
        self, sync: SyncSession, batch: dict[str, Any], answers: dict[str, dict[str, Any]]
    ) -> None:
        got = self._collect(sync, batch, answers, "answers")
        self._set_stage(sync, "numbering", len(got) / max(len(sync.state["points"]), 1))

    # ---- locate missing numbers
    def _stage_locating(self, sync: SyncSession) -> None:
        located: dict[str, Any] = sync.state["located"]
        pending = [n for n in sync.state["missing"] if n not in located]
        if pending:
            self._issue(
                sync,
                [{"id": n, "kind": "plot_by_no", "plotno": n} for n in pending[:POINT_BATCH]],
            )
            return
        details = []
        for index, area in enumerate(self._resolution_areas(sync)):
            d = detail_request(tuple(area["focus"]))
            details.append(
                {
                    "index": index,
                    "plot_bbox": area["focus"],
                    "bbox": list(d.bbox),
                    "res": d.res,
                    "width": d.width,
                    "height": d.height,
                }
            )
        self._update(sync, details=details, details_done=[])
        self._set_stage(sync, "details")

    def _answers_locating(
        self, sync: SyncSession, batch: dict[str, Any], answers: dict[str, dict[str, Any]]
    ) -> None:
        located = dict(sync.state["located"])
        for req in batch["requests"]:
            answer = answers.get(req["id"])
            if answer is None or not answer.get("ok"):
                continue
            data = _parse_json(answer.get("text")) or {}
            kide = str(data.get("kide") or "").strip()
            box = [data.get(k) for k in ("minx", "miny", "maxx", "maxy")]
            if kide == req["plotno"] and all(isinstance(v, int | float) for v in box):
                located[req["id"]] = box
            else:
                located[req["id"]] = None  # no such plot (or only as part of a merged one)
        self._update(sync, located=located)
        self._set_stage(sync, "locating", len(located) / max(len(sync.state["missing"]), 1))

    def _resolution_areas(self, sync: SyncSession) -> list[dict[str, Any]]:
        """Areas to resolve region by region: missing plots, shapes with a foreign label,
        and gaps left after the small-gap fill. Overlapping boxes are combined."""
        version = self._version(sync)
        srid = int(sync.state["crs"].split(":")[1])
        boxes = [list(b) for b in sync.state["located"].values() if b is not None]
        boxes += [list(b) for b in sync.state.get("conflicts", [])]
        small = 0
        for hole_wkt, area, *_ in self._s.execute(
            text(_GAPS_SQL), {"v": version.id, "srid": srid}
        ).all():
            if area < SMALL_GAP_M2:
                small += self._absorb(version.id, hole_wkt, None)
        for (b,) in self._s.execute(
            text(_GAP_BOXES_SQL), {"v": version.id, "srid": srid, "min": SMALL_GAP_M2}
        ).all():
            boxes.append([float(v) for v in b.strip("BOX()").replace(",", " ").split()])
        self._update(sync, pre_gaps_filled=small)
        tiles = [t for b in boxes for t in split_box(b)]
        return [{"focus": b} for b in merge_boxes(tiles)]

    # ---- close-ups
    def _stage_details(self, sync: SyncSession) -> None:
        details = sync.state["details"]
        done = set(sync.state["details_done"])
        pending = [d for d in details if str(d["index"]) not in done]
        if pending:
            self._issue(
                sync,
                [
                    {
                        "id": str(d["index"]),
                        "kind": "wms",
                        "bbox": d["bbox"],
                        "width": d["width"],
                        "height": d["height"],
                        "crs": sync.state["crs"],
                    }
                    for d in pending[:TILE_BATCH]
                ],
            )
            return
        if not details:
            self._start_filling(sync)
            return
        self._start_job(
            sync, "regions", {"details": [d for d in details if str(d["index"]) in done]}
        )
        self._set_stage(sync, "analysing")

    def _answers_details(
        self, sync: SyncSession, batch: dict[str, Any], answers: dict[str, dict[str, Any]]
    ) -> None:
        done = list(sync.state["details_done"])
        for req in batch["requests"]:
            if self._store_png(f"sync/{sync.id}/detail/{req['id']}.png", answers.get(req["id"])):
                done.append(req["id"])
            elif answers.get(req["id"]) is not None:
                done.append(f"failed-{req['id']}")
        self._update(sync, details_done=done)
        self._set_stage(sync, "details", len(done) / max(len(sync.state["details"]), 1))

    def _stage_analysing(self, sync: SyncSession) -> None:
        result = self._job_done(sync)
        if result is None:
            return
        probes = [[str(i), d, rid, x, y] for i, (d, rid, x, y) in enumerate(result["probes"])]
        self._update(sync, probes=probes, probe_answers={})
        self._set_stage(sync, "probing")

    def _stage_probing(self, sync: SyncSession) -> None:
        if self._point_requests(sync, sync.state["probes"], sync.state["probe_answers"]):
            return
        answers = sync.state["probe_answers"]
        named: dict[str, dict[str, str]] = {}
        for pid, index, rid, _, _ in sync.state["probes"]:
            if answers.get(pid):
                named.setdefault(str(index), {})[str(rid)] = answers[pid]
        self._start_job(sync, "assemble", {"details": sync.state["details"], "named": named})
        self._set_stage(sync, "assembling")

    def _answers_probing(
        self, sync: SyncSession, batch: dict[str, Any], answers: dict[str, dict[str, Any]]
    ) -> None:
        got = self._collect(sync, batch, answers, "probe_answers")
        self._set_stage(sync, "probing", len(got) / max(len(sync.state["probes"]), 1))

    def _stage_assembling(self, sync: SyncSession) -> None:
        result = self._job_done(sync)
        if result is None:
            return
        added, reshaped = self._apply_pieces(sync, result.get("pieces", []))
        self._update(sync, added=added, reshaped=reshaped, assemble_failed=result.get("failed", []))
        self._start_filling(sync)

    def _apply_pieces(self, sync: SyncSession, pieces: list[list[Any]]) -> tuple[int, int]:
        """Each piece is an area Bhu-Naksha names as plot n: it joins plot n (created if
        needed) and is removed from every other plot."""
        version = self._version(sync)
        to_ll = Transformer.from_crs(sync.state["crs"], "EPSG:4326", always_xy=True)
        added = reshaped = 0
        for number, geom_wkt in pieces:
            try:
                geom = to_multipolygon(shapely_transform(wkt.loads(geom_wkt), to_ll))
            except GeometryError:
                continue
            shape_ = from_shape(geom, srid=API_SRID)
            target: KhasraPlot | None = None
            parts = set(number_parts(number))
            for other in self._s.scalars(
                select(KhasraPlot).where(
                    KhasraPlot.map_version_id == version.id,
                    func.ST_Intersects(KhasraPlot.geometry, shape_),
                )
            ):
                if other.khasra_number == number:
                    continue
                rest = to_shape(other.geometry).difference(geom)
                try:
                    rest_mp = to_multipolygon(rest)
                except GeometryError:
                    rest_mp = None
                if rest_mp is None or geodesic_area_sq_m(rest_mp) < 1.0:
                    self._s.delete(other)
                    continue
                self._set_geometry(other, rest_mp)
                reshaped += 1
            target = self._s.scalars(
                select(KhasraPlot).where(
                    KhasraPlot.map_version_id == version.id, KhasraPlot.khasra_number == number
                )
            ).first()
            if target is None:
                target = next(
                    (
                        p
                        for p in self._s.scalars(
                            select(KhasraPlot).where(KhasraPlot.map_version_id == version.id)
                        )
                        if parts & set(number_parts(p.khasra_number))
                    ),
                    None,
                )
            if target is not None:
                merged = to_shape(target.geometry).union(geom)
                with suppress(GeometryError):
                    self._set_geometry(target, to_multipolygon(merged))
                self._s.flush()
                continue
            plot = KhasraPlot(
                village_id=version.village_map.village_id,
                map_version_id=version.id,
                khasra_number=number,
                khasra_number_normalized=normalize_khasra_number(number),
                geometry=shape_,
                area_sq_m=geodesic_area_sq_m(geom),
                digitization_method=DigitizationMethod.AUTO_EXTRACTED,
                validation_status=PlotValidationStatus.UNVERIFIED,
            )
            plot.attributes.append(
                KhasraAttribute(
                    key="authority_number", value=number, source=f"bhunaksha:{sync.gis_code}"
                )
            )
            self._s.add(plot)
            self._s.flush()
            added += 1
        return added, reshaped

    @staticmethod
    def _set_geometry(plot: KhasraPlot, geom: MultiPolygon) -> None:
        plot.geometry = from_shape(geom, srid=API_SRID)
        plot.area_sq_m = geodesic_area_sq_m(geom)
        plot.validation_status = PlotValidationStatus.UNVERIFIED
        plot.verified_by = None
        plot.verified_at = None

    # ---- gaps between plots
    def _start_filling(self, sync: SyncSession) -> None:
        version = self._version(sync)
        srid = int(sync.state["crs"].split(":")[1])
        rows = self._s.execute(text(_GAPS_SQL), {"v": version.id, "srid": srid}).all()
        small = [r for r in rows if r[1] < SMALL_GAP_M2]
        large = [
            [str(i), r[0], round(float(r[1]), 1), round(r[2], 3), round(r[3], 3)]
            for i, r in enumerate(rows)
            if r[1] >= SMALL_GAP_M2
        ]
        filled = sum(self._absorb(version.id, r[0], None) for r in small)
        self._update(
            sync,
            gaps={"small_filled": filled, "small_m2": round(sum(r[1] for r in small), 1)},
            large_gaps=large,
            gap_answers={},
        )
        self._set_stage(sync, "filling")

    def _absorb(self, version_id: uuid.UUID, hole_wkt: str, number: str | None) -> bool:
        sql = _NEIGHBOUR_SQL if number is None else _NAMED_PLOT_SQL
        pid = self._s.scalar(text(sql), {"v": version_id, "h": hole_wkt, "number": number})
        if pid is None:
            return False
        self._s.execute(text(_ABSORB_SQL), {"pid": pid, "h": hole_wkt})
        return True

    def _stage_filling(self, sync: SyncSession) -> None:
        if self._point_requests(sync, sync.state["large_gaps"], sync.state["gap_answers"]):
            return
        version = self._version(sync)
        answers = sync.state["gap_answers"]
        filled, unassigned = 0, []
        for gid, hole_wkt, area, x, y in sync.state["large_gaps"]:
            number = answers.get(gid)
            if number and self._absorb(version.id, hole_wkt, number):
                filled += 1
            else:
                unassigned.append({"x": x, "y": y, "area_m2": area, "bhunaksha": number})
        self._s.execute(
            text(
                "UPDATE khasra_plots SET area_sq_m = ST_Area(geometry::geography) "
                "WHERE map_version_id = :v"
            ),
            {"v": version.id},
        )
        gaps = dict(sync.state["gaps"]) | {"large_filled": filled, "unassigned": unassigned[:200]}
        self._update(sync, gaps=gaps)
        self._start_verification(sync)

    def _answers_filling(
        self, sync: SyncSession, batch: dict[str, Any], answers: dict[str, dict[str, Any]]
    ) -> None:
        got = self._collect(sync, batch, answers, "gap_answers")
        self._set_stage(sync, "filling", len(got) / max(len(sync.state["large_gaps"]), 1))

    # ---- verification
    def _start_verification(self, sync: SyncSession) -> None:
        version = self._version(sync)
        srid = int(sync.state["crs"].split(":")[1])
        rows = self._s.execute(
            text(
                """
                WITH u AS (SELECT ST_Union(geometry) g FROM khasra_plots
                           WHERE map_version_id = :v),
                     pts AS (SELECT (ST_Dump(ST_GeneratePoints(g, :n, 7))).geom p FROM u)
                SELECT ST_X(ST_Transform(p, :srid)), ST_Y(ST_Transform(p, :srid)),
                       (SELECT khasra_number FROM khasra_plots k
                        WHERE k.map_version_id = :v AND ST_Contains(k.geometry, p) LIMIT 1),
                       (SELECT ST_Distance(ST_Boundary(k.geometry)::geography, p::geography)
                        FROM khasra_plots k
                        WHERE k.map_version_id = :v AND ST_Contains(k.geometry, p) LIMIT 1)
                FROM pts
                """
            ),
            {"v": version.id, "n": VERIFY_POINTS, "srid": srid},
        ).all()
        points = [
            [str(i), r[2], round(float(r[3] or 0), 2), round(float(r[0]), 3), round(float(r[1]), 3)]
            for i, r in enumerate(rows)
        ]
        self._update(sync, verify=points, verify_answers={})
        self._set_stage(sync, "verifying")

    def _stage_verifying(self, sync: SyncSession) -> None:
        if self._point_requests(sync, sync.state["verify"], sync.state["verify_answers"]):
            return
        self._finish(sync)

    def _answers_verifying(
        self, sync: SyncSession, batch: dict[str, Any], answers: dict[str, dict[str, Any]]
    ) -> None:
        got = self._collect(sync, batch, answers, "verify_answers")
        self._set_stage(sync, "verifying", len(got) / max(len(sync.state["verify"]), 1))

    def _finish(self, sync: SyncSession) -> None:
        version = self._version(sync)
        state = sync.state
        answers = state["verify_answers"]
        correct, near_edge, wrong = 0, [], []
        for pid, ours, edge_m, x, y in state["verify"]:
            truth = answers.get(pid)
            if truth is None:
                continue
            if truth == ours:
                correct += 1
            elif edge_m <= 1.5:
                near_edge.append(
                    {"x": x, "y": y, "app": ours, "bhunaksha": truth, "edge_m": edge_m}
                )
            else:
                wrong.append({"x": x, "y": y, "app": ours, "bhunaksha": truth, "edge_m": edge_m})
        checked = correct + len(near_edge) + len(wrong)
        numbers = self._numbers(version.id)
        present = {p for n in numbers for p in number_parts(n)}
        located = state.get("located", {})
        expected = present | {n for n, b in located.items() if b is not None}
        still_missing = sorted((n for n in expected if n not in present), key=lambda n: (len(n), n))
        report = {
            "map_version_id": str(version.id),
            "gis_code": sync.gis_code,
            "plots_in_app": len(numbers),
            "bhunaksha_plot_numbers": len(expected),
            "numbers_mapped": len(expected) - len(still_missing),
            "coverage_pct": round(
                100 * (len(expected) - len(still_missing)) / max(len(expected), 1), 2
            ),
            "still_missing": still_missing,
            "numbering": state.get("numbering"),
            "added_from_closeups": state.get("added", 0),
            "gaps": state.get("gaps"),
            "closeup_failures": state.get("assemble_failed", []),
            "gps_check": {
                "points": checked,
                "correct": correct,
                "within_1_5m_of_boundary": len(near_edge),
                "wrong": len(wrong),
                "accuracy_pct": round(100 * correct / max(checked, 1), 2),
                "accuracy_excluding_edges_pct": round(
                    100 * correct / max(correct + len(wrong), 1), 2
                ),
                "mismatches": (wrong + near_edge)[:100],
            },
            "note": "All plots are drafts: a reviewer must verify them before publication.",
        }
        sync.report = report
        sync.status = SyncStatus.DONE
        self._set_stage(sync, "done")
        sync.message = (
            f"Done: {report['numbers_mapped']} of {report['bhunaksha_plot_numbers']} plot numbers "
            f"mapped ({report['coverage_pct']}%), GPS check {report['gps_check']['accuracy_pct']}%"
        )
        self._audit.record(
            self._ctx(sync),
            "bhunaksha.sync.done",
            "map_version",
            str(version.id),
            after={k: v for k, v in report.items() if k not in {"gps_check", "still_missing"}},
        )


def shapely_transform(geom: BaseGeometry, transformer: Transformer) -> Any:
    import shapely

    def fn(coords: np.ndarray) -> np.ndarray:
        x, y = transformer.transform(coords[:, 0], coords[:, 1])
        return np.column_stack([x, y])

    return shapely.transform(geom, fn)


# ---------------------------------------------------------------- worker steps
SessionScope = Callable[[], AbstractContextManager[Session]]


class SyncJobRunner:
    """Runs the image-heavy steps of a sync in the worker."""

    def __init__(self, scope: SessionScope, storage: ObjectStorage) -> None:
        self._scope = scope
        self._storage = storage

    def run(self, job_id: uuid.UUID, *, redelivered: bool = False) -> JobStatus | None:
        with self._scope() as s:
            job = JobRepository(s).get(job_id, for_update=True)
            runnable = {JobStatus.QUEUED} | ({JobStatus.RUNNING} if redelivered else set())
            if job is None or job.status not in runnable:
                return None
            job.status = JobStatus.RUNNING
            job.started_at = _now()
            params = dict(job.params or {})
        try:
            with tempfile.TemporaryDirectory(prefix="sync-") as tmp:
                result = getattr(self, f"_step_{params['step']}")(params, Path(tmp))
        except (BhunakshaImageError, KeyError, ValueError) as exc:
            self._finish(job_id, JobStatus.FAILED, None, str(exc))
            return JobStatus.FAILED
        except Exception:
            logger.exception("bhunaksha_sync_step_crashed", job_id=str(job_id))
            self._finish(job_id, JobStatus.FAILED, None, "Internal error; see server logs")
            raise
        self._finish(job_id, JobStatus.SUCCEEDED, result, None)
        return JobStatus.SUCCEEDED

    def _finish(
        self, job_id: uuid.UUID, status: JobStatus, result: dict[str, Any] | None, error: str | None
    ) -> None:
        with self._scope() as s:
            job = JobRepository(s).get(job_id, for_update=True)
            if job is None:
                return
            job.status = status
            job.progress = 100
            job.result = result
            job.error_message = error[:2000] if error else None
            job.finished_at = _now()

    def _step_stitch(self, params: dict[str, Any], workdir: Path) -> dict[str, Any]:
        sid = params["sync_id"]
        grid = Grid.from_dict(params["grid"])
        tiles: dict[tuple[int, int], Path] = {}
        for key in params["tiles"]:
            tx, ty = (int(v) for v in key.split("_"))
            path = workdir / f"t{key}.png"
            self._storage.download_to(f"sync/{sid}/tiles/{key}.png", path)
            tiles[(tx, ty)] = path
        mosaic = stitch(tiles, grid, workdir)
        out = workdir / "mosaic.png"
        write_png(mosaic, out, workdir)
        self._storage.put_file(f"sync/{sid}/mosaic.png", out, "image/png")
        return {"width": grid.width, "height": grid.height}

    def _detail(self, sid: str, d: dict[str, Any], workdir: Path) -> tuple[Regions, Detail]:
        from app.spatial.bhunaksha import decode_png

        path = workdir / f"d{d['index']}.png"
        self._storage.download_to(f"sync/{sid}/detail/{d['index']}.png", path)
        detail = Detail(
            bbox=tuple(d["bbox"]), res=float(d["res"]), width=d["width"], height=d["height"]
        )
        rgb = decode_png(path, workdir)
        return detail_regions(rgb, detail, tuple(d["plot_bbox"])), detail

    def _step_regions(self, params: dict[str, Any], workdir: Path) -> dict[str, Any]:
        probes: list[list[Any]] = []
        for d in params["details"]:
            try:
                regions, _ = self._detail(params["sync_id"], d, workdir)
            except BhunakshaImageError:
                continue
            probes.extend([d["index"], rid, x, y] for rid, x, y in regions.probes)
        return {"probes": probes}

    def _step_labels(self, params: dict[str, Any], workdir: Path) -> dict[str, Any]:

        gt = [float(v) for v in params["geotransform"]]
        src, ppm = workdir / "processed.tif", workdir / "processed.ppm"
        self._storage.download_to(params["raster_key"], src)
        GdalTools(timeout_s=600).to_pnm(src, ppm)
        rgb = read_pnm(ppm)
        _, threshold = boundary_mask(rgb, None)
        labels = []
        for rows, cols in word_boxes(text_ink(rgb, threshold)):
            px = (cols.start + cols.stop) / 2
            py = (rows.start + rows.stop) / 2
            labels.append(
                [
                    round(gt[0] + gt[1] * px + gt[2] * py, 3),
                    round(gt[3] + gt[4] * px + gt[5] * py, 3),
                ]
            )
        return {"labels": labels}

    def _step_assemble(self, params: dict[str, Any], workdir: Path) -> dict[str, Any]:
        pieces: list[list[Any]] = []
        failed: list[list[Any]] = []
        named: dict[str, dict[str, str]] = params["named"]
        for d in params["details"]:
            by_number: dict[str, list[int]] = {}
            for rid, number in named.get(str(d["index"]), {}).items():
                by_number.setdefault(number, []).append(int(rid))
            if not by_number:
                failed.append([d["plot_bbox"], "no region named by Bhu-Naksha"])
                continue
            try:
                regions, detail = self._detail(params["sync_id"], d, workdir)
            except BhunakshaImageError as exc:
                failed.append([d["plot_bbox"], str(exc)])
                continue
            for number, ids in by_number.items():
                try:
                    geom = assemble_plot(regions, ids, detail)
                except BhunakshaImageError:
                    continue
                pieces.append([number, geom.wkt])
        return {"pieces": pieces, "failed": failed}
