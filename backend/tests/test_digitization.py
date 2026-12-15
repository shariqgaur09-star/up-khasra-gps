"""Digitization, validation, publication and rollback — SYNTHETIC data only.

Uses a synthetic village and synthetic maps located at 81°E on the equator
(Indian Ocean), never Gopali, Sakarpur Mafi or any real village.
"""

import io
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pyproj import Transformer
from sqlalchemy import Connection, select, text
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models import KhasraPlot, MapVersion, Village
from app.models.enums import JobStatus, RoleName
from app.models.system import AuditLog
from app.schemas.georeferencing import ControlPointIn, GeoreferenceRequest
from app.schemas.seed import VillageSeed
from app.services.audit_service import SYSTEM_CONTEXT
from app.services.georeferencing_service import GeoreferencingService
from app.services.ingestion.processing import MapProcessingService
from app.services.map_service import MapService, MapSheetInfo
from app.services.storage import ObjectStorage
from app.services.village_service import VillageService
from app.spatial.gdal import GdalTools
from app.spatial.geometry import normalize_khasra_number
from tests import synthetic_files as sf
from tests.conftest import FakeDispatcher, UserFactory

pytestmark = pytest.mark.usefixtures("seeded")

VILLAGE = "SYNTHETIC-DIGITIZATION-VILLAGE"
GT = [500_000.0, 2.0, 0.0, 1_000.0, 0.0, -2.0]  # synthetic: 2 m pixels, UTM 44N, equator
TO_LONLAT = Transformer.from_crs(32644, 4326, always_xy=True)
W, H = 64, 48


def px_rect(x0: float, y0: float, x1: float, y1: float) -> dict[str, Any]:
    """GeoJSON polygon (EPSG:4326) for a pixel-space rectangle of the synthetic map."""

    def ll(px: float, py: float) -> list[float]:
        x = GT[0] + GT[1] * px + GT[2] * py
        y = GT[3] + GT[4] * px + GT[5] * py
        lon, lat = TO_LONLAT.transform(x, y)
        return [lon, lat]

    ring = [ll(x0, y0), ll(x1, y0), ll(x1, y1), ll(x0, y1), ll(x0, y0)]
    return {"type": "Polygon", "coordinates": [ring]}


@pytest.fixture
def users(auth_headers: UserFactory) -> dict[str, dict[str, str]]:
    return {
        "operator": auth_headers(RoleName.GIS_OPERATOR),
        "reviewer": auth_headers(RoleName.REVIEWER),
        "admin": auth_headers(RoleName.ADMIN),
    }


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


@pytest.fixture
def village(db: Session) -> str:
    VillageService(db).create_from_spec(
        VillageSeed(
            village_code=VILLAGE,
            name="Synthetic Digitization Village",
            country="Synthetic",
            state={"code": "SYN", "name": "Synthetic State"},
            district={"code": "SYN", "name": "Synthetic District"},
            tehsil={"code": "SYN", "name": "Synthetic Tehsil"},
        )
    )
    return VILLAGE


Factory = Callable[[], uuid.UUID]


