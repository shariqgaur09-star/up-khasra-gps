import pytest
from pydantic import ValidationError

from app.core.config import GpsAccuracyThresholds, Settings


def test_production_rejects_default_secret() -> None:
    with pytest.raises(ValidationError, match="SECRET_KEY"):
        Settings(environment="production", secret_key=Settings.model_fields["secret_key"].default)


def test_production_rejects_short_secret() -> None:
    with pytest.raises(ValidationError, match="SECRET_KEY"):
        Settings(environment="production", secret_key="short")


def test_production_rejects_wildcard_cors() -> None:
    with pytest.raises(ValidationError, match="CORS"):
        Settings(environment="production", secret_key="x" * 40, cors_origins=["*"])


def test_production_accepts_strong_config() -> None:
    s = Settings(environment="production", secret_key="x" * 40, cors_origins=["https://a.b"])
    assert s.environment == "production"


@pytest.mark.parametrize(
    "kwargs",
    [
        {"high_max_m": 0},
        {"high_max_m": 10, "normal_max_m": 10},
        {"caution_max_m": 60},
    ],
)
def test_gps_thresholds_must_be_positive_and_ascending(kwargs: dict[str, float]) -> None:
    with pytest.raises(ValidationError, match="ascending"):
        GpsAccuracyThresholds.model_validate(kwargs)
