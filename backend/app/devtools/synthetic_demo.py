"""SYNTHETIC demo village for tests, end-to-end tests and local demos.

Everything here is fabricated test data placed at 81°E on the equator (Indian Ocean)
so it can never be confused with a real village. The village code, name, plot
numbers and source authority all say SYNTHETIC. It is built through the real
pipeline (upload → conversion → control points → georeferencing → digitization →
verification → validation → publication) and refuses to run in production.

Layout (pixel space of a 180 x 140 px raster with 2 m pixels, UTM 44N):

    y=0   +--------+--------+--------+
          | SYN-1  | SYN-2  | SYN-3  |
    y=60  +--+-----+--------+-----+--+
          |6 |   unmapped road    |7 |      (enclosed gap -> "no_plot" inside village)
    y=70  +--+--------+--------+--+--+
          |   SYN-4   |  SYN-5/1    |
    y=140 +-----------+-------------+
         x=0         90           180
"""

import io
import subprocess
import tempfile
import uuid
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from pathlib import Path

from pyproj import Transformer
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models.enums import JobStatus
from app.models.geography import Village
from app.schemas.georeferencing import ControlPointIn, GeoreferenceRequest
from app.schemas.plots import PlotCreate
from app.schemas.seed import AdminUnit, VillageSeed
from app.services.audit_service import SYSTEM_CONTEXT
from app.services.digitization_service import DigitizationService
from app.services.georeferencing_service import GeoreferencingService
from app.services.ingestion.processing import MapProcessingService
from app.services.map_service import MapService, MapSheetInfo
from app.services.publication_service import PublicationService
from app.services.storage import ObjectStorage
from app.services.validation_service import ValidationService
from app.services.village_service import VillageService

DEMO_VILLAGE_CODE = "SYNTHETIC-DEMO-VILLAGE"
GEOTRANSFORM = [500_000.0, 2.0, 0.0, 1_000.0, 0.0, -2.0]  # EPSG:32644
WIDTH, HEIGHT = 180, 140
_TO_LONLAT = Transformer.from_crs(32644, 4326, always_xy=True)

PLOTS: dict[str, tuple[float, float, float, float]] = {
    "SYN-1": (0, 0, 60, 60),
    "SYN-2": (60, 0, 120, 60),
    "SYN-3": (120, 0, 180, 60),
    "SYN-6": (0, 60, 10, 70),
    "SYN-7": (170, 60, 180, 70),
    "SYN-4": (0, 70, 90, 140),
    "SYN-5/1": (90, 70, 180, 140),
}


def lonlat(px: float, py: float) -> tuple[float, float]:
    """Pixel position on the synthetic sheet -> (lon, lat)."""
    x = GEOTRANSFORM[0] + GEOTRANSFORM[1] * px + GEOTRANSFORM[2] * py
    y = GEOTRANSFORM[3] + GEOTRANSFORM[4] * px + GEOTRANSFORM[5] * py
    lon, lat = _TO_LONLAT.transform(x, y)
    return float(lon), float(lat)


def _rect(x0: float, y0: float, x1: float, y1: float) -> dict[str, object]:
    ring = [lonlat(x0, y0), lonlat(x1, y0), lonlat(x1, y1), lonlat(x0, y1), lonlat(x0, y0)]
    return {"type": "Polygon", "coordinates": [[list(p) for p in ring]]}


# Handy sample positions (lon, lat) for tests and demos.
SAMPLE_POINTS = {
    "inside_syn_1": lonlat(30, 30),
    "inside_syn_5_1": lonlat(135, 105),
    "boundary_syn_1_syn_2": lonlat(60, 30),
    "road_inside_village": lonlat(90, 65),
    "outside_village": lonlat(400, 30),
}


class _NoQueue:
    """The demo runs every job synchronously; nothing is sent to Celery."""

    def __init__(self) -> None:
        self.jobs: list[uuid.UUID] = []

    def dispatch(self, job_id: uuid.UUID) -> None:
        self.jobs.append(job_id)


