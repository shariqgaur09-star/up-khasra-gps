"""Background processing against real GDAL, using SYNTHETIC files only."""

import io
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
from sqlalchemy import Connection
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models import MapVersion
from app.models.enums import JobStatus, ProcessingStatus, SourceFormat
from app.models.system import ProcessingJob
from app.services.audit_service import SYSTEM_CONTEXT
from app.services.ingestion.processing import MapProcessingService
from app.services.map_service import MapService, MapSheetInfo
from app.services.storage import LocalStorage
from app.spatial.gdal import GdalTools
from tests import synthetic_files as sf
from tests.conftest import FakeDispatcher

pytestmark = pytest.mark.usefixtures("seeded")


@pytest.fixture
def storage(tmp_path: Path) -> LocalStorage:
    return LocalStorage(tmp_path / "store")


@pytest.fixture
def processor(db: Session, storage: LocalStorage, settings: Settings) -> MapProcessingService:
    conn = db.connection()
    assert isinstance(conn, Connection)

    @contextmanager
    def scope() -> Iterator[Session]:
        # Same connection as the test session, so everything is rolled back afterwards.
        with Session(bind=conn, join_transaction_mode="create_savepoint") as s:
            yield s
            s.commit()

    return MapProcessingService(scope, storage, settings, GdalTools(timeout_s=60))


Uploader = Callable[[Path, str], tuple[uuid.UUID, uuid.UUID]]


@pytest.fixture
def uploaded(db: Session, settings: Settings, storage: LocalStorage) -> Uploader:
    def do(path: Path, filename: str) -> tuple[uuid.UUID, uuid.UUID]:
        version, job = MapService(db, settings, storage, FakeDispatcher()).upload(
            "UP-SRE-DEO-GOPALI",
            filename,
            io.BytesIO(path.read_bytes()),
            MapSheetInfo(title="SYNTHETIC"),
            SYSTEM_CONTEXT,
        )
        return version.id, job.id

    return do


def _reload(
    db: Session, version_id: uuid.UUID, job_id: uuid.UUID
) -> tuple[MapVersion, ProcessingJob]:
    db.expire_all()
    version = db.get(MapVersion, version_id)
    job = db.get(ProcessingJob, job_id)
    assert version is not None and job is not None
    return version, job


@pytest.mark.parametrize(
    ("maker", "name"),
    [(sf.png, "s.png"), (sf.jpeg, "s.jpg"), (sf.pdf, "s.pdf"), (sf.plain_tiff, "s.tif")],
)
def test_unreferenced_raster_is_converted_without_assigning_a_crs(
    db: Session,
    tmp_path: Path,
    storage: LocalStorage,
    processor: MapProcessingService,
    uploaded: Uploader,
    maker: Callable[[Path], Path],
    name: str,
) -> None:
    version_id, job_id = uploaded(maker(tmp_path / name), name)

    assert processor.run(job_id) is JobStatus.SUCCEEDED

    version, job = _reload(db, version_id, job_id)
    assert job.status is JobStatus.SUCCEEDED and job.progress == 100
    assert job.started_at is not None and job.finished_at is not None
    assert version.processing_status is ProcessingStatus.CONVERTED
    assert version.source_crs is None
    meta = version.source_metadata or {}
    assert meta["embedded_crs"] is None
    assert meta["embedded_geotransform"] is None
    assert meta["width"] > 0 and meta["height"] > 0
    assert any("georeferenced" in w for w in meta["warnings"])
    assert version.processed_raster_key and storage.exists(version.processed_raster_key)
    assert version.preview_key and storage.exists(version.preview_key)

    # The processed GeoTIFF must not have acquired a CRS or geotransform either.
    out = tmp_path / "check.tif"
    storage.download_to(version.processed_raster_key, out)
    info = GdalTools().raster_info(str(out), SourceFormat.TIFF)
    assert "coordinateSystem" not in info or not info["coordinateSystem"].get("wkt")
    assert "geoTransform" not in info
    assert info["driverShortName"] == "GTiff"
    assert info["bands"][0].get("overviews"), "overviews should be built"


