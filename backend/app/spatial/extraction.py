"""Automatic plot-boundary extraction from a scanned / screenshot cadastral map.

Works in pixel space on an RGB array (GDAL convention: origin at the top-left corner
of the top-left pixel, x = column, y = row). The output is a *draft* that a human
must check: boundary lines that touch or are crossed by text can merge neighbouring
plots, and OCR readings of Khasra numbers are suggestions only.

Steps:
1. Boundary ink = dark, unsaturated pixels (black/grey lines). Coloured ink such as
   the red plot numbers on Bhu-Naksha maps is *not* treated as a boundary.
2. Connected regions between the lines are candidate plots. Regions touching the
   image edge (the area outside the village) and implausibly small/large regions
   are dropped.
3. Each line pixel near a plot is assigned to the nearest plot, so neighbouring
   plots share exact edges (no gaps, no overlaps).
4. Plots are polygonised along pixel edges and simplified as one coverage, which
   keeps shared edges identical.
5. Optional OCR (Tesseract) reads numbers; each word is assigned to the plot under
   its centre.
"""

import csv
import io
import re
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import numpy.typing as npt
import shapely
import shapely.affinity
from scipy import ndimage
from scipy.sparse import coo_array
from scipy.sparse.csgraph import connected_components
from shapely.geometry import MultiPolygon, Polygon

UInt8Array = npt.NDArray[np.uint8]
IntArray = npt.NDArray[np.int32]

# Larger rasters are subsampled; plot shapes survive, memory stays bounded.
MAX_PIXELS = 40_000_000
_NUMBER_RE = re.compile(r"^\d{1,5}(?:[/@]\d{1,5})?[A-Za-z]?$")
_CHARS = "0123456789/@"


class ExtractionError(ValueError):
    pass


@dataclass(frozen=True)
class ExtractionParams:
    line_threshold: int | None = None  # brightness below which unsaturated ink is a line
    min_area_px: int = 40
    max_area_fraction: float = 0.2
    grow_px: int = 4
    simplify_px: float = 0.8
    # Drop groups of touching plots much smaller than the main map (legends, UI boxes).
    # Villages split by roads/canals form several large groups, which are all kept.
    largest_cluster_only: bool = True
    min_cluster_fraction: float = 0.02
    # Plot-number text often sits on a boundary line and hides it; treating text ink as
    # boundary keeps those plots apart. Text pixels are then given to the nearest plot.
    text_as_boundary: bool = True


@dataclass(frozen=True)
class ExtractedPlot:
    label: int
    polygon: Polygon  # pixel coordinates of the original raster
    area_px: float


@dataclass(frozen=True)
class OcrReading:
    text: str
    confidence: float
    alternatives: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class ExtractionResult:
    plots: list[ExtractedPlot]
    labels: IntArray  # label raster (possibly subsampled)
    scale: int  # original pixels per label-raster pixel
    threshold: int


def read_pnm(path: Path) -> UInt8Array:
    """Read a binary PPM (P6) or PGM (P5) with maxval 255 into an HxWx3 array."""
    data = path.read_bytes()
    tokens: list[bytes] = []
    pos = 0
    while len(tokens) < 4:
        while data[pos : pos + 1].isspace():
            pos += 1
        if data[pos : pos + 1] == b"#":
            pos = data.index(b"\n", pos) + 1
            continue
        start = pos
        while not data[pos : pos + 1].isspace():
            pos += 1
        tokens.append(data[start:pos])
    pos += 1
    magic, width, height, maxval = tokens[0], int(tokens[1]), int(tokens[2]), int(tokens[3])
    if maxval != 255 or magic not in {b"P5", b"P6"}:
        raise ExtractionError("Unsupported image encoding for extraction")
    channels = 3 if magic == b"P6" else 1
    flat = np.frombuffer(data, dtype=np.uint8, count=width * height * channels, offset=pos)
    arr: UInt8Array = flat.reshape(height, width, channels)
    return np.repeat(arr, 3, axis=2) if channels == 1 else arr


