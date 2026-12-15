"""Plot geometry helpers.

Plot geometries enter and leave the API as GeoJSON in EPSG:4326 (lon, lat).
Areas are geodesic (WGS 84 ellipsoid) in square metres, which is equivalent to
PostGIS ``ST_Area(geom::geography)`` and independent of any projection choice.

Invalid geometries are never silently repaired: callers must opt in, and the repair
is reported so it can be audited.
"""

import re
from dataclasses import dataclass
from typing import Any

from pyproj import Geod
from shapely import make_valid
from shapely.geometry import MultiPolygon, Polygon, mapping, shape
from shapely.geometry.base import BaseGeometry
from shapely.validation import explain_validity

_GEOD = Geod(ellps="WGS84")
_DEVANAGARI_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")


class GeometryError(ValueError):
    pass


@dataclass(frozen=True)
class ParsedGeometry:
    geometry: MultiPolygon
    repaired: bool
    repair_reason: str | None


def normalize_khasra_number(number: str) -> str:
    """Search key: Devanagari digits -> ASCII, spaces collapsed, '12 / 3' -> '12/3', casefolded."""
    text = number.translate(_DEVANAGARI_DIGITS)
    text = re.sub(r"\s*/\s*", "/", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text.casefold()


# Placeholder for automatically extracted plots whose number was not read;
# validation blocks publication while any remain.
UNLABELLED_PREFIX = "UNLABELLED-"


def clean_khasra_number(number: str) -> str:
    cleaned = re.sub(r"\s+", " ", number).strip()
    if not cleaned:
        raise GeometryError("Khasra number must not be empty")
    if len(cleaned) > 64:
        raise GeometryError("Khasra number is longer than 64 characters")
    return cleaned


def _polygons(geom: BaseGeometry) -> list[Polygon]:
    if isinstance(geom, Polygon):
        return [geom]
    if isinstance(geom, MultiPolygon):
        return list(geom.geoms)
    if hasattr(geom, "geoms"):  # GeometryCollection from make_valid
        return [p for g in geom.geoms for p in _polygons(g)]
    return []


def to_multipolygon(geom: BaseGeometry) -> MultiPolygon:
    polys = [p for p in _polygons(geom) if not p.is_empty]
    if not polys:
        raise GeometryError("Geometry contains no polygon")
    return MultiPolygon(polys)


def parse_plot_geometry(geojson: dict[str, Any], *, auto_repair: bool = False) -> ParsedGeometry:
    if geojson.get("type") not in {"Polygon", "MultiPolygon"}:
        raise GeometryError("Plot geometry must be a GeoJSON Polygon or MultiPolygon")
    try:
        geom = shape(geojson)
    except Exception as exc:  # malformed coordinate arrays
        raise GeometryError(f"Malformed GeoJSON geometry: {exc}") from exc
    if geom.is_empty:
        raise GeometryError("Geometry is empty")
    if geom.has_z:
        raise GeometryError("3D coordinates are not supported")
    minx, miny, maxx, maxy = geom.bounds
    if not (-180 <= minx <= maxx <= 180 and -90 <= miny <= maxy <= 90):
        raise GeometryError(
            "Coordinates must be EPSG:4326 longitude/latitude (x = longitude, y = latitude)"
        )
    if geom.is_valid:
        return ParsedGeometry(to_multipolygon(geom), repaired=False, repair_reason=None)
    reason = explain_validity(geom)
    if not auto_repair:
        raise GeometryError(f"Invalid geometry: {reason}. Fix it or request auto_repair.")
    return ParsedGeometry(to_multipolygon(make_valid(geom)), repaired=True, repair_reason=reason)


def geodesic_area_sq_m(geom: BaseGeometry) -> float:
    area, _ = _GEOD.geometry_area_perimeter(geom)
    return abs(float(area))


def to_geojson(geom: BaseGeometry) -> dict[str, Any]:
    result: dict[str, Any] = dict(mapping(geom))
    return result