def test_embedded_crs_is_recorded_as_evidence_not_trusted(
    db: Session, tmp_path: Path, processor: MapProcessingService, uploaded: Uploader
) -> None:
    version_id, job_id = uploaded(sf.geotiff_utm44n(tmp_path / "g.tif"), "g.tif")

    processor.run(job_id)

    version, _ = _reload(db, version_id, job_id)
    meta = version.source_metadata or {}
    assert meta["embedded_crs"]["epsg"] == 32644
    assert meta["embedded_crs"]["name"] == "WGS 84 / UTM zone 44N"
    assert meta["embedded_geotransform"] == [500000.0, 1.0, 0.0, 30.0, 0.0, -1.0]
    assert version.source_crs is None, "embedded CRS requires administrator confirmation"


@pytest.mark.parametrize(
    ("maker", "name"), [(sf.geojson, "p.geojson"), (sf.shapefile_zip, "p.zip")]
)
def test_vector_sources_are_inspected(
    db: Session,
    tmp_path: Path,
    processor: MapProcessingService,
    uploaded: Uploader,
    maker: Callable[[Path], Path],
    name: str,
) -> None:
    version_id, job_id = uploaded(maker(tmp_path / name), name)

    assert processor.run(job_id) is JobStatus.SUCCEEDED

    version, job = _reload(db, version_id, job_id)
    layers = (version.source_metadata or {})["layers"]
    assert len(layers) == 1
    assert layers[0]["feature_count"] == 2
    assert layers[0]["geometry_type"] == "Polygon"
    assert "khasra" in layers[0]["fields"]
    assert layers[0]["embedded_crs"]["epsg"] == 4326
    assert version.processed_raster_key is None
    assert version.source_crs is None
    assert job.result == {"layers": 1, "warnings": []}


def test_shapefile_without_prj_warns(
    db: Session, tmp_path: Path, processor: MapProcessingService, uploaded: Uploader
) -> None:
    version_id, job_id = uploaded(sf.shapefile_zip(tmp_path / "p.zip", with_prj=False), "p.zip")

    processor.run(job_id)

    version, _ = _reload(db, version_id, job_id)
    warnings = (version.source_metadata or {})["warnings"]
    assert any("No .prj" in w for w in warnings)
    assert any("no coordinate reference system" in w for w in warnings)


def test_corrupt_file_fails_job_with_message(
    db: Session, tmp_path: Path, processor: MapProcessingService, uploaded: Uploader
) -> None:
    bad = tmp_path / "bad.png"
    bad.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 100)
    version_id, job_id = uploaded(bad, "bad.png")

    assert processor.run(job_id) is JobStatus.FAILED

    version, job = _reload(db, version_id, job_id)
    assert job.status is JobStatus.FAILED
    assert job.error_message and "gdalinfo failed" in job.error_message
    assert version.processing_status is ProcessingStatus.FAILED


def test_pixel_limit_guard(
    db: Session, tmp_path: Path, settings: Settings, storage: LocalStorage, uploaded: Uploader
) -> None:
    conn = db.connection()

    @contextmanager
    def scope() -> Iterator[Session]:
        with Session(bind=conn, join_transaction_mode="create_savepoint") as s:
            yield s
            s.commit()

    tight = settings.model_copy(update={"max_raster_pixels": 100})
    version_id, job_id = uploaded(sf.png(tmp_path / "a.png"), "a.png")

    MapProcessingService(scope, storage, tight).run(job_id)

    _, job = _reload(db, version_id, job_id)
    assert job.status is JobStatus.FAILED
    assert job.error_message and "above the limit" in job.error_message


def test_job_runs_only_once(
    db: Session, tmp_path: Path, processor: MapProcessingService, uploaded: Uploader
) -> None:
    _, job_id = uploaded(sf.png(tmp_path / "a.png"), "a.png")

    assert processor.run(job_id) is JobStatus.SUCCEEDED
    assert processor.run(job_id) is None  # duplicate delivery is ignored
    assert processor.run(uuid.uuid4()) is None  # unknown job


def test_redelivered_running_job_is_resumed(
    db: Session, tmp_path: Path, processor: MapProcessingService, uploaded: Uploader
) -> None:
    _, job_id = uploaded(sf.png(tmp_path / "a.png"), "a.png")
    job = db.get(ProcessingJob, job_id)
    assert job is not None
    job.status = JobStatus.RUNNING  # worker died mid-task
    db.flush()

    assert processor.run(job_id) is None
    assert processor.run(job_id, redelivered=True) is JobStatus.SUCCEEDED
