"""GPS lookup and public map APIs against the SYNTHETIC demo village (81°E, equator)."""

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Connection, text
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.devtools.synthetic_demo import (
    DEMO_VILLAGE_CODE,
    PLOTS,
    SAMPLE_POINTS,
    DemoVillage,
    build_demo_village,
    lonlat,
)
from app.services.storage import ObjectStorage

pytestmark = pytest.mark.usefixtures("seeded")


@pytest.fixture
def demo(db: Session, settings: Settings, storage: ObjectStorage) -> DemoVillage:
    conn = db.connection()
    assert isinstance(conn, Connection)

    @contextmanager
    def scope() -> Iterator[Session]:
        with Session(bind=conn, join_transaction_mode="create_savepoint") as s:
            yield s
            s.commit()

    return build_demo_village(db, scope, settings, storage)


def _lookup(
    client: TestClient,
    point: tuple[float, float],
    accuracy: float,
    path: str = "/api/v1/khasra/lookup",
) -> dict[str, Any]:
    lon, lat = point
    resp = client.get(path, params={"lat": lat, "lng": lon, "accuracy": accuracy})
    assert resp.status_code == 200, resp.text
    assert resp.headers["Cache-Control"] == "no-store"
    body: dict[str, Any] = resp.json()
    return body


def _numbers(candidates: list[dict[str, Any]]) -> list[str]:
    return [c["khasra_number"] for c in candidates]


# ------------------------------------------------------------------ lookup statuses
def test_unique_match(client: TestClient, demo: DemoVillage) -> None:
    body = _lookup(client, SAMPLE_POINTS["inside_syn_1"], 3)

    assert body["status"] == "match"
    assert body["plot"]["khasra_number"] == "SYN-1"
    assert body["plot"]["plot_id"] == str(demo.plot_ids["SYN-1"])
    assert body["plot"]["area_sq_m"] == pytest.approx(120 * 120, rel=1e-3)
    assert body["village"]["village_id"] == DEMO_VILLAGE_CODE
    assert body["gps"]["accuracy_class"] == "high"
    assert body["map_version"]["map_version_id"] == str(demo.map_version_id)
    assert body["map_accuracy"]["checkpoint_rmse_m"] == pytest.approx(0, abs=1e-3)
    assert body["map_accuracy"]["official_record_verified"] is False
    assert "legal ownership" in body["disclaimer"]


def test_caution_accuracy_still_matches_when_unambiguous(
    client: TestClient, demo: DemoVillage
) -> None:
    body = _lookup(client, SAMPLE_POINTS["inside_syn_1"], 15)  # nearest other plot is 60 m away
    assert body["status"] == "match"
    assert body["gps"]["accuracy_class"] == "caution"
    assert "confirm on the map" in body["message"]


def test_nearby_plot_within_accuracy_is_not_a_definitive_match(
    client: TestClient, demo: DemoVillage
) -> None:
    body = _lookup(client, lonlat(55, 30), 15)  # 10 m from SYN-2
    assert body["status"] == "multiple_candidates"
    assert body["plot"] is None
    assert _numbers(body["candidates"])[:2] == ["SYN-1", "SYN-2"]
    assert [c["contains_point"] for c in body["candidates"][:2]] == [True, False]
    assert body["candidates"][1]["distance_m"] == pytest.approx(10, abs=0.1)


def test_point_on_shared_boundary(client: TestClient, demo: DemoVillage) -> None:
    body = _lookup(client, SAMPLE_POINTS["boundary_syn_1_syn_2"], 3)
    assert body["status"] == "multiple_candidates"
    assert sorted(_numbers(body["candidates"])) == ["SYN-1", "SYN-2"]
    assert all(c["contains_point"] for c in body["candidates"])
    assert "shared plot boundary" in body["message"]


def test_improve_accuracy_band(client: TestClient, demo: DemoVillage) -> None:
    body = _lookup(client, SAMPLE_POINTS["inside_syn_1"], 35)
    assert body["status"] == "improve_accuracy"
    assert body["plot"] is None
    assert body["candidates"][0]["khasra_number"] == "SYN-1"


def test_accuracy_too_low(client: TestClient, demo: DemoVillage) -> None:
    body = _lookup(client, SAMPLE_POINTS["inside_syn_1"], 80)
    assert body["status"] == "accuracy_too_low"
    assert body["plot"] is None and body["candidates"] == []
    assert body["village"]["village_id"] == DEMO_VILLAGE_CODE


