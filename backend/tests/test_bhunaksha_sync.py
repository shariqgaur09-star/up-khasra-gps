"""Automatic Bhu-Naksha sync against a fake Bhu-Naksha — SYNTHETIC data only.

The fake renders a synthetic cadastral map (UTM 44N, on the equator at 81°E) for any
WMS bounding box and answers "plot at x, y" / "plot by number" from the same layout.
A 1.6 m road strip is lost by the 0.5 m village trace and must be recovered from a
close-up, as happens with narrow plots in real villages.
"""

import base64
import json
import subprocess
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Connection, select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models import KhasraPlot
from app.models.enums import JobStatus, RoleName
from app.schemas.seed import VillageSeed
from app.services.bhunaksha_sync import merge_boxes, missing_numbers, split_box
from app.services.ingestion.processing import MapProcessingService
from app.services.storage import ObjectStorage
from app.services.village_service import VillageService
from app.spatial.gdal import GdalTools
from tests.conftest import FakeDispatcher, UserFactory

pytestmark = pytest.mark.usefixtures("seeded")

VILLAGE = "SYNTHETIC-SYNC-VILLAGE"
GIS = "99900001000001"
OX, OY = 500_000.0, 1_000.0  # map origin (bottom-left), EPSG:32644
XS = [0.0, 60.0, 120.0, 121.6, 180.0, 240.0, 300.0]  # 120-121.6 m: road strip
YS = [0.0, 50.0, 100.0, 150.0, 200.0]
STRIP = "21"
LINE_M = 0.6


def _cell(x: float, y: float) -> str | None:
    """Plot number at a map coordinate (row-major from the top-left, strip = 21)."""
    lx, ly = x - OX, y - OY
    if not (XS[0] <= lx <= XS[-1] and YS[0] <= ly <= YS[-1]):
        return None
    if XS[2] <= lx <= XS[3]:
        return STRIP
    cols = [i for i in range(len(XS) - 1) if i != 2]
    col = next(i for i in cols if XS[i] <= lx <= XS[i + 1])
    row = next(j for j in range(len(YS) - 1) if YS[-j - 2] <= ly <= YS[-j - 1])
    return str(row * len(cols) + cols.index(col) + 1)


def _bbox(number: str) -> list[float] | None:
    if number == STRIP:
        return [OX + XS[2], OY + YS[0], OX + XS[3], OY + YS[-1]]
    cols = [i for i in range(len(XS) - 1) if i != 2]
    n = int(number) - 1
    if not 0 <= n < len(cols) * (len(YS) - 1):
        return None
    row, c = divmod(n, len(cols))
    col = cols[c]
    return [OX + XS[col], OY + YS[-row - 2], OX + XS[col + 1], OY + YS[-row - 1]]


def _render(bbox: list[float], width: int, height: int, tmp: Path) -> str:
    x0, y0, x1, y1 = bbox
    rx, ry = (x1 - x0) / width, (y1 - y0) / height
    xs = x0 + (np.arange(width) + 0.5) * rx - OX
    ys = y1 - (np.arange(height) + 0.5) * ry - OY
    gx, gy = np.meshgrid(xs, ys)
    inside = (gx >= XS[0]) & (gx <= XS[-1]) & (gy >= YS[0]) & (gy <= YS[-1])
    half = max(LINE_M / 2, rx / 2)
    line = np.zeros_like(inside)
    for x in XS:
        line |= np.abs(gx - x) <= half
    in_strip = (gx > XS[2] + half) & (gx < XS[3] - half)
    for y in YS:
        internal = y not in (YS[0], YS[-1])  # the village boundary closes the strip
        line |= (np.abs(gy - y) <= half) & ~(in_strip & internal)
    line &= (gx >= XS[0] - half) & (gx <= XS[-1] + half)
    line &= (gy >= YS[0] - half) & (gy <= YS[-1] + half)
    img = np.full((height, width, 3), 255, dtype=np.uint8)
    img[inside] = (255, 228, 181)
    img[line] = (0, 0, 0)
    ppm, png = tmp / "r.ppm", tmp / "r.png"
    ppm.write_bytes(f"P6\n{width} {height}\n255\n".encode() + img.tobytes())
    subprocess.run(["gdal_translate", "-q", "-of", "PNG", str(ppm), str(png)], check=True)  # noqa: S603, S607
    return base64.b64encode(png.read_bytes()).decode()


def _answer(req: dict[str, Any], tmp: Path) -> dict[str, Any]:
    kind = req["kind"]
    if kind == "extent":
        assert req["gis_levels"] == "999,00001,000001"
        body = {
            "xmin": OX,
            "ymin": OY,
            "xmax": OX + XS[-1],
            "ymax": OY + YS[-1],
            "crs": "EPSG:32644",
            "gisCode": GIS,
        }
        return {"id": req["id"], "ok": True, "text": json.dumps(body)}
    if kind == "wms":
        return {
            "id": req["id"],
            "ok": True,
            "png": _render(req["bbox"], req["width"], req["height"], tmp),
        }
    if kind == "plot_at_xy":
        n = _cell(req["x"], req["y"])
        return {"id": req["id"], "ok": True, "text": json.dumps({"kide": n}) if n else ""}
    if kind == "plot_by_no":
        b = _bbox(req["plotno"])
        text = (
            json.dumps(
                dict(zip(["minx", "miny", "maxx", "maxy"], b, strict=True))
                | {"kide": req["plotno"]}
            )
            if b
            else ""
        )
        return {"id": req["id"], "ok": True, "text": text}
    raise AssertionError(kind)


