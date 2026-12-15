"""Coordinate reference system helpers.

Only explicit ``EPSG:<code>`` identifiers are accepted from clients: they are
unambiguous, auditable and cannot smuggle PROJ pipelines or file references.
Nothing here ever *defaults* a CRS.
"""

import re
from functools import lru_cache

from pyproj import CRS, Transformer
from pyproj.exceptions import CRSError

_EPSG_RE = re.compile(r"^EPSG:(\d{4,6})$")


class CrsValidationError(ValueError):
    pass


@lru_cache(maxsize=256)
def parse_epsg(code: str) -> CRS:
    match = _EPSG_RE.fullmatch(code.strip().upper())
    if not match:
        raise CrsValidationError(f"CRS must be given as 'EPSG:<code>', got {code!r}")
    try:
        return CRS.from_epsg(int(match.group(1)))
    except CRSError as exc:
        raise CrsValidationError(f"Unknown CRS {code!r}") from exc


def normalise_epsg(code: str) -> str:
    parse_epsg(code)
    return code.strip().upper()


def require_metric_projected(code: str) -> CRS:
    """Residuals are reported in metres, so the georeferencing CRS must be a
    projected CRS whose axes are in metres (e.g. UTM 43N/44N, EPSG:32643/32644)."""
    crs = parse_epsg(code)
    if not crs.is_projected:
        raise CrsValidationError(
            f"{code} is not a projected CRS; choose a metric projected CRS such as a UTM zone"
        )
    units = {axis.unit_name for axis in crs.axis_info}
    if units != {"metre"}:
        raise CrsValidationError(f"{code} axes are not in metres ({', '.join(sorted(units))})")
    return crs


@lru_cache(maxsize=256)
def transformer(src: str, dst: str) -> Transformer:
    # always_xy: (x, y) = (longitude, latitude) / (easting, northing), never lat-first.
    return Transformer.from_crs(parse_epsg(src), parse_epsg(dst), always_xy=True)


def validate_ground_coordinate(code: str, x: float, y: float) -> None:
    """Reject coordinates outside the CRS's area of use (catches swapped lat/lon,
    wrong zone, or degrees typed into a metric CRS)."""
    crs = parse_epsg(code)
    area = crs.area_of_use
    if crs.is_geographic:
        if not (-180 <= x <= 180 and -90 <= y <= 90):
            raise CrsValidationError(f"({x}, {y}) is not a valid longitude/latitude")
        lon, lat = x, y
    else:
        lon, lat = transformer(code, "EPSG:4326").transform(x, y)
    if area is None:
        return
    margin = 1.0  # degrees; areas of use are conservative
    if not (
        area.west - margin <= lon <= area.east + margin
        and area.south - margin <= lat <= area.north + margin
    ):
        raise CrsValidationError(
            f"({x}, {y}) lies outside the area of use of {code} ({area.name}); "
            "check the CRS and the coordinate order (x = easting/longitude)"
        )