@pytest.fixture
def raster_version(
    db: Session,
    settings: Settings,
    storage: ObjectStorage,
    worker: MapProcessingService,
    tmp_path: Path,
    village: str,
) -> Factory:
    """A georeferenced synthetic raster map version."""

    counter = iter(range(1, 200))

    def make() -> uuid.UUID:
        # Distinct pixel values so repeated uploads are not rejected as duplicates.
        path = sf.plain_tiff(tmp_path / f"{uuid.uuid4().hex}.tif", W, H, burn=next(counter))
        dispatcher = FakeDispatcher()
        version, job = MapService(db, settings, storage, dispatcher).upload(
            village,
            "scan.tif",
            io.BytesIO(path.read_bytes()),
            MapSheetInfo(title="SYNTHETIC"),
            SYSTEM_CONTEXT,
        )
        assert worker.run(job.id) is JobStatus.SUCCEEDED

        def pt(px: float, py: float, check: bool = False) -> ControlPointIn:
            return ControlPointIn(
                pixel_x=px,
                pixel_y=py,
                ground_x=GT[0] + GT[1] * px,
                ground_y=GT[3] + GT[5] * py,
                ground_crs="EPSG:32644",
                is_check_point=check,
            )

        geo = GeoreferencingService(db, settings, dispatcher)
        geo.replace_control_points(
            version.id, [pt(0, 0), pt(W, 0), pt(0, H), pt(W, H), pt(32, 24, True)], SYSTEM_CONTEXT
        )
        geo.georeference(version.id, GeoreferenceRequest(target_crs="EPSG:32644"), SYSTEM_CONTEXT)
        assert worker.run(dispatcher.dispatched[-1]) is JobStatus.SUCCEEDED
        return version.id

    return make


@pytest.fixture
def vector_version(
    db: Session,
    settings: Settings,
    storage: ObjectStorage,
    worker: MapProcessingService,
    tmp_path: Path,
    village: str,
) -> uuid.UUID:
    path = sf.geojson(tmp_path / "plots.geojson")
    version, job = MapService(db, settings, storage, FakeDispatcher()).upload(
        village,
        "plots.geojson",
        io.BytesIO(path.read_bytes()),
        MapSheetInfo(title="SYNTHETIC"),
        SYSTEM_CONTEXT,
    )
    assert worker.run(job.id) is JobStatus.SUCCEEDED
    return version.id


def _create(
    client: TestClient,
    map_id: uuid.UUID,
    headers: dict[str, str],
    number: str,
    geometry: dict[str, Any],
    **kw: Any,
) -> Any:
    return client.post(
        f"/api/v1/admin/maps/{map_id}/plots",
        json={"khasra_number": number, "geometry": geometry, **kw},
        headers=headers,
    )


def _plot_ids(client: TestClient, map_id: uuid.UUID, headers: dict[str, str]) -> list[str]:
    return [
        f["id"]
        for f in client.get(f"/api/v1/admin/maps/{map_id}/plots", headers=headers).json()[
            "features"
        ]
    ]


def _validate(client: TestClient, map_id: uuid.UUID, headers: dict[str, str]) -> dict[str, Any]:
    resp = client.post(f"/api/v1/admin/maps/{map_id}/validate", headers=headers)
    assert resp.status_code == 200, resp.text
    report: dict[str, Any] = resp.json()
    return report


def _codes(issues: list[dict[str, Any]]) -> set[str]:
    return {i["code"] for i in issues}


# ------------------------------------------------------------------ helpers
@pytest.mark.parametrize(
    ("raw", "key"), [("१२३/४", "123/4"), (" 12 / 3 ", "12/3"), ("12A", "12a"), ("1  2", "1 2")]
)
def test_khasra_number_normalisation(raw: str, key: str) -> None:
    assert normalize_khasra_number(raw) == key


# ------------------------------------------------------------------ manual digitization
def test_manual_digitization_requires_georeferencing(
    client: TestClient,
    users: dict[str, dict[str, str]],
    db: Session,
    settings: Settings,
    storage: ObjectStorage,
    tmp_path: Path,
    village: str,
) -> None:
    version, _ = MapService(db, settings, storage, FakeDispatcher()).upload(
        village,
        "a.tif",
        io.BytesIO(sf.plain_tiff(tmp_path / "a.tif").read_bytes()),
        MapSheetInfo(title="SYNTHETIC"),
        SYSTEM_CONTEXT,
    )
    resp = _create(client, version.id, users["operator"], "1", px_rect(0, 0, 10, 10))
    assert resp.status_code == 409 and "Georeference" in resp.json()["error"]["message"]


