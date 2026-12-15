"""Georeferencing API + worker, with SYNTHETIC rasters and SYNTHETIC ground coordinates
(UTM 44N on the equator, in the Indian Ocean — not any real village)."""

import io
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from fastapi.testclient import TestClient
from pyproj import Transformer
from sqlalchemy import Connection, select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models import MapVersion, Village
from app.models.enums import JobStatus, ProcessingStatus, RoleName, SourceFormat
from app.models.system import AuditLog, ProcessingJob
from app.services.audit_service import SYSTEM_CONTEXT
from app.services.ingestion.processing import MapProcessingService
from app.services.map_service import MapService, MapSheetInfo
from app.services.storage import ObjectStorage
from app.spatial.gdal import GdalTools
from tests import synthetic_files as sf
from tests.conftest import FakeDispatcher, UserFactory

pytestmark = pytest.mark.usefixtures("seeded")

GOPALI = "UP-SRE-DEO-GOPALI"
W, H = 64, 48  # synthetic raster size
TRUE_GT = [500_000.0, 2.0, 0.15, 1_000.0, -0.1, -2.1]  # synthetic, rotated/sheared
TO_WGS84 = Transformer.from_crs(32644, 4326, always_xy=True)


def truth(px: float, py: float) -> tuple[float, float]:
    a0, a1, a2, b0, b1, b2 = TRUE_GT
    return a0 + a1 * px + a2 * py, b0 + b1 * px + b2 * py


def gcp(
    px: float,
    py: float,
    *,
    check: bool = False,
    crs: str = "EPSG:32644",
    offset: tuple[float, float] = (0, 0),
    label: str | None = None,
) -> dict[str, Any]:
    x, y = truth(px, py)
    x, y = x + offset[0], y + offset[1]
    if crs == "EPSG:4326":
        x, y = TO_WGS84.transform(x, y)
    return {
        "label": label or f"P{px:g},{py:g}",
        "pixel_x": px,
        "pixel_y": py,
        "ground_x": x,
        "ground_y": y,
        "ground_crs": crs,
        "is_check_point": check,
    }


GOOD_POINTS = [
    gcp(0, 0),
    gcp(W, 0),
    gcp(0, H),
    gcp(W, H, crs="EPSG:4326"),  # mixed ground CRSs
    gcp(W / 2, H / 2, check=True),
]


@pytest.fixture
def operator(auth_headers: UserFactory) -> dict[str, str]:
    return auth_headers(RoleName.GIS_OPERATOR)


@pytest.fixture
def worker(db: Session, storage: ObjectStorage, settings: Settings) -> MapProcessingService:
    conn = db.connection()
    assert isinstance(conn, Connection)

    @contextmanager
    def scope() -> Iterator[Session]:
        with Session(bind=conn, join_transaction_mode="create_savepoint") as s:
            yield s
            s.commit()

    return MapProcessingService(scope, storage, settings, GdalTools(timeout_s=60))


Converted = Callable[..., uuid.UUID]


@pytest.fixture
def converted(
    db: Session,
    settings: Settings,
    storage: ObjectStorage,
    worker: MapProcessingService,
    tmp_path: Path,
) -> Converted:
    """Upload a synthetic raster and run its conversion job; return the map version id."""

    def make(maker: Callable[[Path], Path] = sf.plain_tiff, name: str = "s.tif") -> uuid.UUID:
        path = maker(tmp_path / f"{uuid.uuid4().hex}{Path(name).suffix}")
        version, job = MapService(db, settings, storage, FakeDispatcher()).upload(
            GOPALI,
            name,
            io.BytesIO(path.read_bytes()),
            MapSheetInfo(title="SYNTHETIC"),
            SYSTEM_CONTEXT,
        )
        assert worker.run(job.id) is JobStatus.SUCCEEDED
        return version.id

    return make


def _post_points(
    client: TestClient, map_id: uuid.UUID, headers: dict[str, str], points: list[dict[str, Any]]
) -> Any:
    return client.post(
        f"/api/v1/admin/maps/{map_id}/control-points", json={"points": points}, headers=headers
    )


def _georef(client: TestClient, map_id: uuid.UUID, headers: dict[str, str], **body: Any) -> Any:
    payload = {"target_crs": "EPSG:32644", "method": "affine", **body}
    return client.post(f"/api/v1/admin/maps/{map_id}/georeference", json=payload, headers=headers)


def _version(db: Session, map_id: uuid.UUID) -> MapVersion:
    db.expire_all()
    v = db.get(MapVersion, map_id)
    assert v is not None
    return v


