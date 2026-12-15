"""Image-to-ground transformations used for georeferencing.

Pixel coordinates follow the GDAL convention: origin at the *top-left corner* of the
top-left pixel, x to the right (columns), y downwards (rows), continuous values
(the centre of the first pixel is (0.5, 0.5)).

Ground coordinates are in a metric projected CRS, so residuals are in metres.

New methods (e.g. 2nd-order polynomial, thin-plate spline) implement
``Transformation`` and are added to ``TRANSFORMATIONS``; nothing else changes.
"""

from dataclasses import dataclass
from typing import Any, Protocol

import numpy as np
import numpy.typing as npt

FloatArray = npt.NDArray[np.float64]


class TransformationError(ValueError):
    pass


class FittedTransformation(Protocol):
    @property
    def method(self) -> str: ...

    def apply(self, pixels: FloatArray) -> FloatArray: ...

    def to_params(self) -> dict[str, Any]: ...


class Transformation(Protocol):
    @property
    def method(self) -> str: ...

    @property
    def min_points(self) -> int: ...

    def fit(self, pixels: FloatArray, ground: FloatArray) -> FittedTransformation: ...


@dataclass(frozen=True)
class FittedAffine:
    """X = a0 + a1*px + a2*py ;  Y = b0 + b1*px + b2*py.

    This is exactly a GDAL geotransform ``[a0, a1, a2, b0, b1, b2]``.
    """

    a: tuple[float, float, float]
    b: tuple[float, float, float]
    method: str = "affine"

    @property
    def geotransform(self) -> list[float]:
        return [self.a[0], self.a[1], self.a[2], self.b[0], self.b[1], self.b[2]]

    def apply(self, pixels: FloatArray) -> FloatArray:
        design = np.column_stack([np.ones(len(pixels)), pixels[:, 0], pixels[:, 1]])
        return np.column_stack([design @ np.array(self.a), design @ np.array(self.b)])

    def to_params(self) -> dict[str, Any]:
        a1, a2, b1, b2 = self.a[1], self.a[2], self.b[1], self.b[2]
        return {
            "geotransform": self.geotransform,
            # Diagnostics: metres per pixel along image axes and the rotation/shear.
            "pixel_size_x_m": float(np.hypot(a1, b1)),
            "pixel_size_y_m": float(np.hypot(a2, b2)),
            "rotation_deg": float(np.degrees(np.arctan2(b1, a1))),
            "determinant": float(a1 * b2 - a2 * b1),
        }


class AffineTransformation:
    """6-parameter affine fitted by least squares (exact with 3 points)."""

    method = "affine"
    min_points = 3

    def fit(self, pixels: FloatArray, ground: FloatArray) -> FittedAffine:
        if len(pixels) < self.min_points:
            raise TransformationError(
                f"Affine transformation needs at least {self.min_points} control points"
            )
        design = np.column_stack([np.ones(len(pixels)), pixels[:, 0], pixels[:, 1]])
        # Collinear (or coincident) pixel positions make the system rank-deficient;
        # a large condition number means the points are nearly collinear.
        centred = pixels - pixels.mean(axis=0)
        if np.linalg.matrix_rank(centred, tol=1e-6 * max(1.0, float(np.abs(pixels).max()))) < 2:
            raise TransformationError("Control points are collinear; spread them across the map")
        coef_x, *_ = np.linalg.lstsq(design, ground[:, 0], rcond=None)
        coef_y, *_ = np.linalg.lstsq(design, ground[:, 1], rcond=None)
        fitted = FittedAffine(
            a=(float(coef_x[0]), float(coef_x[1]), float(coef_x[2])),
            b=(float(coef_y[0]), float(coef_y[1]), float(coef_y[2])),
        )
        if abs(fitted.to_params()["determinant"]) < 1e-12:
            raise TransformationError("Degenerate transformation (zero scale)")
        return fitted


TRANSFORMATIONS: dict[str, Transformation] = {"affine": AffineTransformation()}


def get_transformation(method: str) -> Transformation:
    try:
        return TRANSFORMATIONS[method]
    except KeyError as exc:
        raise TransformationError(f"Unsupported transformation method {method!r}") from exc


def residuals(fitted: FittedTransformation, pixels: FloatArray, ground: FloatArray) -> FloatArray:
    """Per-point (dx, dy) = predicted - observed, in ground units (metres)."""
    if len(pixels) == 0:
        return np.zeros((0, 2))
    return fitted.apply(pixels) - ground


def rmse(res: FloatArray) -> float | None:
    if len(res) == 0:
        return None
    return float(np.sqrt(np.mean(np.sum(res**2, axis=1))))