def _otsu(values: UInt8Array) -> int:
    hist = np.bincount(values.ravel(), minlength=256).astype(np.float64)
    total = hist.sum()
    if total == 0:
        return 128
    levels = np.arange(256, dtype=np.float64)
    w0 = np.cumsum(hist)
    m0 = np.cumsum(hist * levels)
    w1 = total - w0
    mean_all = m0[-1]
    with np.errstate(divide="ignore", invalid="ignore"):
        between = (mean_all * w0 / total - m0) ** 2 / (w0 * w1)
    between[~np.isfinite(between)] = 0
    return int(np.argmax(between))


def boundary_mask(rgb: UInt8Array, threshold: int | None) -> tuple[npt.NDArray[np.bool_], int]:
    brightest = rgb.max(axis=2)
    saturation = brightest - rgb.min(axis=2)
    neutral = saturation < 90
    if threshold is None:
        threshold = min(200, max(60, _otsu(brightest[neutral]) if neutral.any() else 128))
    return (brightest < threshold) & neutral, threshold


def extract_plots(rgb: UInt8Array, params: ExtractionParams | None = None) -> ExtractionResult:
    p = params or ExtractionParams()
    height, width = rgb.shape[:2]
    scale = 1
    while (height // scale) * (width // scale) > MAX_PIXELS:
        scale += 1
    img = rgb[::scale, ::scale] if scale > 1 else rgb
    h, w = img.shape[:2]

    lines, threshold = boundary_mask(img, p.line_threshold)
    text = text_ink(img, threshold) if p.text_as_boundary else np.zeros_like(lines)
    lines |= text
    # Bridge 1-px breaks in boundary lines before finding regions.
    lines = ndimage.binary_dilation(lines, iterations=1)
    regions, count = ndimage.label(~lines)
    if count == 0:
        raise ExtractionError("No regions found; is this a cadastral map image?")
    sizes = np.bincount(regions.ravel(), minlength=count + 1)
    border = np.unique(np.concatenate([regions[0], regions[-1], regions[:, 0], regions[:, -1]]))
    min_area = max(1, p.min_area_px // (scale * scale))
    keep = (sizes >= min_area) & (sizes <= p.max_area_fraction * h * w)
    keep[0] = False
    keep[border] = False
    outside = np.zeros(count + 1, dtype=bool)
    outside[border] = True
    outside[0] = False

    remap = np.zeros(count + 1, dtype=np.int32)
    remap[keep] = np.arange(1, int(keep.sum()) + 1, dtype=np.int32)
    plots_raster = remap[regions]
    if not keep.any():
        raise ExtractionError(
            "No plot-sized regions found; check that boundary lines are dark and the "
            "image shows the village map"
        )

    # Assign boundary pixels to the nearest plot so neighbours share an edge.
    dist, indices = ndimage.distance_transform_edt(plots_raster == 0, return_indices=True)
    grown = plots_raster[indices[0], indices[1]]
    near_text = ndimage.binary_dilation(text, iterations=2) if text.any() else text
    grown[(dist > p.grow_px) & ~near_text] = 0
    grown[outside[regions]] = 0
    grown = grown.astype(np.int32)
    if p.largest_cluster_only:
        grown = _main_clusters(grown, p.min_cluster_fraction)

    polygons = _polygonise(grown)
    labels = sorted(polygons)
    simplified = shapely.coverage_simplify(
        np.array([polygons[k] for k in labels], dtype=object), tolerance=p.simplify_px
    )
    plots: list[ExtractedPlot] = []
    for label, geom in zip(labels, simplified, strict=True):
        poly = _largest_polygon(geom)
        if poly is None:
            continue
        if scale > 1:
            poly = shapely.affinity.scale(poly, xfact=scale, yfact=scale, origin=(0, 0))
        plots.append(ExtractedPlot(label=label, polygon=poly, area_px=float(poly.area)))
    return ExtractionResult(plots=plots, labels=grown, scale=scale, threshold=threshold)


def _main_clusters(labels: IntArray, min_fraction: float) -> IntArray:
    n = int(labels.max())
    if n < 2:
        return labels
    pairs = [
        (labels[:, 1:], labels[:, :-1]),
        (labels[1:, :], labels[:-1, :]),
    ]
    rows: list[npt.NDArray[np.int32]] = []
    cols: list[npt.NDArray[np.int32]] = []
    for a, b in pairs:
        touch = (a != b) & (a > 0) & (b > 0)
        rows.append(a[touch])
        cols.append(b[touch])
    r = np.concatenate(rows)
    c = np.concatenate(cols)
    graph = coo_array((np.ones(len(r), dtype=np.int8), (r, c)), shape=(n + 1, n + 1))
    _, component = connected_components(graph, directed=False)
    area = np.bincount(component, weights=np.bincount(labels.ravel(), minlength=n + 1))
    area[component[0]] = 0  # label 0 (background) is never a plot
    keep = area[component] >= min_fraction * area.max()
    keep[0] = False
    return np.where(keep[labels], labels, 0).astype(np.int32)


def _polygonise(labels: IntArray) -> dict[int, Polygon | MultiPolygon]:
    """Exact pixel-edge polygons: horizontal runs of equal labels, unioned per label."""
    h, w = labels.shape
    start = np.ones((h, w), dtype=bool)
    start[:, 1:] = labels[:, 1:] != labels[:, :-1]
    ys, xs = np.nonzero(start)
    ends = np.empty_like(xs)
    ends[:-1] = xs[1:]
    ends[-1] = w
    row_end = np.append(ys[1:] != ys[:-1], True)
    ends[row_end] = w
    values = labels[ys, xs]
    sel = values > 0
    ys, xs, ends, values = ys[sel], xs[sel], ends[sel], values[sel]
    boxes = shapely.box(xs, ys, ends, ys + 1)
    order = np.argsort(values, kind="stable")
    values, boxes = values[order], boxes[order]
    cuts = np.flatnonzero(np.diff(values)) + 1
    out: dict[int, Polygon | MultiPolygon] = {}
    for group_values, group in zip(np.split(values, cuts), np.split(boxes, cuts), strict=True):
        merged = shapely.union_all(group)
        if isinstance(merged, Polygon | MultiPolygon) and not merged.is_empty:
            out[int(group_values[0])] = merged
    return out


def _largest_polygon(geom: shapely.Geometry) -> Polygon | None:
    if isinstance(geom, Polygon):
        return None if geom.is_empty else geom
    if isinstance(geom, MultiPolygon) and not geom.is_empty:
        return max(geom.geoms, key=lambda g: g.area)
    return None


# ---------------------------------------------------------------- OCR
def tesseract_available(binary: str = "tesseract") -> bool:
    return shutil.which(binary) is not None


def text_ink(rgb: UInt8Array, threshold: int) -> npt.NDArray[np.bool_]:
    """Pixels likely to be label text: red ink if the map uses it, else dark ink."""
    r = rgb[..., 0].astype(np.int16)
    gb = np.maximum(rgb[..., 1], rgb[..., 2]).astype(np.int16)
    red = (r > 100) & (r - gb > 60)
    if red.mean() > 0.0005:
        return red
    return rgb.max(axis=2) < threshold


def word_boxes(ink: npt.NDArray[np.bool_]) -> list[tuple[slice, slice]]:
    """Bounding boxes of label-sized groups of text ink (digits joined horizontally)."""
    joined = ndimage.binary_dilation(ink, structure=np.ones((3, 9), dtype=bool))
    labels, _ = ndimage.label(joined)
    boxes: list[tuple[slice, slice]] = []
    for found in ndimage.find_objects(labels):
        if found is None:
            continue
        rows, cols = found
        h, w = rows.stop - rows.start, cols.stop - cols.start
        if 6 <= h <= 40 and 4 <= w <= 160:
            boxes.append((rows, cols))
    return boxes


def _ocr_word(
    ink: npt.NDArray[np.bool_],
    box: tuple[slice, slice],
    path: Path,
    binary: str,
    upscale: int,
    timeout_s: int,
) -> tuple[float, str]:
    rows, cols = box
    pad = 4
    crop = ~ink[
        max(rows.start - pad, 0) : rows.stop + pad, max(cols.start - pad, 0) : cols.stop + pad
    ]
    if upscale > 1:
        crop = np.repeat(np.repeat(crop, upscale, axis=0), upscale, axis=1)
    h, w = crop.shape
    path.write_bytes(
        f"P5\n{w} {h}\n255\n".encode() + np.where(crop, 255, 0).astype(np.uint8).tobytes()
    )
    try:
        proc = subprocess.run(  # noqa: S603 - fixed executable, no shell
            [
                binary,
                str(path),
                "stdout",
                "--psm",
                "7",
                "-c",
                f"tessedit_char_whitelist={_CHARS}",
                "tsv",
            ],
            capture_output=True,
            text=True,
            timeout=timeout_s,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ExtractionError(f"OCR failed: {exc}") from exc
    if proc.returncode != 0:
        raise ExtractionError(f"OCR failed: {(proc.stderr or '').strip()[-500:]}")
    best = (-1.0, "")
    for row in csv.DictReader(io.StringIO(proc.stdout), delimiter="\t", quoting=csv.QUOTE_NONE):
        text = (row.get("text") or "").strip()
        if row.get("level") == "5" and _NUMBER_RE.match(text):
            best = max(best, (float(row["conf"]), text))
    return best


def read_numbers(
    rgb: UInt8Array,
    result: ExtractionResult,
    workdir: Path,
    *,
    binary: str = "tesseract",
    upscale: int = 3,
    workers: int = 4,
    timeout_s: int = 60,
) -> dict[int, OcrReading]:
    """OCR each plot number separately and assign it to the plot under its centre."""
    img = rgb[:: result.scale, :: result.scale] if result.scale > 1 else rgb
    ink = text_ink(img, result.threshold)
    boxes = word_boxes(ink)

    def run(item: tuple[int, tuple[slice, slice]]) -> tuple[float, str]:
        index, box = item
        return _ocr_word(
            ink, box, workdir / f"w{index % workers}-{index}.pgm", binary, upscale, timeout_s
        )

    with ThreadPoolExecutor(max_workers=workers) as pool:
        readings = list(pool.map(run, enumerate(boxes)))
    found: dict[int, list[tuple[float, str]]] = {}
    h, w = result.labels.shape
    for (rows, cols), (conf, text) in zip(boxes, readings, strict=True):
        if conf < 0:
            continue
        y, x = (rows.start + rows.stop) // 2, (cols.start + cols.stop) // 2
        label = int(result.labels[min(y, h - 1), min(x, w - 1)])
        if label:
            found.setdefault(label, []).append((conf, text))
    return _best(found)


def assign_words(tsv: str, labels: IntArray, upscale: int) -> dict[int, OcrReading]:
    found: dict[int, list[tuple[float, str]]] = {}
    _collect(tsv, labels, upscale, (0, 0), found)
    return _best(found)


def _collect(
    tsv: str,
    labels: IntArray,
    upscale: int,
    offset: tuple[int, int],
    found: dict[int, list[tuple[float, str]]],
) -> None:
    h, w = labels.shape
    for row in csv.DictReader(io.StringIO(tsv), delimiter="\t", quoting=csv.QUOTE_NONE):
        text = (row.get("text") or "").strip()
        if row.get("level") != "5" or not _NUMBER_RE.match(text):
            continue
        try:
            conf = float(row["conf"])
            cx = offset[0] + (int(row["left"]) + int(row["width"]) / 2) / upscale
            cy = offset[1] + (int(row["top"]) + int(row["height"]) / 2) / upscale
        except (KeyError, ValueError):
            continue
        x, y = int(cx), int(cy)
        if conf < 0 or not (0 <= x < w and 0 <= y < h):
            continue
        label = int(labels[y, x])
        if label:
            found.setdefault(label, []).append((conf, text))


def _best(found: dict[int, list[tuple[float, str]]]) -> dict[int, OcrReading]:
    out: dict[int, OcrReading] = {}
    for label, words in found.items():
        words.sort(reverse=True)
        top = words[0][1]
        out[label] = OcrReading(
            text=top,
            confidence=round(words[0][0], 1),
            alternatives=list(dict.fromkeys(t for _, t in words[1:] if t != top))[:4],
        )
    return out
