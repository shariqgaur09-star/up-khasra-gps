"""Pure geometry/image helpers for building plots from Bhu-Naksha map images.

Bhu-Naksha serves village maps as WMS images for an exact extent in a projected CRS
(UTM 44N for Uttar Pradesh). Everything here works on those images and on the answers
Bhu-Naksha gives for "which plot is at (x, y)" — never on guessed data.
"""

import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import numpy.typing as npt
import shapely
from scipy import ndimage
from shapely.geometry import MultiPolygon, Polygon

from app.spatial.extraction import (
    IntArray,
    UInt8Array,
    _polygonise,
    boundary_mask,
    read_pnm,
    text_ink,
)
from app.spatial.gdal import GdalError, GdalTools

# Village export: 0.5 m/pixel in 1024-pixel tiles, 20 m margin around the extent.
EXPORT_RES_M = 0.5
EXPORT_TILE_PX = 1024
EXPORT_PAD_M = 20.0
# Close-up images of single plots.
DETAIL_RES_M = 0.1
DETAIL_MAX_PX = 3000
DETAIL_PAD_M = 5.0
# Gaps in anti-aliased boundary lines are at most ~0.5 m in close-ups; eroding the
# free space by this many pixels separates plots that touch through such gaps.
DETAIL_ERODE_PX = 3
DETAIL_LINE_THRESHOLD = 200


BoolArray = npt.NDArray[np.bool_]


class BhunakshaImageError(ValueError):
    pass


@dataclass(frozen=True)
class Grid:
    """Pixel grid of an export: origin (x0, y1) is the top-left corner."""

    x0: float
    y1: float
    res: float
    width: int
    height: int
    tile: int = EXPORT_TILE_PX

    @property
    def x1(self) -> float:
        return self.x0 + self.width * self.res

    @property
    def y0(self) -> float:
        return self.y1 - self.height * self.res

    @property
    def cols(self) -> int:
        return math.ceil(self.width / self.tile)

    @property
    def rows(self) -> int:
        return math.ceil(self.height / self.tile)

    def tile_bbox(self, tx: int, ty: int) -> tuple[float, float, float, float]:
        size = self.tile * self.res
        minx = self.x0 + tx * size
        maxy = self.y1 - ty * size
        return (minx, maxy - size, minx + size, maxy)

    def to_dict(self) -> dict[str, float | int]:
        return {
            "x0": self.x0,
            "y1": self.y1,
            "res": self.res,
            "width": self.width,
            "height": self.height,
            "tile": self.tile,
        }

    @classmethod
    def from_dict(cls, d: dict[str, float | int]) -> "Grid":
        return cls(
            x0=float(d["x0"]),
            y1=float(d["y1"]),
            res=float(d["res"]),
            width=int(d["width"]),
            height=int(d["height"]),
            tile=int(d["tile"]),
        )


def export_grid(
    xmin: float, ymin: float, xmax: float, ymax: float, *, res: float = EXPORT_RES_M
) -> Grid:
    if not (xmax > xmin and ymax > ymin):
        raise BhunakshaImageError("Invalid village extent")
    x0 = math.floor(xmin - EXPORT_PAD_M)
    y0 = math.floor(ymin - EXPORT_PAD_M)
    width = math.ceil((xmax + EXPORT_PAD_M - x0) / res)
    height = math.ceil((ymax + EXPORT_PAD_M - y0) / res)
    return Grid(x0=x0, y1=y0 + height * res, res=res, width=width, height=height)


def export_filename(gis_code: str, crs: str, grid: Grid) -> str:
    """Same name pattern as the browser export, so the extent is self-describing."""
    nums = [grid.x0, grid.y0, grid.x1, grid.y1]
    text = "_".join(f"{n:.3f}".rstrip("0").rstrip(".") for n in nums)
    return f"bhunaksha_{gis_code}_{crs.replace(':', '')}_{text}.png"


@dataclass(frozen=True)
class Detail:
    """Close-up image request for one plot's bounding box."""

    bbox: tuple[float, float, float, float]  # image edges (padded, pixel-aligned)
    res: float
    width: int
    height: int


def detail_request(plot_bbox: tuple[float, float, float, float]) -> Detail:
    minx, miny, maxx, maxy = plot_bbox
    x0, y0 = minx - DETAIL_PAD_M, miny - DETAIL_PAD_M
    span = max(maxx - minx, maxy - miny) + 2 * DETAIL_PAD_M
    res = max(DETAIL_RES_M, span / DETAIL_MAX_PX)
    width = math.ceil((maxx + DETAIL_PAD_M - x0) / res)
    height = math.ceil((maxy + DETAIL_PAD_M - y0) / res)
    return Detail(
        bbox=(x0, y0, x0 + width * res, y0 + height * res), res=res, width=width, height=height
    )


# ---------------------------------------------------------------- decoding
def _gdal(args: list[str], timeout_s: int = 120) -> None:
    try:
        GdalTools(timeout_s=timeout_s).run(["gdal_translate", "-q", *args])
    except GdalError as exc:
        raise BhunakshaImageError(f"Could not process map image: {exc}") from exc