def test_create_update_delete_plot(
    client: TestClient, raster_version: Factory, users: dict[str, dict[str, str]], db: Session
) -> None:
    map_id = raster_version()
    op = users["operator"]

    resp = _create(client, map_id, op, " 12 /3 ", px_rect(0, 0, 10, 10))

    assert resp.status_code == 201, resp.text
    feature = resp.json()
    props = feature["properties"]
    assert props["khasra_number"] == "12 /3"
    assert props["area_sq_m"] == pytest.approx(400, rel=1e-3)  # 20 m x 20 m
    assert props["validation_status"] == "unverified"
    assert props["digitization_method"] == "manual"
    village = db.scalars(select(Village).where(Village.village_code == VILLAGE)).one()
    db.refresh(village)
    assert village.onboarding_status.value == "digitizing"

    plot_id = feature["id"]
    upd = client.patch(f"/api/v1/admin/plots/{plot_id}", json={"khasra_number": "13"}, headers=op)
    assert upd.status_code == 200 and upd.json()["properties"]["khasra_number"] == "13"
    assert client.delete(f"/api/v1/admin/plots/{plot_id}", headers=op).status_code == 204
    assert _plot_ids(client, map_id, op) == []
    actions = set(db.scalars(select(AuditLog.action).where(AuditLog.entity_id == plot_id)))
    assert actions == {"plot.create", "plot.update", "plot.delete"}


BOWTIE = {
    "type": "Polygon",
    "coordinates": [
        [[81.0, 0.0081], [81.0002, 0.0089], [81.0002, 0.0081], [81.0, 0.0089], [81.0, 0.0081]]
    ],
}


def test_invalid_geometry_rejected_unless_repair_requested(
    client: TestClient, raster_version: Factory, users: dict[str, dict[str, str]], db: Session
) -> None:
    map_id = raster_version()
    resp = _create(client, map_id, users["operator"], "1", BOWTIE)
    assert resp.status_code == 422
    assert "Self-intersection" in resp.json()["error"]["message"]

    repaired = _create(client, map_id, users["operator"], "1", BOWTIE, auto_repair=True)
    assert repaired.status_code == 201
    audit = db.scalars(select(AuditLog).where(AuditLog.action == "plot.create")).one()
    assert audit.after is not None and "Self-intersection" in audit.after["geometry_repaired"]


@pytest.mark.parametrize(
    "geometry",
    [
        {"type": "Point", "coordinates": [81, 0]},
        {
            "type": "Polygon",
            "coordinates": [[[500000, 1000], [500010, 1000], [500010, 990], [500000, 1000]]],
        },  # metres, not degrees
        {"type": "Polygon", "coordinates": "bad"},
    ],
)
def test_bad_geometries(
    client: TestClient,
    raster_version: Factory,
    users: dict[str, dict[str, str]],
    geometry: dict[str, Any],
) -> None:
    assert _create(client, raster_version(), users["operator"], "1", geometry).status_code == 422


def test_split_and_merge(
    client: TestClient, raster_version: Factory, users: dict[str, dict[str, str]]
) -> None:
    map_id = raster_version()
    op = users["operator"]
    plot_id = _create(client, map_id, op, "7", px_rect(0, 0, 20, 10)).json()["id"]
    ring = px_rect(10, -1, 10, 11)["coordinates"][0]
    cut = [ring[0], ring[2]]  # vertical line at pixel x = 10

    split = client.post(
        f"/api/v1/admin/plots/{plot_id}/split",
        json={"line": {"type": "LineString", "coordinates": cut}},
        headers=op,
    )

    assert split.status_code == 200, split.text
    parts = split.json()["created"]
    assert len(parts) == 2 and split.json()["deleted"] == [plot_id]
    assert {p["properties"]["khasra_number"] for p in parts} == {"7"}
    assert sum(p["properties"]["area_sq_m"] for p in parts) == pytest.approx(800, rel=1e-3)

    miss = client.post(
        f"/api/v1/admin/plots/{parts[0]['id']}/split",
        json={"line": {"type": "LineString", "coordinates": [[0, 0], [0.0001, 0]]}},
        headers=op,
    )
    assert miss.status_code == 422

    merged = client.post(
        f"/api/v1/admin/maps/{map_id}/plots/merge",
        json={"plot_ids": [p["id"] for p in parts], "khasra_number": "7"},
        headers=op,
    )
    assert merged.status_code == 200, merged.text
    assert merged.json()["created"][0]["properties"]["area_sq_m"] == pytest.approx(800, rel=1e-3)

    far = _create(client, map_id, op, "8", px_rect(40, 30, 50, 40)).json()["id"]
    apart = client.post(
        f"/api/v1/admin/maps/{map_id}/plots/merge",
        json={"plot_ids": [merged.json()["created"][0]["id"], far], "khasra_number": "9"},
        headers=op,
    )
    assert apart.status_code == 422 and "adjacent" in apart.json()["error"]["message"]