@dataclass
class DemoVillage:
    village_code: str
    map_version_id: uuid.UUID
    plot_ids: dict[str, uuid.UUID] = field(default_factory=dict)


SessionScope = Callable[[], AbstractContextManager[Session]]


def build_demo_village(
    session: Session,
    scope: SessionScope,
    settings: Settings,
    storage: ObjectStorage,
    *,
    burn: int = 120,
) -> DemoVillage:
    if settings.environment == "production":
        raise RuntimeError("The synthetic demo village must never be created in production")

    if session.scalar(select(Village).where(Village.village_code == DEMO_VILLAGE_CODE)) is None:
        unit = AdminUnit(code="SYN", name="Synthetic (test data)")
        VillageService(session).create_from_spec(
            VillageSeed(
                village_code=DEMO_VILLAGE_CODE,
                name="Synthetic Demo Village (TEST DATA)",
                country="Synthetic",
                state=unit,
                district=unit,
                tehsil=unit,
            )
        )

    queue = _NoQueue()
    worker = MapProcessingService(scope, storage, settings)

    def run_last_job() -> None:
        status = worker.run(queue.jobs[-1])
        if status is not JobStatus.SUCCEEDED:
            raise RuntimeError(f"Synthetic demo job {queue.jobs[-1]} ended with {status}")

    with tempfile.TemporaryDirectory() as tmp:
        raster = Path(tmp) / "synthetic.tif"
        gdal_create = [
            "gdal_create", "-of", "GTiff", "-outsize", str(WIDTH), str(HEIGHT), "-bands", "3",
            "-burn", str(burn), "-burn", "200", "-burn", "230", str(raster),
        ]  # fmt: skip
        subprocess.run(gdal_create, check=True, capture_output=True)  # noqa: S603 - fixed args
        version, _ = MapService(session, settings, storage, queue).upload(
            DEMO_VILLAGE_CODE,
            "synthetic-demo-sheet.tif",
            io.BytesIO(raster.read_bytes()),
            MapSheetInfo(title="SYNTHETIC demo sheet", source_authority="SYNTHETIC TEST DATA"),
            SYSTEM_CONTEXT,
        )
    run_last_job()

    def gcp(px: float, py: float, check: bool = False) -> ControlPointIn:
        x = GEOTRANSFORM[0] + GEOTRANSFORM[1] * px
        y = GEOTRANSFORM[3] + GEOTRANSFORM[5] * py
        return ControlPointIn(
            label=f"SYN {px},{py}",
            pixel_x=px,
            pixel_y=py,
            ground_x=x,
            ground_y=y,
            ground_crs="EPSG:32644",
            is_check_point=check,
        )

    geo = GeoreferencingService(session, settings, queue)
    geo.replace_control_points(
        version.id,
        [gcp(0, 0), gcp(WIDTH, 0), gcp(0, HEIGHT), gcp(WIDTH, HEIGHT), gcp(90, 70, True)],
        SYSTEM_CONTEXT,
    )
    geo.georeference(version.id, GeoreferenceRequest(target_crs="EPSG:32644"), SYSTEM_CONTEXT)
    run_last_job()

    digitizer = DigitizationService(session)
    demo = DemoVillage(DEMO_VILLAGE_CODE, version.id)
    for number, rect in PLOTS.items():
        body = PlotCreate(khasra_number=number, geometry=_rect(*rect))
        demo.plot_ids[number] = digitizer.create(version.id, body, SYSTEM_CONTEXT).id
    digitizer.verify(version.id, list(demo.plot_ids.values()), SYSTEM_CONTEXT)
    report = ValidationService(session, settings).validate(version.id, SYSTEM_CONTEXT)
    if report["errors"]:
        raise RuntimeError(f"Synthetic demo failed validation: {report['summary']}")
    PublicationService(session).publish(version.id, acknowledge_warnings=True, ctx=SYSTEM_CONTEXT)
    session.flush()
    return demo
