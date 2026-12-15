import hashlib
import io
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from httpx2 import Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import MapVersion, Village
from app.models.enums import RoleName
from app.models.system import AuditLog, ProcessingJob
from app.services.storage import ObjectStorage
from tests import synthetic_files as sf
from tests.conftest import FakeDispatcher, UserFactory

pytestmark = pytest.mark.usefixtures("seeded")

GOPALI = "UP-SRE-DEO-GOPALI"
UploadFn = Callable[..., Response]


@pytest.fixture
def operator(auth_headers: UserFactory) -> dict[str, str]:
    return auth_headers(RoleName.GIS_OPERATOR)


@pytest.fixture
def upload(client: TestClient, operator: dict[str, str]) -> UploadFn:
    def do(
        content: bytes,
        filename: str,
        *,
        village_id: str = GOPALI,
        headers: dict[str, str] | None = None,
        **form: Any,
    ) -> Response:
        data = {"village_id": village_id, **form}
        if "title" not in data and "village_map_id" not in data:
            data["title"] = "SYNTHETIC test sheet"
        return client.post(
            "/api/v1/admin/maps/upload",
            data={k: str(v) for k, v in data.items()},
            files={"file": (filename, io.BytesIO(content), "application/octet-stream")},
            headers=headers if headers is not None else operator,
        )

    return do


@pytest.mark.parametrize(
    ("maker", "filename", "fmt", "mime", "job_type"),
    [
        (sf.png, "sheet.png", "png", "image/png", "raster_conversion"),
        (sf.jpeg, "sheet.JPG", "jpeg", "image/jpeg", "raster_conversion"),
        (sf.pdf, "sheet.pdf", "pdf", "application/pdf", "raster_conversion"),
        (sf.plain_tiff, "sheet.tif", "tiff", "image/tiff", "raster_conversion"),
        (sf.geotiff_utm44n, "sheet.tiff", "tiff", "image/tiff", "raster_conversion"),
        (sf.geojson, "plots.geojson", "geojson", "application/geo+json", "vector_inspection"),
        (sf.shapefile_zip, "plots.zip", "shapefile_zip", "application/zip", "vector_inspection"),
    ],
)
def test_upload_each_supported_format(
    upload: UploadFn,
    tmp_path: Path,
    storage: ObjectStorage,
    dispatcher: FakeDispatcher,
    db: Session,
    maker: Callable[[Path], Path],
    filename: str,
    fmt: str,
    mime: str,
    job_type: str,
) -> None:
    content = maker(tmp_path / f"in{Path(filename).suffix.lower()}").read_bytes()

    resp = upload(content, filename)

    assert resp.status_code == 202, resp.text
    body = resp.json()
    mv = body["map_version"]
    assert mv["source_format"] == fmt
    assert mv["original_mime_type"] == mime
    assert mv["original_sha256"] == hashlib.sha256(content).hexdigest()
    assert mv["original_size_bytes"] == len(content)
    assert mv["original_filename"] == filename
    assert mv["version_number"] == 1
    assert mv["processing_status"] == "uploaded"
    assert mv["publication_status"] == "draft"
    assert mv["source_crs"] is None, "a CRS must never be assumed at upload"
    assert body["job"]["status"] == "queued"
    assert body["job"]["job_type"] == job_type
    assert dispatcher.dispatched == [uuid.UUID(body["job"]["id"])]

    version = db.get(MapVersion, uuid.UUID(mv["id"]))
    assert version is not None
    assert storage.exists(version.original_file_key)
    assert version.original_file_key.startswith("villages/up-sre-deo-gopali/maps/")


def test_upload_advances_onboarding_and_is_audited(
    upload: UploadFn, tmp_path: Path, db: Session
) -> None:
    resp = upload(
        sf.png(tmp_path / "a.png").read_bytes(),
        "a.png",
        sheet_reference="Sheet 1",
        source_authority="SYNTHETIC",
    )
    assert resp.status_code == 202

    village = db.scalars(select(Village).where(Village.village_code == GOPALI)).one()
    db.refresh(village)
    assert village.onboarding_status.value == "map_uploaded"
    audit = db.scalars(select(AuditLog).where(AuditLog.action == "map.upload")).one()
    assert audit.entity_id == resp.json()["map_version"]["id"]
    assert audit.after is not None and audit.after["village_code"] == GOPALI


def test_new_version_of_existing_sheet(
    upload: UploadFn, client: TestClient, tmp_path: Path, operator: dict[str, str]
) -> None:
    first = upload(sf.png(tmp_path / "a.png").read_bytes(), "a.png").json()["map_version"]
    second = upload(
        sf.jpeg(tmp_path / "b.jpg").read_bytes(), "b.jpg", village_map_id=first["village_map_id"]
    )

    assert second.status_code == 202, second.text
    assert second.json()["map_version"]["version_number"] == 2
    assert second.json()["map_version"]["village_map_id"] == first["village_map_id"]

    maps = client.get(f"/api/v1/admin/villages/{GOPALI}/maps", headers=operator).json()
    assert len(maps) == 1
    assert maps[0]["title"] == "SYNTHETIC test sheet"
    assert [v["version_number"] for v in maps[0]["versions"]] == [1, 2]


def test_sheet_of_another_village_is_rejected(upload: UploadFn, tmp_path: Path) -> None:
    first = upload(sf.png(tmp_path / "a.png").read_bytes(), "a.png").json()["map_version"]
    resp = upload(
        sf.jpeg(tmp_path / "b.jpg").read_bytes(),
        "b.jpg",
        village_id="UP-SRE-DEO-SAKARPUR-MAFI",
        village_map_id=first["village_map_id"],
    )
    assert resp.status_code == 404