def test_verification_roles_and_four_eyes(
    client: TestClient,
    raster_version: Factory,
    users: dict[str, dict[str, str]],
    auth_headers: UserFactory,
) -> None:
    map_id = raster_version()
    plot_id = _create(client, map_id, users["admin"], "1", px_rect(0, 0, 10, 10)).json()["id"]
    path = f"/api/v1/admin/maps/{map_id}/plots/verify"

    assert (
        client.post(path, json={"plot_ids": [plot_id]}, headers=users["operator"]).status_code
        == 403
    )
    own = client.post(path, json={"plot_ids": [plot_id]}, headers=users["admin"])
    assert own.status_code == 403 and "digitized it" in own.json()["error"]["message"]
    ok = client.post(path, json={"plot_ids": [plot_id]}, headers=users["reviewer"])
    assert ok.status_code == 200 and ok.json() == {"verified": 1}

    feature = client.get(f"/api/v1/admin/maps/{map_id}/plots", headers=users["reviewer"]).json()[
        "features"
    ][0]
    assert feature["properties"]["validation_status"] == "verified"
    # Any edit removes the verification.
    client.patch(
        f"/api/v1/admin/plots/{plot_id}", json={"khasra_number": "1A"}, headers=users["operator"]
    )
    feature = client.get(f"/api/v1/admin/maps/{map_id}/plots", headers=users["reviewer"]).json()[
        "features"
    ][0]
    assert feature["properties"]["validation_status"] == "unverified"


def test_georeferencing_locked_once_plots_exist(
    client: TestClient, raster_version: Factory, users: dict[str, dict[str, str]]
) -> None:
    map_id = raster_version()
    _create(client, map_id, users["operator"], "1", px_rect(0, 0, 10, 10))
    resp = client.post(
        f"/api/v1/admin/maps/{map_id}/control-points",
        json={"points": []},
        headers=users["operator"],
    )
    assert resp.status_code == 409 and "delete them" in resp.json()["error"]["message"]


# ------------------------------------------------------------------ import
def test_import_vector_plots(
    client: TestClient,
    vector_version: uuid.UUID,
    users: dict[str, dict[str, str]],
    dispatcher: FakeDispatcher,
    worker: MapProcessingService,
    db: Session,
) -> None:
    path = f"/api/v1/admin/maps/{vector_version}/digitization"
    op = users["operator"]
    assert (
        client.post(
            path, json={"khasra_field": "nope", "source_crs": "EPSG:4326"}, headers=op
        ).status_code
        == 422
    )
    unconfirmed = client.post(path, json={"khasra_field": "khasra"}, headers=op)
    assert unconfirmed.status_code == 422 and "Confirm" in unconfirmed.json()["error"]["message"]
    assert (
        client.post(
            path, json={"khasra_field": "khasra", "source_crs": "EPSG:32644"}, headers=op
        ).status_code
        == 422
    )

    resp = client.post(path, json={"khasra_field": "khasra", "source_crs": "EPSG:4326"}, headers=op)

    assert resp.status_code == 202, resp.text
    job_id = uuid.UUID(resp.json()["id"])
    assert worker.run(job_id) is JobStatus.SUCCEEDED
    features = client.get(f"/api/v1/admin/maps/{vector_version}/plots", headers=op).json()[
        "features"
    ]
    assert sorted(f["properties"]["khasra_number"] for f in features) == ["SYN-1", "SYN-2"]
    assert {f["properties"]["digitization_method"] for f in features} == {"imported"}
    assert {f["properties"]["validation_status"] for f in features} == {"unverified"}
    db.expire_all()
    version = db.get(MapVersion, vector_version)
    assert version is not None and version.source_crs == "EPSG:4326"
    assert version.processing_status.value == "digitized"

    again = client.post(
        path, json={"khasra_field": "khasra", "source_crs": "EPSG:4326"}, headers=op
    )
    assert again.status_code == 409