# ------------------------------------------------------------------ control points
def test_replace_and_list_control_points(
    client: TestClient, converted: Converted, operator: dict[str, str], db: Session
) -> None:
    map_id = converted()

    resp = _post_points(client, map_id, operator, GOOD_POINTS)

    assert resp.status_code == 200, resp.text
    listed = client.get(f"/api/v1/admin/maps/{map_id}/control-points", headers=operator).json()
    assert len(listed) == 5
    assert [p["is_check_point"] for p in listed] == [False] * 4 + [True]
    assert all(p["residual_m"] is None for p in listed)
    assert listed[0]["ground_crs"] == "EPSG:32644"
    # Replace, not append.
    assert len(_post_points(client, map_id, operator, GOOD_POINTS[:3]).json()) == 3
    assert db.scalars(select(AuditLog).where(AuditLog.action == "map.control_points.replace")).all()


@pytest.mark.parametrize(
    ("point", "message"),
    [
        ({**GOOD_POINTS[0], "pixel_x": W + 1}, "outside the"),
        ({**GOOD_POINTS[0], "ground_x": 77.6, "ground_y": 29.9}, "area of use"),  # degrees in UTM
        (
            {**GOOD_POINTS[0], "ground_crs": "EPSG:4326", "ground_x": 1.0, "ground_y": 95.0},
            "longitude/latitude",
        ),
    ],
)
def test_invalid_points_rejected(
    client: TestClient,
    converted: Converted,
    operator: dict[str, str],
    point: dict[str, Any],
    message: str,
) -> None:
    resp = _post_points(client, converted(), operator, [point])
    assert resp.status_code == 422
    assert message in str(resp.json()["error"]["details"])


@pytest.mark.parametrize("bad", [{"ground_crs": "4326"}, {"pixel_x": -1}, {"extra": 1}])
def test_point_schema_validation(
    client: TestClient, converted: Converted, operator: dict[str, str], bad: dict[str, Any]
) -> None:
    assert (
        _post_points(client, converted(), operator, [{**GOOD_POINTS[0], **bad}]).status_code == 422
    )


def test_reviewer_can_read_but_not_edit(
    client: TestClient, converted: Converted, auth_headers: UserFactory
) -> None:
    reviewer = auth_headers(RoleName.REVIEWER)
    map_id = converted()
    assert (
        client.get(f"/api/v1/admin/maps/{map_id}/control-points", headers=reviewer).status_code
        == 200
    )
    assert _post_points(client, map_id, reviewer, GOOD_POINTS).status_code == 403
    assert _georef(client, map_id, reviewer, dry_run=True).status_code == 403


def test_preconditions(
    client: TestClient,
    operator: dict[str, str],
    db: Session,
    settings: Settings,
    storage: ObjectStorage,
    tmp_path: Path,
) -> None:
    # Not yet processed raster.
    version, _ = MapService(db, settings, storage, FakeDispatcher()).upload(
        GOPALI,
        "a.png",
        io.BytesIO(sf.png(tmp_path / "a.png").read_bytes()),
        MapSheetInfo(title="SYNTHETIC"),
        SYSTEM_CONTEXT,
    )
    resp = _post_points(client, version.id, operator, GOOD_POINTS)
    assert resp.status_code == 409 and "processed first" in resp.json()["error"]["message"]
    # Vector sources are not georeferenced with GCPs.
    vec, _ = MapService(db, settings, storage, FakeDispatcher()).upload(
        GOPALI,
        "p.geojson",
        io.BytesIO(sf.geojson(tmp_path / "p.geojson").read_bytes()),
        MapSheetInfo(title="SYNTHETIC"),
        SYSTEM_CONTEXT,
    )
    assert _post_points(client, vec.id, operator, GOOD_POINTS).status_code == 409
    assert _post_points(client, uuid.uuid4(), operator, GOOD_POINTS).status_code == 404


# ------------------------------------------------------------------ fitting
def test_dry_run_reports_fit_without_saving(
    client: TestClient,
    converted: Converted,
    operator: dict[str, str],
    db: Session,
    dispatcher: FakeDispatcher,
) -> None:
    map_id = converted()
    _post_points(client, map_id, operator, GOOD_POINTS)

    resp = _georef(client, map_id, operator, dry_run=True)

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["saved"] is False and body["job"] is None
    assert body["acceptable"] is True and body["problems"] == []
    assert body["rmse_m"] == pytest.approx(0, abs=1e-3)
    assert body["checkpoint_rmse_m"] == pytest.approx(0, abs=1e-3)
    assert np.allclose(body["transformation_params"]["geotransform"], TRUE_GT, atol=1e-4)
    assert body["control_point_count"] == 4 and body["check_point_count"] == 1
    assert "do not certify" in body["note"]
    assert any("Fewer than 6" in w for w in body["warnings"])
    assert _version(db, map_id).source_crs is None
    assert dispatcher.dispatched == []