def decode_png(path: Path, workdir: Path) -> UInt8Array:
    """RGB array with transparent pixels flattened onto white."""
    rgb_path, alpha_path = workdir / f"{path.stem}.ppm", workdir / f"{path.stem}.pgm"
    _gdal(["-if", "PNG", "-of", "PNM", "-b", "1", "-b", "2", "-b", "3", str(path), str(rgb_path)])
    rgb = read_pnm(rgb_path)
    try:
        _gdal(["-if", "PNG", "-of", "PNM", "-b", "4", str(path), str(alpha_path)])
    except BhunakshaImageError:
        return rgb  # no alpha band
    alpha = read_pnm(alpha_path)[..., 0]
    rgb_path.unlink(missing_ok=True)
    alpha_path.unlink(missing_ok=True)
    return np.where(alpha[..., None] < 128, 255, rgb).astype(np.uint8)


def stitch(tiles: dict[tuple[int, int], Path], grid: Grid, workdir: Path) -> UInt8Array:
    canvas = np.full((grid.height, grid.width, 3), 255, dtype=np.uint8)
    for (tx, ty), path in tiles.items():
        img = decode_png(path, workdir)
        y, x = ty * grid.tile, tx * grid.tile
        h = min(img.shape[0], grid.height - y)
        w = min(img.shape[1], grid.width - x)
        if h > 0 and w > 0:
            canvas[y : y + h, x : x + w] = img[:h, :w]
    return canvas


def write_png(rgb: UInt8Array, dst: Path, workdir: Path) -> None:
    h, w = rgb.shape[:2]
    ppm = workdir / "mosaic.ppm"
    ppm.write_bytes(f"P6\n{w} {h}\n255\n".encode() + rgb.tobytes())
    try:
        _gdal(["-of", "PNG", str(ppm), str(dst)], timeout_s=600)
    finally:
        ppm.unlink(missing_ok=True)


# ---------------------------------------------------------------- close-up regions
@dataclass(frozen=True)
class Regions:
    labels: IntArray
    free: BoolArray
    probes: list[tuple[int, float, float]]  # region id, x, y (CRS)


def detail_regions(
    rgb: UInt8Array,
    detail: Detail,
    plot_bbox: tuple[float, float, float, float],
    *,
    min_area_m2: float = 0.3,
) -> Regions:
    """Regions between boundary lines inside the plot's bounding box, with one interior
    probe point each (the point farthest from any line)."""
    lines, _ = boundary_mask(rgb, DETAIL_LINE_THRESHOLD)
    text = text_ink(rgb, DETAIL_LINE_THRESHOLD)
    free = ~(lines | text)
    eroded = ndimage.binary_erosion(free, iterations=DETAIL_ERODE_PX)
    labels, _ = ndimage.label(eroded)
    bx0, _, _, by1 = detail.bbox
    r = detail.res
    c0 = max(int((plot_bbox[0] - bx0) / r), 0)
    c1 = min(math.ceil((plot_bbox[2] - bx0) / r), labels.shape[1])
    r0 = max(int((by1 - plot_bbox[3]) / r), 0)
    r1 = min(math.ceil((by1 - plot_bbox[1]) / r), labels.shape[0])
    ids = np.unique(labels[r0:r1, c0:c1])
    ids = ids[ids > 0]
    if ids.size == 0:
        return Regions(labels=labels.astype(np.int32), free=free, probes=[])
    sizes = ndimage.sum_labels(np.ones_like(labels), labels, ids)
    dist = ndimage.distance_transform_edt(eroded)
    peaks = ndimage.maximum_position(dist, labels, ids)
    probes = [
        (int(i), round(bx0 + (px + 0.5) * r, 3), round(by1 - (py + 0.5) * r, 3))
        for i, s, (py, px) in zip(ids, sizes, peaks, strict=True)
        if s * r * r >= min_area_m2
    ]
    return Regions(labels=labels.astype(np.int32), free=free, probes=probes)


def assemble_plot(regions: Regions, region_ids: list[int], detail: Detail) -> MultiPolygon:
    """Polygon (CRS) of the regions confirmed to belong to one plot. Each region is
    grown back to the boundary lines, taking half of the line width."""
    if not region_ids:
        raise BhunakshaImageError("No region confirmed for this plot")
    mask = np.isin(regions.labels, region_ids)
    mask = ndimage.binary_dilation(mask, iterations=DETAIL_ERODE_PX) & regions.free
    mask = ndimage.binary_dilation(mask, iterations=2)
    polys = _polygonise(mask.astype(np.int32))
    if 1 not in polys:
        raise BhunakshaImageError("Empty plot mask")
    geom = shapely.simplify(polys[1], 0.75)
    bx0, _, _, by1 = detail.bbox
    r = detail.res
    geom = shapely.transform(
        geom, lambda c: np.column_stack([bx0 + c[:, 0] * r, by1 - c[:, 1] * r])
    )
    parts = [g for g in shapely.get_parts(geom) if isinstance(g, Polygon) and g.area > 0.05]
    if not parts:
        raise BhunakshaImageError("Empty plot polygon")
    return MultiPolygon(parts)


def bbox_error_m(geom: MultiPolygon, plot_bbox: tuple[float, float, float, float]) -> float:
    b = geom.bounds
    return max(abs(b[i] - plot_bbox[i]) for i in range(4))
