"""Spatial schema behaviour against PostGIS, using SYNTHETIC geometry only."""

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from app.models import State, Tehsil, Village
from app.models.enums import OnboardingStatus
from app.models.geography import District
from tests.synthetic_data import (
    SYNTHETIC_POINT_INSIDE,
    SYNTHETIC_POINT_ON_EDGE,
    SYNTHETIC_POINT_OUTSIDE,
    SYNTHETIC_VILLAGE_BOUNDARY_WKT,
    SYNTHETIC_VILLAGE_CODE,
)


def _synthetic_tehsil(db: Session) -> Tehsil:
    state = State(country="Synthetic", code="SYN", name="Synthetic State")
    db.add(state)
    db.flush()
    district = District(state_id=state.id, code="SYN", name="Synthetic District")
    db.add(district)
    db.flush()
    tehsil = Tehsil(district_id=district.id, code="SYN", name="Synthetic Tehsil")
    db.add(tehsil)
    db.flush()
    return tehsil


@pytest.fixture
def synthetic_village(db: Session) -> Village:
    village = Village(
        village_code=SYNTHETIC_VILLAGE_CODE,
        name="Synthetic Village A",
        tehsil_id=_synthetic_tehsil(db).id,
        boundary=SYNTHETIC_VILLAGE_BOUNDARY_WKT,
        boundary_source="synthetic_test_fixture",
    )
    db.add(village)
    db.flush()
    return village


def _covers(db: Session, lng: float, lat: float) -> list[str]:
    # ST_Covers (not ST_Contains) so that points exactly on the boundary match.
    return list(
        db.execute(
            text(
                "SELECT village_code FROM villages "
                "WHERE ST_Covers(boundary, ST_SetSRID(ST_MakePoint(:lng, :lat), 4326))"
            ),
            {"lng": lng, "lat": lat},
        ).scalars()
    )


@pytest.mark.usefixtures("synthetic_village")
@pytest.mark.parametrize(
    ("point", "expected"),
    [
        (SYNTHETIC_POINT_INSIDE, [SYNTHETIC_VILLAGE_CODE]),
        (SYNTHETIC_POINT_ON_EDGE, [SYNTHETIC_VILLAGE_CODE]),
        (SYNTHETIC_POINT_OUTSIDE, []),
    ],
)
def test_st_covers_point_in_village(
    db: Session, point: tuple[float, float], expected: list[str]
) -> None:
    assert _covers(db, *point) == expected


@pytest.mark.usefixtures("synthetic_village")
def test_point_lookup_uses_gist_index(db: Session) -> None:
    db.execute(text("SET LOCAL enable_seqscan = off"))
    plan = "\n".join(
        db.execute(
            text(
                "EXPLAIN SELECT id FROM villages "
                "WHERE ST_Covers(boundary, ST_SetSRID(ST_MakePoint(0.005, 0.005), 4326))"
            )
        ).scalars()
    )
    assert "ix_villages_boundary" in plan


def test_rejects_geometry_in_wrong_srid(db: Session) -> None:
    village = Village(
        village_code="SYNTHETIC-WRONG-SRID",
        name="x",
        tehsil_id=_synthetic_tehsil(db).id,
        boundary="SRID=3857;MULTIPOLYGON(((0 0, 10 0, 10 10, 0 10, 0 0)))",
    )
    db.add(village)
    with pytest.raises(DBAPIError, match="SRID"):
        db.flush()


def test_rejects_non_polygon_boundary(db: Session) -> None:
    village = Village(
        village_code="SYNTHETIC-POINT",
        name="x",
        tehsil_id=_synthetic_tehsil(db).id,
        boundary="SRID=4326;POINT(0 0)",
    )
    db.add(village)
    with pytest.raises(DBAPIError, match=r"(?i)geometry type"):
        db.flush()


def test_onboarding_status_check_constraint(db: Session, synthetic_village: Village) -> None:
    with pytest.raises(IntegrityError, match="onboarding_status"):
        db.execute(
            text("UPDATE villages SET onboarding_status = 'live' WHERE id = :id"),
            {"id": synthetic_village.id},
        )


def test_published_version_must_exist(db: Session, synthetic_village: Village) -> None:
    synthetic_village.current_published_version_id = uuid.uuid4()
    with pytest.raises(IntegrityError, match="current_published_version_id"):
        db.flush()


def test_village_default_status_is_pending_map(db: Session) -> None:
    village = Village(
        village_code="SYNTHETIC-DEFAULTS", name="x", tehsil_id=_synthetic_tehsil(db).id
    )
    db.add(village)
    db.flush()
    db.refresh(village)
    assert village.onboarding_status is OnboardingStatus.PENDING_MAP
    assert village.boundary is None