def test_import_rejected_for_raster(
    client: TestClient, raster_version: Factory, users: dict[str, dict[str, str]]
) -> None:
    resp = client.post(
        f"/api/v1/admin/maps/{raster_version()}/digitization",
        json={"khasra_field": "k", "source_crs": "EPSG:4326"},
        headers=users["operator"],
    )
    assert resp.status_code == 409


def test_automatic_extraction_creates_unlabelled_draft_plots(
    client: TestClient,
    db: Session,
    settings: Settings,
    storage: ObjectStorage,
    worker: MapProcessingService,
    tmp_path: Path,
    village: str,
    users: dict[str, dict[str, str]],
) -> None:
    dispatcher = FakeDispatcher()
    png = sf.plot_grid_png(tmp_path / "grid.png")
    version, job = MapService(db, settings, storage, dispatcher).upload(
        village,
        "grid.png",
        io.BytesIO(png.read_bytes()),
        MapSheetInfo(title="SYNTHETIC"),
        SYSTEM_CONTEXT,
    )
    assert worker.run(job.id) is JobStatus.SUCCEEDED
    op = users["operator"]
    path = f"/api/v1/admin/maps/{version.id}/plots/extract"
    assert client.post(path, json={}, headers=op).status_code == 409  # not georeferenced

    geo = GeoreferencingService(db, settings, dispatcher)
    pts = [(0, 0, False), (150, 0, False), (0, 84, False), (150, 84, False), (75, 42, True)]
    geo.replace_control_points(
        version.id,
        [
            ControlPointIn(
                pixel_x=x,
                pixel_y=y,
                ground_x=GT[0] + GT[1] * x,
                ground_y=GT[3] + GT[5] * y,
                ground_crs="EPSG:32644",
                is_check_point=check,
            )
            for x, y, check in pts
        ],
        SYSTEM_CONTEXT,
    )
    geo.georeference(version.id, GeoreferenceRequest(target_crs="EPSG:32644"), SYSTEM_CONTEXT)
    assert worker.run(dispatcher.dispatched[-1]) is JobStatus.SUCCEEDED

    resp = client.post(path, json={"ocr": False}, headers=op)
    assert resp.status_code == 202, resp.text
    assert worker.run(uuid.UUID(resp.json()["id"])) is JobStatus.SUCCEEDED

    features = client.get(f"/api/v1/admin/maps/{version.id}/plots", headers=op).json()["features"]
    assert len(features) == 6
    assert {f["properties"]["digitization_method"] for f in features} == {"auto_extracted"}
    assert sorted(f["properties"]["khasra_number"] for f in features)[0] == "UNLABELLED-0001"
    # 30-px cells at 2 m/px = 3600 m² each (boundary pixels shared between neighbours).
    areas = [f["properties"]["area_sq_m"] for f in features]
    assert all(3000 < a < 4300 for a in areas), areas

    task = client.get(f"/api/v1/admin/maps/{version.id}/plots/numbering-task", headers=op)
    assert task.status_code == 200 and task.json()["crs"] == "EPSG:32644"
    points = task.json()["points"]
    assert len(points) == 6 and all(500_000 < x < 500_308 for _, x, _ in points)
    # Points 0 and 1 belong to the same authority plot: their pieces are merged.
    results = [[pid, f"SYN-{max(i, 1)}"] for i, (pid, _, _) in enumerate(points[:5])]
    results.append([points[5][0], None])
    results.append([str(uuid.uuid4()), "SYN-X"])
    applied = client.post(
        f"/api/v1/admin/maps/{version.id}/plots/numbering",
        json={"source": "synthetic-authority", "results": results},
        headers=op,
    )
    assert applied.json() == {
        "numbered": 5,
        "not_found": 1,
        "unknown_plots": 1,
        "merged_pieces": 1,
        "duplicate_numbers": 0,
        "distinct_numbers": 4,
    }
    numbers = sorted(
        f["properties"]["khasra_number"]
        for f in client.get(f"/api/v1/admin/maps/{version.id}/plots", headers=op).json()["features"]
    )
    assert numbers[:4] == [f"SYN-{i}" for i in range(1, 5)] and numbers[4].startswith("UNLABELLED-")
    assert len(numbers) == 5

    report = _validate(client, version.id, op)
    assert "unlabelled_plot" in _codes(report["errors"])
    assert "overlap" not in _codes(report["errors"])
    assert client.post(path, json={"ocr": False}, headers=op).status_code == 409