def test_road_inside_village_has_no_plot(client: TestClient, demo: DemoVillage) -> None:
    body = _lookup(client, SAMPLE_POINTS["road_inside_village"], 3)
    assert body["status"] == "no_plot"
    assert body["village"]["village_id"] == DEMO_VILLAGE_CODE
    assert body["plot"] is None


def test_outside_coverage(client: TestClient, demo: DemoVillage) -> None:
    body = _lookup(client, SAMPLE_POINTS["outside_village"], 5)
    assert body["status"] == "outside_coverage"
    assert body["village"] is None and body["candidates"] == []


def test_unpublished_villages_are_never_matched(client: TestClient) -> None:
    # The seeded real villages have no boundary or published map.
    body = _lookup(client, (77.6, 29.9), 5)
    assert body["status"] == "outside_coverage"


def test_overlapping_village_boundaries(client: TestClient, demo: DemoVillage, db: Session) -> None:
    # A second SYNTHETIC village whose boundary overlaps the demo village.
    db.execute(
        text(
            "INSERT INTO villages (village_code, tehsil_id, name, boundary, boundary_source, "
            "onboarding_status, is_active, current_published_version_id) "
            "SELECT 'SYNTHETIC-OVERLAP-VILLAGE', tehsil_id, 'Synthetic Overlap', boundary, "
            "'synthetic_test', 'published', true, current_published_version_id "
            "FROM villages WHERE village_code = :c"
        ),
        {"c": DEMO_VILLAGE_CODE},
    )
    body = _lookup(client, SAMPLE_POINTS["inside_syn_1"], 3)
    assert body["status"] == "ambiguous_village"
    assert body["plot"] is None
    assert {v["village_id"] for v in body["village_candidates"]} == {
        DEMO_VILLAGE_CODE,
        "SYNTHETIC-OVERLAP-VILLAGE",
    }


def test_inactive_village_is_excluded(client: TestClient, demo: DemoVillage, db: Session) -> None:
    db.execute(
        text("UPDATE villages SET is_active = false WHERE village_code = :c"),
        {"c": DEMO_VILLAGE_CODE},
    )
    assert _lookup(client, SAMPLE_POINTS["inside_syn_1"], 3)["status"] == "outside_coverage"
    assert client.get(f"/api/v1/khasra/{demo.plot_ids['SYN-1']}").status_code == 404


@pytest.mark.parametrize(
    "params",
    [
        {"lat": 91, "lng": 81, "accuracy": 5},
        {"lat": 0, "lng": 181, "accuracy": 5},
        {"lat": 0, "lng": 81, "accuracy": 0},
        {"lat": 0, "lng": 81},
        {"lat": "x", "lng": 81, "accuracy": 5},
    ],
)
def test_lookup_input_validation(client: TestClient, params: dict[str, Any]) -> None:
    assert client.get("/api/v1/khasra/lookup", params=params).status_code == 422


# ------------------------------------------------------------------ village detection
@pytest.mark.parametrize(
    ("point", "accuracy", "status"),
    [
        ("inside_syn_5_1", 5, "found"),
        ("road_inside_village", 5, "found"),
        ("outside_village", 5, "not_found"),
        ("inside_syn_1", 500, "accuracy_too_low"),
    ],
)
def test_detect_village(
    client: TestClient, demo: DemoVillage, point: str, accuracy: float, status: str
) -> None:
    body = _lookup(client, SAMPLE_POINTS[point], accuracy, "/api/v1/villages/detect")
    assert body["status"] == status
    if status == "found":
        assert body["village"]["village_id"] == DEMO_VILLAGE_CODE


# ------------------------------------------------------------------ public map data
def test_village_plots_geojson_with_etag(client: TestClient, demo: DemoVillage) -> None:
    resp = client.get(f"/api/v1/villages/{DEMO_VILLAGE_CODE}/plots")

    assert resp.status_code == 200
    body = resp.json()
    assert body["type"] == "FeatureCollection"
    assert body["map_version_id"] == str(demo.map_version_id)
    assert sorted(f["properties"]["khasra_number"] for f in body["features"]) == sorted(PLOTS)
    assert all(len(f["properties"]["label_point"]) == 2 for f in body["features"])
    etag = resp.headers["ETag"]
    assert etag == f'"{demo.map_version_id}"'
    again = client.get(
        f"/api/v1/villages/{DEMO_VILLAGE_CODE}/plots", headers={"If-None-Match": etag}
    )
    assert again.status_code == 304