def test_three_points_warns_exact_fit(
    client: TestClient, converted: Converted, operator: dict[str, str]
) -> None:
    map_id = converted()
    _post_points(client, map_id, operator, [gcp(0, 0), gcp(W, 0), gcp(0, H), gcp(W, H, check=True)])
    body = _georef(client, map_id, operator, dry_run=True).json()
    assert any("exact" in w for w in body["warnings"])


def test_save_then_worker_writes_georeferenced_geotiff(
    client: TestClient,
    converted: Converted,
    operator: dict[str, str],
    db: Session,
    dispatcher: FakeDispatcher,
    worker: MapProcessingService,
    storage: ObjectStorage,
    tmp_path: Path,
) -> None:
    map_id = converted()
    _post_points(client, map_id, operator, GOOD_POINTS)

    resp = _georef(client, map_id, operator)

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["saved"] is True
    job_id = uuid.UUID(body["job"]["id"])
    assert dispatcher.dispatched == [job_id]
    version = _version(db, map_id)
    assert version.source_crs == "EPSG:32644"
    assert (
        version.transformation_method is not None
        and version.transformation_method.value == "affine"
    )
    assert version.checkpoint_rmse_m == pytest.approx(0, abs=1e-3)
    assert all(cp.residual_m is not None for cp in version.control_points)
    village = db.scalars(select(Village).where(Village.village_code == GOPALI)).one()
    assert village.onboarding_status.value == "georeferencing"

    assert worker.run(job_id) is JobStatus.SUCCEEDED

    version = _version(db, map_id)
    assert version.processing_status is ProcessingStatus.GEOREFERENCED
    assert version.georeferenced_raster_key and storage.exists(version.georeferenced_raster_key)
    out = tmp_path / "g.tif"
    storage.download_to(version.georeferenced_raster_key, out)
    info = GdalTools().raster_info(str(out), SourceFormat.TIFF)
    assert np.allclose(info["geoTransform"], TRUE_GT, atol=1e-4), (
        "no resampling: exact geotransform"
    )
    assert info["stac"]["proj:epsg"] == 32644
    assert info["size"] == [W, H]
    bbox = (version.transformation_params or {})["output"]["wgs84_bbox"]
    assert 80.9 < bbox[0] < bbox[2] < 81.1  # synthetic location: 81°E on the equator
    job = db.get(ProcessingJob, job_id)
    assert job is not None and job.status is JobStatus.SUCCEEDED


def test_bad_check_point_blocks_saving(
    client: TestClient,
    converted: Converted,
    operator: dict[str, str],
    db: Session,
    dispatcher: FakeDispatcher,
) -> None:
    map_id = converted()
    points = [*GOOD_POINTS[:4], gcp(W / 2, H / 2, check=True, offset=(30, 40))]  # 50 m off
    _post_points(client, map_id, operator, points)

    dry = _georef(client, map_id, operator, dry_run=True).json()
    assert dry["acceptable"] is False
    assert dry["checkpoint_rmse_m"] == pytest.approx(50, rel=1e-3)
    assert any("Check-point RMSE" in p for p in dry["problems"])

    resp = _georef(client, map_id, operator)
    assert resp.status_code == 422
    assert resp.json()["error"]["details"]["acceptable"] is False
    assert _version(db, map_id).source_crs is None
    assert dispatcher.dispatched == []


def test_high_fit_rmse_blocks_saving(
    client: TestClient, converted: Converted, operator: dict[str, str]
) -> None:
    map_id = converted()
    points = [
        gcp(0, 0, offset=(40, 0)),
        gcp(W, 0),
        gcp(0, H),
        gcp(W, H, offset=(0, -40)),
        gcp(W / 2, 0),
        gcp(W / 2, H / 2, check=True),
    ]
    _post_points(client, map_id, operator, points)
    body = _georef(client, map_id, operator, dry_run=True).json()
    assert body["rmse_m"] > 5
    assert any("Control-point RMSE" in p for p in body["problems"])