def test_georeference_from_known_extent(
    client: TestClient,
    db: Session,
    settings: Settings,
    storage: ObjectStorage,
    worker: MapProcessingService,
    tmp_path: Path,
    village: str,
    users: dict[str, dict[str, str]],
    dispatcher: FakeDispatcher,
) -> None:
    png = sf.plot_grid_png(tmp_path / "grid.png")
    version, job = MapService(db, settings, storage, FakeDispatcher()).upload(
        village,
        "grid.png",
        io.BytesIO(png.read_bytes()),
        MapSheetInfo(title="SYNTHETIC"),
        SYSTEM_CONTEXT,
    )
    assert worker.run(job.id) is JobStatus.SUCCEEDED
    path = f"/api/v1/admin/maps/{version.id}/georeference/extent"
    op = users["operator"]
    bad = client.post(path, json={"bbox": [5, 5, 1, 1], "crs": "EPSG:32644"}, headers=op)
    assert bad.status_code == 422
    # 154x84 px image at 2 m/px.
    bbox = [500_000.0, 1_000.0 - 168, 500_308.0, 1_000.0]
    resp = client.post(path, json={"bbox": bbox, "crs": "EPSG:32644"}, headers=op)

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["saved"] and body["acceptable"] and body["checkpoint_rmse_m"] < 1e-6
    assert worker.run(dispatcher.dispatched[-1]) is JobStatus.SUCCEEDED
    db.expire_all()
    v = db.get(MapVersion, version.id)
    assert v is not None and v.processing_status.value == "georeferenced"
    gt = (v.transformation_params or {})["geotransform"]
    assert [round(x, 6) for x in gt] == [500_000.0, 2.0, 0.0, 1_000.0, 0.0, -2.0]