def test_village_plots_bbox(client: TestClient, demo: DemoVillage) -> None:
    w, n = lonlat(0, 0)
    e, s = lonlat(50, 50)
    resp = client.get(
        f"/api/v1/villages/{DEMO_VILLAGE_CODE}/plots", params={"bbox": f"{w},{s},{e},{n}"}
    )
    assert [f["properties"]["khasra_number"] for f in resp.json()["features"]] == ["SYN-1"]
    assert (
        client.get(
            f"/api/v1/villages/{DEMO_VILLAGE_CODE}/plots", params={"bbox": "1,2,3"}
        ).status_code
        == 422
    )
    assert (
        client.get(
            f"/api/v1/villages/{DEMO_VILLAGE_CODE}/plots", params={"bbox": "5,0,1,1"}
        ).status_code
        == 422
    )


def test_unpublished_village_has_no_public_map(client: TestClient) -> None:
    for path in ["plots", "map", "map/image"]:
        resp = client.get(f"/api/v1/villages/UP-SRE-DEO-GOPALI/{path}")
        assert resp.status_code == 404
        assert "no published map" in resp.json()["error"]["message"]


def test_village_map_metadata_and_image(client: TestClient, demo: DemoVillage) -> None:
    resp = client.get(f"/api/v1/villages/{DEMO_VILLAGE_CODE}/map")

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["source_crs"] == "EPSG:32644"
    west, south, east, north = body["bbox"]
    assert west == pytest.approx(lonlat(0, 0)[0]) and north == pytest.approx(lonlat(0, 0)[1])
    assert east == pytest.approx(lonlat(180, 140)[0]) and south == pytest.approx(
        lonlat(180, 140)[1]
    )
    corners = body["image"]["coordinates"]
    for actual, (px, py) in zip(corners, [(0, 0), (180, 0), (180, 140), (0, 140)], strict=True):
        assert actual == pytest.approx(list(lonlat(px, py)), abs=1e-7)
    assert "OpenStreetMap" in body["attribution"]

    image = client.get(body["image"]["url"])
    assert image.status_code == 200
    assert image.content.startswith(b"\x89PNG")
    assert int(image.headers["content-length"]) == len(image.content) > 100
    assert image.headers["etag"] == f'"{demo.map_version_id}"'
    again = client.get(body["image"]["url"], headers={"If-None-Match": image.headers["etag"]})
    assert again.status_code == 304


# ------------------------------------------------------------------ plot detail & search
def test_plot_detail_with_neighbours(client: TestClient, demo: DemoVillage) -> None:
    resp = client.get(f"/api/v1/khasra/{demo.plot_ids['SYN-1']}")

    assert resp.status_code == 200
    body = resp.json()
    assert body["khasra_number"] == "SYN-1"
    assert body["village"]["village_id"] == DEMO_VILLAGE_CODE
    assert sorted(n["khasra_number"] for n in body["neighbours"]) == ["SYN-2", "SYN-6"]
    assert body["geometry"]["type"] == "MultiPolygon"
    assert body["label_point"] == pytest.approx(list(lonlat(30, 30)), abs=1e-6)
    assert client.get(f"/api/v1/khasra/{uuid.uuid4()}").status_code == 404


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("SYN-1", [("SYN-1", "exact")]),
        ("syn-5", [("SYN-5/1", "prefix")]),
        ("syn-5 / 1", [("SYN-5/1", "exact")]),
        ("%", []),
        ("ZZZ", []),
    ],
)
def test_search(
    client: TestClient, demo: DemoVillage, query: str, expected: list[tuple[str, str]]
) -> None:
    resp = client.get(
        "/api/v1/khasra/search", params={"village_id": DEMO_VILLAGE_CODE, "number": query}
    )
    assert resp.status_code == 200
    assert [(i["khasra_number"], i["match"]) for i in resp.json()["items"]] == expected


def test_search_requires_published_village(client: TestClient) -> None:
    resp = client.get(
        "/api/v1/khasra/search", params={"village_id": "UP-SRE-DEO-GOPALI", "number": "1"}
    )
    assert resp.status_code == 404