def test_check_points_are_required(
    client: TestClient, converted: Converted, operator: dict[str, str]
) -> None:
    map_id = converted()
    _post_points(client, map_id, operator, GOOD_POINTS[:4])
    body = _georef(client, map_id, operator, dry_run=True).json()
    assert body["acceptable"] is False
    assert any("check point" in p for p in body["problems"])


@pytest.mark.parametrize(
    ("points", "body", "message"),
    [
        (GOOD_POINTS, {"target_crs": "EPSG:4326"}, "not a projected CRS"),
        (
            [gcp(0, 0), gcp(10, 10), gcp(20, 20), gcp(30, 30), gcp(5, 5, check=True)],
            {},
            "collinear",
        ),
        (GOOD_POINTS[:2], {}, "at least 3"),
    ],
)
def test_unfittable_requests(
    client: TestClient,
    converted: Converted,
    operator: dict[str, str],
    points: list[dict[str, Any]],
    body: dict[str, Any],
    message: str,
) -> None:
    map_id = converted()
    _post_points(client, map_id, operator, points)
    resp = _georef(client, map_id, operator, dry_run=True, **body)
    assert resp.status_code == 422
    assert message in resp.json()["error"]["message"]


def test_target_crs_is_mandatory(
    client: TestClient, converted: Converted, operator: dict[str, str]
) -> None:
    resp = client.post(
        f"/api/v1/admin/maps/{converted()}/georeference",
        json={"method": "affine"},
        headers=operator,
    )
    assert resp.status_code == 422


def test_changing_points_invalidates_saved_georeferencing(
    client: TestClient,
    converted: Converted,
    operator: dict[str, str],
    db: Session,
    worker: MapProcessingService,
    dispatcher: FakeDispatcher,
) -> None:
    map_id = converted()
    _post_points(client, map_id, operator, GOOD_POINTS)
    _georef(client, map_id, operator)
    job_id = dispatcher.dispatched[-1]

    # Points changed before the worker ran: the queued result is stale and must not be applied.
    _post_points(client, map_id, operator, GOOD_POINTS)
    version = _version(db, map_id)
    assert version.source_crs is None and version.transformation_params is None

    worker.run(job_id)
    job = db.get(ProcessingJob, job_id)
    assert job is not None and job.status is JobStatus.CANCELLED
    assert _version(db, map_id).georeferenced_raster_key is None


# ------------------------------------------------------------------ embedded georeferencing
def test_embedded_crs_must_be_confirmed_explicitly(
    client: TestClient,
    converted: Converted,
    operator: dict[str, str],
    worker: MapProcessingService,
    dispatcher: FakeDispatcher,
    db: Session,
) -> None:
    map_id = converted(sf.geotiff_utm44n, "g.tif")  # GT [500000,1,0,30,0,-1] in EPSG:32644
    check = {
        "label": "C",
        "pixel_x": 20,
        "pixel_y": 15,
        "ground_x": 500_020,
        "ground_y": 15,
        "ground_crs": "EPSG:32644",
        "is_check_point": True,
    }
    _post_points(client, map_id, operator, [check])

    wrong = _georef(
        client, map_id, operator, method="embedded", target_crs="EPSG:32643", dry_run=True
    )
    assert wrong.status_code == 422 and "EPSG:32644" in wrong.json()["error"]["message"]

    resp = _georef(client, map_id, operator, method="embedded")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["rmse_m"] is None
    assert body["checkpoint_rmse_m"] == pytest.approx(0, abs=1e-6)
    assert worker.run(dispatcher.dispatched[-1]) is JobStatus.SUCCEEDED
    assert _version(db, map_id).processing_status is ProcessingStatus.GEOREFERENCED


def test_embedded_requires_embedded_georeferencing(
    client: TestClient, converted: Converted, operator: dict[str, str]
) -> None:
    map_id = converted()
    _post_points(client, map_id, operator, GOOD_POINTS)
    resp = _georef(client, map_id, operator, method="embedded", dry_run=True)
    assert resp.status_code == 422
    assert "no embedded georeferencing" in resp.json()["error"]["message"]


# ------------------------------------------------------------------ preview
def test_preview_download(
    client: TestClient, converted: Converted, operator: dict[str, str]
) -> None:
    resp = client.get(f"/api/v1/admin/maps/{converted()}/preview", headers=operator)
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "image/png"
    assert resp.content.startswith(b"\x89PNG")
    assert (
        client.get(f"/api/v1/admin/maps/{uuid.uuid4()}/preview", headers=operator).status_code
        == 404
    )