# ------------------------------------------------------------------ validation
def test_validation_finds_problems(
    client: TestClient, raster_version: Factory, users: dict[str, dict[str, str]], db: Session
) -> None:
    map_id = raster_version()
    op = users["operator"]
    _create(client, map_id, op, "1", px_rect(0, 0, 10, 10))
    _create(
        client, map_id, op, "१", px_rect(8, 0, 18, 10)
    )  # duplicate number (Devanagari 1) and 4x10 px overlap
    _create(client, map_id, op, "3", px_rect(30, 30, 40, 40))
    # ring of 4 plots around an uncovered 2x2 px hole -> gap warning
    _create(client, map_id, op, "4", px_rect(50, 0, 56, 2))
    _create(client, map_id, op, "5", px_rect(50, 4, 56, 6))
    _create(client, map_id, op, "6", px_rect(50, 2, 52, 4))
    _create(client, map_id, op, "7", px_rect(54, 2, 56, 4))
    _create(client, map_id, op, "8", px_rect(60, 40, 70, 50))  # beyond the 64x48 map

    report = _validate(client, map_id, op)

    errors, warnings = _codes(report["errors"]), _codes(report["warnings"])
    assert {
        "duplicate_khasra_number",
        "overlap",
        "unverified_plots",
        "outside_map_extent",
    } <= errors
    assert {"gap", "no_village_boundary"} <= warnings
    overlap = next(i for i in report["errors"] if i["code"] == "overlap")
    assert overlap["area_sq_m"] == pytest.approx(80, rel=1e-2)  # 2x10 px at 2 m/px = 4 m x 20 m
    gap = next(i for i in report["warnings"] if i["code"] == "gap")
    assert gap["area_sq_m"] == pytest.approx(16, rel=1e-2)
    assert report["plot_count"] == 8
    db.expire_all()
    version = db.get(MapVersion, map_id)
    assert version is not None and version.validation_status.value == "invalid"


def test_validation_reports_invalid_imported_geometry(
    client: TestClient, raster_version: Factory, users: dict[str, dict[str, str]], db: Session
) -> None:
    map_id = raster_version()
    plot_id = _create(client, map_id, users["operator"], "1", px_rect(0, 0, 10, 10)).json()["id"]
    # Simulate an invalid geometry stored by an import (imports never repair).
    db.execute(
        text("UPDATE khasra_plots SET geometry = ST_GeomFromText(:w, 4326) WHERE id = :id"),
        {
            "w": "MULTIPOLYGON(((81 0.0081,81.0002 0.0089,81.0002 0.0081,81 0.0089,81 0.0081)))",
            "id": plot_id,
        },
    )
    report = _validate(client, map_id, users["operator"])
    invalid = next(i for i in report["errors"] if i["code"] == "invalid_geometry")
    assert "Self-intersection" in invalid["message"]


# ------------------------------------------------------------------ publication
def _ready(
    client: TestClient,
    map_id: uuid.UUID,
    users: dict[str, dict[str, str]],
    numbers: tuple[str, ...] = ("1", "2"),
) -> None:
    for i, n in enumerate(numbers):
        _create(client, map_id, users["operator"], n, px_rect(i * 10, 0, i * 10 + 10, 10))
    client.post(
        f"/api/v1/admin/maps/{map_id}/plots/verify",
        json={"plot_ids": _plot_ids(client, map_id, users["reviewer"])},
        headers=users["reviewer"],
    )


