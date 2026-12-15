import json
from pathlib import Path

import pytest
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import District, Role, State, Tehsil, Village
from app.models.enums import OnboardingStatus, RoleName
from app.services.seed_service import SeedService, load_seed_file

APP_DIR = Path(__file__).resolve().parents[1] / "app"
SEEDED_CODES = {"UP-SRE-DEO-GOPALI", "UP-SRE-DEO-SAKARPUR-MAFI"}


def test_initial_villages_are_seeded_as_pending_without_geometry(db: Session) -> None:
    report = SeedService(db).apply(load_seed_file())

    assert set(report.villages_created) == SEEDED_CODES
    villages = {v.village_code: v for v in db.scalars(select(Village))}
    assert set(villages) == SEEDED_CODES
    for v in villages.values():
        assert v.onboarding_status is OnboardingStatus.PENDING_MAP
        assert v.boundary is None, "seed must never invent village boundaries"
        assert v.current_published_version_id is None
        assert v.lgd_code is None
        assert v.is_active is True
        assert v.tehsil.name == "Deoband"
        assert v.tehsil.district.name == "Saharanpur"
        assert v.tehsil.district.state.name == "Uttar Pradesh"
        assert v.tehsil.district.state.country == "India"
    assert villages["UP-SRE-DEO-GOPALI"].name == "Gopali"
    assert villages["UP-SRE-DEO-SAKARPUR-MAFI"].name == "Sakarpur Mafi"

    # Shared hierarchy is created once.
    assert db.scalar(select(func.count()).select_from(State)) == 1
    assert db.scalar(select(func.count()).select_from(District)) == 1
    assert db.scalar(select(func.count()).select_from(Tehsil)) == 1
    assert set(db.scalars(select(Role.name))) == {r.value for r in RoleName}


def test_seed_is_idempotent_and_preserves_admin_edits(db: Session) -> None:
    SeedService(db).apply(load_seed_file())
    village = db.scalars(select(Village).where(Village.village_code == "UP-SRE-DEO-GOPALI")).one()
    village.onboarding_status = OnboardingStatus.MAP_UPLOADED
    db.flush()

    report = SeedService(db).apply(load_seed_file())

    assert report.villages_created == []
    assert report.roles_created == []
    assert set(report.villages_existing) == SEEDED_CODES
    db.refresh(village)
    assert village.onboarding_status is OnboardingStatus.MAP_UPLOADED
    assert db.scalar(select(func.count()).select_from(Village)) == 2


def test_new_village_can_be_added_from_metadata_only(db: Session, tmp_path: Path) -> None:
    """Onboarding is data-driven: a new file adds a village without code changes."""
    data = {
        "villages": [
            {
                "village_code": "SYNTHETIC-TEST-VILLAGE-B",
                "name": "Synthetic Test Village B",
                "country": "Testland",
                "state": {"code": "TS", "name": "Synthetic State"},
                "district": {"code": "TD", "name": "Synthetic District"},
                "tehsil": {"code": "TT", "name": "Synthetic Tehsil"},
                "aliases": [{"alias": "SYN-B", "language": "en"}],
            }
        ]
    }
    path = tmp_path / "villages.json"
    path.write_text(json.dumps(data))

    SeedService(db).apply(load_seed_file(path))

    v = db.scalars(select(Village).where(Village.village_code == "SYNTHETIC-TEST-VILLAGE-B")).one()
    assert [a.alias for a in v.aliases] == ["SYN-B"]
    assert v.onboarding_status is OnboardingStatus.PENDING_MAP


@pytest.mark.parametrize(
    "bad_code", ["lower-case", "UP SRE", "-LEADING", "TRAILING-", "UP--DOUBLE"]
)
def test_invalid_village_codes_are_rejected(tmp_path: Path, bad_code: str) -> None:
    village = {
        "village_code": bad_code,
        "name": "x",
        "country": "India",
        "state": {"code": "UP", "name": "Uttar Pradesh"},
        "district": {"code": "SRE", "name": "Saharanpur"},
        "tehsil": {"code": "DEO", "name": "Deoband"},
    }
    path = tmp_path / "bad.json"
    path.write_text(json.dumps({"villages": [village]}))
    with pytest.raises(ValidationError):
        load_seed_file(path)


def test_application_code_does_not_hardcode_villages() -> None:
    """Metadata-driven architecture: village names live only in seed data files."""
    offenders = [
        str(p.relative_to(APP_DIR))
        for p in APP_DIR.rglob("*.py")
        for needle in ("gopali", "sakarpur")
        if needle in p.read_text("utf-8").lower()
    ]
    assert offenders == []