def test_duplicate_file_conflicts(upload: UploadFn, tmp_path: Path) -> None:
    content = sf.png(tmp_path / "a.png").read_bytes()
    first = upload(content, "a.png")
    resp = upload(content, "copy.png")
    assert resp.status_code == 409
    assert resp.json()["error"]["details"]["map_version_id"] == first.json()["map_version"]["id"]


@pytest.mark.parametrize(
    ("content", "filename", "status"),
    [
        (b"hello world", "notes.txt", 415),  # extension not allowed
        (b"hello world", "sheet.png", 415),  # content is not a map format
        (b"%PDF-1.7\n", "sheet.png", 415),  # content/extension mismatch
        (b"<VRTDataset><VRTRasterBand/></VRTDataset>", "sheet.tif", 415),  # VRT disguised as TIFF
        (b"", "sheet.png", 415),  # empty
        (b"\x89PNG\r\n\x1a\n", "noextension", 415),
    ],
)
def test_rejects_invalid_files(
    upload: UploadFn, content: bytes, filename: str, status: int
) -> None:
    resp = upload(content, filename)
    assert resp.status_code == status, resp.text
    assert resp.json()["error"]["code"] == "unsupported_file"


def test_rejects_oversized_file(client: TestClient, upload: UploadFn, settings: Any) -> None:
    client.app.state.settings = settings.model_copy(update={"max_upload_bytes": 1024})  # type: ignore[attr-defined]
    resp = upload(b"%PDF-" + b"0" * 2048, "big.pdf")
    assert resp.status_code == 413
    assert resp.json()["error"]["code"] == "payload_too_large"


def test_body_size_middleware_rejects_huge_content_length(
    client: TestClient, operator: dict[str, str], settings: Any
) -> None:
    resp = client.post(
        "/api/v1/admin/maps/upload",
        content=b"x",
        headers={
            **operator,
            "Content-Length": str(settings.max_upload_bytes * 2),
            "Content-Type": "multipart/form-data; boundary=x",
        },
    )
    assert resp.status_code == 413


def test_new_sheet_requires_title(upload: UploadFn, tmp_path: Path) -> None:
    resp = upload(sf.png(tmp_path / "a.png").read_bytes(), "a.png", title="")
    assert resp.status_code == 422


def test_unknown_village(upload: UploadFn, tmp_path: Path) -> None:
    resp = upload(sf.png(tmp_path / "a.png").read_bytes(), "a.png", village_id="UP-NOPE")
    assert resp.status_code == 404


def test_reviewer_cannot_upload(
    upload: UploadFn, tmp_path: Path, auth_headers: UserFactory
) -> None:
    resp = upload(
        sf.png(tmp_path / "a.png").read_bytes(), "a.png", headers=auth_headers(RoleName.REVIEWER)
    )
    assert resp.status_code == 403


def test_filename_is_sanitised(upload: UploadFn, tmp_path: Path, db: Session) -> None:
    resp = upload(sf.png(tmp_path / "a.png").read_bytes(), "..\\..\\windows\\evil.png")
    assert resp.status_code == 202
    mv = resp.json()["map_version"]
    assert mv["original_filename"] == "evil.png"
    version = db.get(MapVersion, uuid.UUID(mv["id"]))
    assert version is not None and ".." not in version.original_file_key


def test_queue_unavailable_keeps_upload_and_marks_job_failed(
    upload: UploadFn, tmp_path: Path, dispatcher: FakeDispatcher, db: Session
) -> None:
    dispatcher.fail = True
    resp = upload(sf.png(tmp_path / "a.png").read_bytes(), "a.png")

    assert resp.status_code == 503
    details = resp.json()["error"]["details"]
    job = db.get(ProcessingJob, uuid.UUID(details["job_id"]))
    assert job is not None and job.status.value == "failed"
    assert db.get(MapVersion, uuid.UUID(details["map_version_id"])) is not None


def test_reprocess_and_job_status(
    client: TestClient,
    upload: UploadFn,
    tmp_path: Path,
    operator: dict[str, str],
    dispatcher: FakeDispatcher,
    db: Session,
) -> None:
    body = upload(sf.png(tmp_path / "a.png").read_bytes(), "a.png").json()
    map_id, job_id = body["map_version"]["id"], body["job"]["id"]

    # A queued job blocks a second one.
    assert client.post(f"/api/v1/admin/maps/{map_id}/process", headers=operator).status_code == 409

    job = db.get(ProcessingJob, uuid.UUID(job_id))
    assert job is not None
    job.status = job.status.FAILED
    db.flush()
    resp = client.post(f"/api/v1/admin/maps/{map_id}/process", headers=operator)
    assert resp.status_code == 202
    assert len(dispatcher.dispatched) == 2

    status = client.get(f"/api/v1/admin/jobs/{resp.json()['id']}", headers=operator)
    assert status.status_code == 200
    assert status.json()["status"] == "queued"
    assert client.get(f"/api/v1/admin/jobs/{uuid.uuid4()}", headers=operator).status_code == 404
    assert client.get(f"/api/v1/admin/maps/{map_id}", headers=operator).json()["id"] == map_id
    assert client.get(f"/api/v1/admin/maps/{uuid.uuid4()}", headers=operator).status_code == 404