def test_publish_and_rollback(
    client: TestClient, raster_version: Factory, users: dict[str, dict[str, str]], db: Session
) -> None:
    admin = users["admin"]
    v1 = raster_version()
    _ready(client, v1, users)
    publish = f"/api/v1/admin/maps/{v1}/publish"

    assert client.post(publish, json={}, headers=admin).status_code == 409  # not validated
    report = _validate(client, v1, admin)
    assert report["errors"] == [] and _codes(report["warnings"]) == {"no_village_boundary"}
    assert client.post(publish, json={}, headers=users["operator"]).status_code == 403
    needs_ack = client.post(publish, json={}, headers=admin)
    assert needs_ack.status_code == 422

    resp = client.post(publish, json={"acknowledge_warnings": True}, headers=admin)

    assert resp.status_code == 200, resp.text
    assert resp.json()["publication_status"] == "published"
    public = client.get(f"/api/v1/villages/{VILLAGE}").json()
    assert public["has_published_map"] is True
    assert public["boundary_available"] is True
    assert public["onboarding_status"] == "published"
    assert public["published_map_version"]["map_version_id"] == str(v1)
    db.expire_all()
    village = db.scalars(select(Village).where(Village.village_code == VILLAGE)).one()
    assert village.boundary_source == f"derived_from_plots:{v1}"
    boundary_area = db.execute(
        text("SELECT ST_Area(boundary::geography) FROM villages WHERE id = :id"), {"id": village.id}
    ).scalar_one()
    assert boundary_area == pytest.approx(800, rel=1e-3)

    # Published versions are immutable.
    plot_id = _plot_ids(client, v1, admin)[0]
    assert (
        client.patch(
            f"/api/v1/admin/plots/{plot_id}", json={"khasra_number": "x"}, headers=users["operator"]
        ).status_code
        == 409
    )

    # A second version supersedes the first.
    v2 = raster_version()
    _ready(client, v2, users, numbers=("1", "2", "3"))
    _validate(client, v2, admin)
    second = client.post(
        f"/api/v1/admin/maps/{v2}/publish", json={"acknowledge_warnings": True}, headers=admin
    )
    assert second.status_code == 200, second.text
    db.expire_all()
    assert db.get(MapVersion, v1).publication_status.value == "superseded"  # type: ignore[union-attr]
    boundary_area = db.execute(
        text("SELECT ST_Area(boundary::geography) FROM villages WHERE id = :id"), {"id": village.id}
    ).scalar_one()
    assert boundary_area == pytest.approx(1200, rel=1e-3)
    v2_report = db.get(MapVersion, v2).validation_report  # type: ignore[union-attr]
    assert v2_report is not None and _codes(v2_report["warnings"]) == {"derived_village_boundary"}

    rollback = f"/api/v1/admin/villages/{VILLAGE}/rollback"
    assert (
        client.post(rollback, json={"map_version_id": str(v2)}, headers=admin).status_code == 409
    )  # already current
    back = client.post(rollback, json={"map_version_id": str(v1)}, headers=admin)
    assert back.status_code == 200, back.text
    assert client.get(f"/api/v1/villages/{VILLAGE}").json()["published_map_version"][
        "map_version_id"
    ] == str(v1)
    db.expire_all()
    assert db.get(MapVersion, v2).publication_status.value == "superseded"  # type: ignore[union-attr]
    assert set(
        db.scalars(
            select(AuditLog.action).where(AuditLog.action.in_(["map.publish", "map.rollback"]))
        )
    ) == {"map.publish", "map.rollback"}


def test_publish_blocked_by_errors_and_stale_validation(
    client: TestClient, raster_version: Factory, users: dict[str, dict[str, str]]
) -> None:
    admin = users["admin"]
    map_id = raster_version()
    _create(client, map_id, users["operator"], "1", px_rect(0, 0, 10, 10))
    _validate(client, map_id, admin)  # unverified -> invalid
    blocked = client.post(
        f"/api/v1/admin/maps/{map_id}/publish", json={"acknowledge_warnings": True}, headers=admin
    )
    assert blocked.status_code == 409 and "errors" in blocked.json()["error"]["message"]

    client.post(
        f"/api/v1/admin/maps/{map_id}/plots/verify",
        json={"plot_ids": _plot_ids(client, map_id, admin)},
        headers=users["reviewer"],
    )
    _validate(client, map_id, admin)
    _create(client, map_id, users["operator"], "2", px_rect(10, 0, 20, 10))  # edit after validation
    stale = client.post(
        f"/api/v1/admin/maps/{map_id}/publish", json={"acknowledge_warnings": True}, headers=admin
    )
    assert stale.status_code == 409 and "Validate" in stale.json()["error"]["message"]


def test_only_published_plots_belong_to_lookup_version(
    db: Session, client: TestClient, raster_version: Factory, users: dict[str, dict[str, str]]
) -> None:
    """The village points at exactly one published version; drafts are never current."""
    map_id = raster_version()
    _ready(client, map_id, users)
    village = db.scalars(select(Village).where(Village.village_code == VILLAGE)).one()
    db.refresh(village)
    assert village.current_published_version_id is None
    assert (
        db.scalar(select(KhasraPlot.id).where(KhasraPlot.map_version_id == map_id).limit(1))
        is not None
    )
