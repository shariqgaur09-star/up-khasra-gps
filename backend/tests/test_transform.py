import numpy as np
import pytest

from app.spatial.crs import (
    CrsValidationError,
    normalise_epsg,
    require_metric_projected,
    validate_ground_coordinate,
)
from app.spatial.transform import (
    AffineTransformation,
    TransformationError,
    get_transformation,
    residuals,
    rmse,
)

# SYNTHETIC affine: rotated, sheared, non-square pixels; UTM 44N at the equator (ocean).
TRUE_GT = [500_000.0, 2.0, 0.15, 1_000.0, -0.1, -2.1]


def _ground(px: np.ndarray) -> np.ndarray:
    a0, a1, a2, b0, b1, b2 = TRUE_GT
    return np.column_stack([a0 + a1 * px[:, 0] + a2 * px[:, 1], b0 + b1 * px[:, 0] + b2 * px[:, 1]])


def test_affine_recovers_known_transform_exactly() -> None:
    px = np.array([[0, 0], [640, 0], [0, 480], [640, 480], [320, 240]], dtype=float)

    fitted = AffineTransformation().fit(px, _ground(px))

    assert np.allclose(fitted.geotransform, TRUE_GT, atol=1e-6)
    assert rmse(residuals(fitted, px, _ground(px))) == pytest.approx(0, abs=1e-6)
    params = fitted.to_params()
    assert params["pixel_size_x_m"] == pytest.approx(np.hypot(2.0, -0.1))
    assert params["determinant"] < 0  # north-up images flip y


def test_residuals_reflect_measurement_error() -> None:
    px = np.array([[0, 0], [640, 0], [0, 480], [640, 480], [320, 240]], dtype=float)
    ground = _ground(px)
    ground[4] += [3.0, 4.0]  # one point off by 5 m

    fitted = AffineTransformation().fit(px, ground)
    res = residuals(fitted, px, ground)

    error = rmse(res)
    assert error is not None and 0 < error < 5  # least squares spreads the error
    assert np.argmax(np.hypot(res[:, 0], res[:, 1])) == 4


@pytest.mark.parametrize(
    "px",
    [
        np.array([[0, 0], [10, 10], [20, 20], [30, 30]], dtype=float),  # collinear
        np.array([[5, 5], [5, 5], [5, 5]], dtype=float),  # coincident
    ],
)
def test_degenerate_points_rejected(px: np.ndarray) -> None:
    with pytest.raises(TransformationError, match="collinear"):
        AffineTransformation().fit(px, _ground(px))


def test_too_few_points_and_unknown_method() -> None:
    px = np.array([[0, 0], [1, 0]], dtype=float)
    with pytest.raises(TransformationError, match="at least 3"):
        AffineTransformation().fit(px, _ground(px))
    with pytest.raises(TransformationError, match="Unsupported"):
        get_transformation("tps")


def test_rmse_empty_is_none() -> None:
    assert rmse(np.zeros((0, 2))) is None


@pytest.mark.parametrize("code", ["4326", "WGS84", "+proj=utm +zone=44", "EPSG:abc", "EPSG:999999"])
def test_only_valid_epsg_codes_accepted(code: str) -> None:
    with pytest.raises(CrsValidationError):
        normalise_epsg(code)


def test_epsg_is_normalised() -> None:
    assert normalise_epsg(" epsg:32644 ") == "EPSG:32644"


@pytest.mark.parametrize(
    ("code", "ok"),
    [("EPSG:32644", True), ("EPSG:32643", True), ("EPSG:4326", False), ("EPSG:2272", False)],
)
def test_affine_target_must_be_metric_projected(code: str, ok: bool) -> None:
    # EPSG:2272 is projected but in US survey feet.
    if ok:
        require_metric_projected(code)
    else:
        with pytest.raises(CrsValidationError):
            require_metric_projected(code)


@pytest.mark.parametrize(
    ("code", "x", "y", "ok"),
    [
        ("EPSG:4326", 77.6, 29.9, True),
        ("EPSG:4326", 29.9, 200.0, False),  # not a lat/lon at all
        ("EPSG:32644", 500_000, 1_000, True),
        ("EPSG:32644", 77.6, 29.9, False),  # degrees typed into a metric CRS
        ("EPSG:32644", 3_300_000, 500_000, False),  # easting/northing swapped
    ],
)
def test_ground_coordinates_checked_against_area_of_use(
    code: str, x: float, y: float, ok: bool
) -> None:
    if ok:
        validate_ground_coordinate(code, x, y)
    else:
        with pytest.raises(CrsValidationError):
            validate_ground_coordinate(code, x, y)