@pytest.fixture
def worker(db: Session, storage: ObjectStorage, settings: Settings) -> MapProcessingService:
    conn = db.connection()
    assert isinstance(conn, Connection)

    @contextmanager
    def scope() -> Iterator[Session]:
        with Session(bind=conn, join_transaction_mode="create_savepoint") as s:
            yield s
            s.commit()

    return MapProcessingService(scope, storage, settings, GdalTools(timeout_s=120))


@pytest.fixture
def village(db: Session) -> str:
    VillageService(db).create_from_spec(
        VillageSeed(
            village_code=VILLAGE,
            name="Synthetic Sync Village",
            country="Synthetic",
            state={"code": "SYN", "name": "Synthetic State"},
            district={"code": "SYN", "name": "Synthetic District"},
            tehsil={"code": "SYN", "name": "Synthetic Tehsil"},
        )
    )
    return VILLAGE


def test_missing_numbers_handles_merged_plot_numbers() -> None:
    assert missing_numbers({"1", "2", "5@7", "UNLABELLED-0001"}, tail=2) == [
        "3",
        "4",
        "6",
        "8",
        "9",
    ]
    assert missing_numbers(set()) == []


def test_merge_boxes_combines_only_compact_overlaps() -> None:
    merged = merge_boxes([[0, 0, 10, 10], [5, 5, 15, 15], [100, 100, 110, 110]])
    assert sorted(merged) == [[0, 0, 15, 15], [100, 100, 110, 110]]
    # A long thin box crossing a small one is not swallowed into a huge box.
    assert len(merge_boxes([[0, 0, 1000, 2], [500, -50, 510, 50]])) == 2
    # Never merged beyond one sharp close-up.
    assert len(merge_boxes([[0, 0, 200, 200], [150, 0, 350, 200]], max_span=280)) == 2


def test_split_box_keeps_closeups_small() -> None:
    tiles = split_box([0, 0, 1000, 100], max_span=280)
    assert len(tiles) == 4 and all(t[2] - t[0] <= 280 for t in tiles)
    assert split_box([0, 0, 50, 50]) == [[0, 0, 50, 50]]


def test_relay_cors_only_for_bhunaksha(client: TestClient) -> None:
    path = "/api/v1/relay/" + "x" * 32 + "/next"
    ok = client.options(path, headers={"Origin": "https://upbhunaksha.gov.in"})
    assert ok.status_code == 204
    assert ok.headers["access-control-allow-private-network"] == "true"
    assert client.options(path, headers={"Origin": "https://evil.example"}).status_code == 403
    assert client.get(path).status_code == 404


def test_full_sync_maps_every_plot(
    client: TestClient,
    db: Session,
    village: str,
    worker: MapProcessingService,
    dispatcher: FakeDispatcher,
    auth_headers: UserFactory,
    tmp_path: Path,
) -> None:
    op = auth_headers(RoleName.GIS_OPERATOR)
    bad = client.post(
        f"/api/v1/admin/villages/{village}/bhunaksha-sync", json={"gis_code": "123"}, headers=op
    )
    assert bad.status_code == 422
    created = client.post(
        f"/api/v1/admin/villages/{village}/bhunaksha-sync", json={"gis_code": GIS}, headers=op
    )
    assert created.status_code == 200, created.text
    relay = created.json()["relay_url_path"]
    sync_id = created.json()["sync_id"]

    ran: set[uuid.UUID] = set()
    view: dict[str, Any] = {}
    for _ in range(400):
        view = client.get(f"{relay}/next").json()
        if view["status"] != "active":
            break
        for job_id in [j for j in dispatcher.dispatched if j not in ran]:
            ran.add(job_id)
            assert worker.run(job_id) is JobStatus.SUCCEEDED
        if view["batch"]:
            results = [_answer(r, tmp_path) for r in view["batch"]["requests"]]
            client.post(
                f"{relay}/results", json={"batch_id": view["batch"]["id"], "results": results}
            )
    assert view["status"] == "done", view

    report = client.get(f"/api/v1/admin/bhunaksha-sync/{sync_id}", headers=op).json()["report"]
    assert report["bhunaksha_plot_numbers"] == 21  # 20 cells + the road strip
    assert report["still_missing"] == [], report["closeup_failures"]
    assert report["coverage_pct"] == 100.0
    assert report["added_from_closeups"] == 1  # the strip, recovered from a close-up
    assert report["gps_check"]["wrong"] == 0
    assert report["gaps"]["unassigned"] == []
    assert report["gps_check"]["accuracy_pct"] >= 98

    version_id = uuid.UUID(report["map_version_id"])
    plots = db.scalars(select(KhasraPlot).where(KhasraPlot.map_version_id == version_id)).all()
    numbers = sorted(p.khasra_number for p in plots)
    assert numbers == sorted(str(i) for i in range(1, 22))
    strip = next(p for p in plots if p.khasra_number == STRIP)
    assert 200 < (strip.area_sq_m or 0) < 450  # 1.6 m x 200 m = 320 m²
    assert {p.validation_status.value for p in plots} == {"unverified"}
