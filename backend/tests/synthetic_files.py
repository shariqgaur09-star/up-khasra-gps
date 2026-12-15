"""SYNTHETIC TEST MAP FILES — NOT REAL CADASTRAL DATA.

Generated at test time with the GDAL/OGR command-line tools. Georeferenced samples
are placed at deliberately meaningless locations (open ocean near 0°N 0°E, or
UTM 44N easting 500000 / northing 0 = the equator in the Indian Ocean) so they
cannot be mistaken for Gopali, Sakarpur Mafi or any other real village.
"""

import json
import os
import subprocess
import zipfile
from pathlib import Path

_ENV = {**os.environ, "GDAL_PAM_ENABLED": "NO"}  # never write .aux.xml sidecars


def _run(*args: str) -> None:
    subprocess.run(args, check=True, capture_output=True, env=_ENV)  # noqa: S603


def plain_tiff(dest: Path, width: int = 64, height: int = 48, burn: int = 180) -> Path:
    """3-band TIFF with no CRS and no geotransform (like a scanned sheet)."""
    _run(
        "gdal_create",
        "-of",
        "GTiff",
        "-outsize",
        str(width),
        str(height),
        "-bands",
        "3",
        "-burn",
        str(burn),
        "-burn",
        "200",
        "-burn",
        "220",
        str(dest),
    )
    return dest


def plot_grid_rgb(cols: int = 3, rows: int = 2, cell: int = 30, margin: int = 12) -> bytes:
    """PPM bytes of a synthetic cadastral sheet: beige plots, black 2-px boundaries,
    white surroundings, plus a separate boxed "legend" that is not part of the map."""
    import numpy as np

    width, height = cols * cell + 2 * margin + 40, rows * cell + 2 * margin
    img = np.full((height, width, 3), 255, dtype=np.uint8)
    x0, y0 = margin, margin
    img[y0 : y0 + rows * cell, x0 : x0 + cols * cell] = (250, 225, 170)
    for c in range(cols + 1):
        x = x0 + c * cell
        img[y0 : y0 + rows * cell + 1, max(x - 1, 0) : x + 1] = 0
    for r in range(rows + 1):
        y = y0 + r * cell
        img[max(y - 1, 0) : y + 1, x0 : x0 + cols * cell + 1] = 0
    lx, n = x0 + cols * cell + 12, 10  # small legend box, well apart from the map
    img[margin : margin + n, lx : lx + n] = (250, 225, 170)
    img[margin, lx : lx + n] = img[margin + n - 1, lx : lx + n] = 0
    img[margin : margin + n, lx] = img[margin : margin + n, lx + n - 1] = 0
    return f"P6\n{width} {height}\n255\n".encode() + img.tobytes()


def plot_grid_png(dest: Path) -> Path:
    ppm = dest.with_suffix(".ppm")
    ppm.write_bytes(plot_grid_rgb())
    _run("gdal_translate", "-q", "-of", "PNG", str(ppm), str(dest))
    ppm.unlink()
    return dest


def geotiff_utm44n(dest: Path) -> Path:
    """GeoTIFF with an embedded EPSG:32644 CRS at a synthetic location on the equator."""
    _run(
        "gdal_create",
        "-of",
        "GTiff",
        "-outsize",
        "40",
        "30",
        "-bands",
        "1",
        "-burn",
        "100",
        "-a_srs",
        "EPSG:32644",
        "-a_ullr",
        "500000",
        "30",
        "500040",
        "0",
        str(dest),
    )
    return dest


def png(dest: Path) -> Path:
    src = plain_tiff(dest.with_suffix(".src.tif"))
    _run("gdal_translate", "-q", "-of", "PNG", str(src), str(dest))
    src.unlink()
    return dest


def jpeg(dest: Path) -> Path:
    src = plain_tiff(dest.with_suffix(".src.tif"))
    _run("gdal_translate", "-q", "-of", "JPEG", str(src), str(dest))
    src.unlink()
    return dest


def pdf(dest: Path) -> Path:
    src = png(dest.with_suffix(".src.png"))
    _run("gdal_translate", "-q", "-of", "PDF", str(src), str(dest))
    src.unlink()
    return dest


SYNTHETIC_FEATURES = {
    "type": "FeatureCollection",
    "name": "synthetic_plots",
    "features": [
        {
            "type": "Feature",
            "properties": {"khasra": "SYN-1"},
            "geometry": {
                "type": "Polygon",
                "coordinates": [[[0, 0], [0.001, 0], [0.001, 0.001], [0, 0.001], [0, 0]]],
            },
        },
        {
            "type": "Feature",
            "properties": {"khasra": "SYN-2"},
            "geometry": {
                "type": "Polygon",
                "coordinates": [
                    [[0.001, 0], [0.002, 0], [0.002, 0.001], [0.001, 0.001], [0.001, 0]]
                ],
            },
        },
    ],
}


def geojson(dest: Path) -> Path:
    dest.write_text(json.dumps(SYNTHETIC_FEATURES))
    return dest


def shapefile_zip(dest: Path, *, with_prj: bool = True, drop: str | None = None) -> Path:
    workdir = dest.parent / f"{dest.stem}_shp"
    workdir.mkdir()
    src = geojson(workdir / "src.geojson")
    _run("ogr2ogr", "-q", "-f", "ESRI Shapefile", str(workdir / "plots.shp"), str(src))
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as zf:
        for ext in (".shp", ".shx", ".dbf", ".prj", ".cpg"):
            part = workdir / f"plots{ext}"
            if part.exists() and ext != drop and (with_prj or ext != ".prj"):
                zf.write(part, f"plots{ext}")
    return dest
