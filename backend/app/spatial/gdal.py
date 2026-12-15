"""Thin, hardened wrappers around the GDAL/OGR command-line tools.

Why CLI tools rather than the Python bindings: the bindings must match the system
GDAL build exactly, and subprocesses give us hard timeouts and isolation from
crashes in format drivers when reading untrusted files.

Hardening applied to every call:
* ``-if <driver>`` forces the input driver chosen from the *sniffed* format, so a
  file cannot masquerade as e.g. a VRT that references other local files.
* ``GDAL_PAM_ENABLED=NO`` stops GDAL reading/writing ``.aux.xml`` sidecars, and
  ``GDAL_DISABLE_READDIR_ON_OPEN=EMPTY_DIR`` stops it picking up world files
  (``.wld``/``.pgw``) — either could silently attach a CRS to an unreferenced scan.
* No network access is needed or enabled (no ``/vsicurl/`` inputs are ever built).
"""

import json
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.models.enums import SourceFormat

INPUT_DRIVERS: dict[SourceFormat, str] = {
    SourceFormat.PDF: "PDF",
    SourceFormat.JPEG: "JPEG",
    SourceFormat.PNG: "PNG",
    SourceFormat.TIFF: "GTiff",
    SourceFormat.GEOJSON: "GeoJSON",
    SourceFormat.SHAPEFILE_ZIP: "ESRI Shapefile",
}

_ERROR_TAIL = 1500


class GdalError(Exception):
    """A GDAL tool failed; ``message`` is safe to show to administrators."""


@dataclass(frozen=True)
class GdalTools:
    timeout_s: int = 600
    pdf_dpi: int = 300

    def _env(self) -> dict[str, str]:
        env = dict(os.environ)
        env.update(
            GDAL_PAM_ENABLED="NO",
            GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR",
            CPL_DEBUG="OFF",
            GDAL_HTTP_TIMEOUT="1",
            GDAL_NUM_THREADS="2",
        )
        return env

    def run(self, args: list[str]) -> str:
        try:
            proc = subprocess.run(  # noqa: S603 - fixed executable, no shell, validated args
                args,
                capture_output=True,
                text=True,
                timeout=self.timeout_s,
                env=self._env(),
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise GdalError(f"{args[0]} timed out after {self.timeout_s}s") from exc
        if proc.returncode != 0:
            stderr = (proc.stderr or proc.stdout or "").strip()[-_ERROR_TAIL:]
            raise GdalError(f"{args[0]} failed: {stderr or 'unknown error'}")
        return proc.stdout

    def _open_options(self, fmt: SourceFormat) -> list[str]:
        return ["-oo", f"DPI={self.pdf_dpi}"] if fmt is SourceFormat.PDF else []

    # ---- raster ----
    def raster_info(self, path: str, fmt: SourceFormat) -> dict[str, Any]:
        out = self.run(
            [
                "gdalinfo",
                "-json",
                "-nomd",
                "-norat",
                "-noct",
                "-if",
                INPUT_DRIVERS[fmt],
                *self._open_options(fmt),
                path,
            ]
        )
        info: dict[str, Any] = json.loads(out)
        return info

    def pdf_page_count(self, path: str) -> int:
        out = self.run(
            ["gdalinfo", "-json", "-if", "PDF", *self._open_options(SourceFormat.PDF), path]
        )
        subdatasets = json.loads(out).get("metadata", {}).get("SUBDATASETS", {})
        pages = sum(1 for k in subdatasets if k.endswith("_NAME"))
        return max(pages, 1)

    def to_geotiff(self, src: str, dst: Path, fmt: SourceFormat) -> None:
        """Convert to a tiled, compressed GeoTIFF. Georeferencing is copied only if the
        source genuinely contains it; nothing is ever assigned here."""
        self.run(
            [
                "gdal_translate",
                "-q",
                "-if",
                INPUT_DRIVERS[fmt],
                *self._open_options(fmt),
                "-of",
                "GTiff",
                "-co",
                "TILED=YES",
                "-co",
                "COMPRESS=DEFLATE",
                "-co",
                "BIGTIFF=IF_SAFER",
                src,
                str(dst),
            ]
        )
        # Internal overviews make previews and the georeferencing workspace responsive.
        self.run(["gdaladdo", "-q", "-r", "average", str(dst), "2", "4", "8", "16", "32"])

    def make_preview(self, src: Path, dst: Path, info: dict[str, Any], max_px: int) -> None:
        width, height = info["size"]
        args = ["gdal_translate", "-q", "-if", "GTiff", "-of", "PNG", "-r", "average"]
        if width >= height:
            args += ["-outsize", str(min(width, max_px)), "0"]
        else:
            args += ["-outsize", "0", str(min(height, max_px))]
        bands = info.get("bands", [])
        if len(bands) == 1 and bands[0].get("colorInterpretation") == "Palette":
            args += ["-expand", "rgb"]
        elif len(bands) >= 3:
            args += ["-b", "1", "-b", "2", "-b", "3"]
        else:
            args += ["-b", "1"]
        if any(b.get("type") != "Byte" for b in bands):
            args += ["-ot", "Byte", "-scale"]
        self.run([*args, str(src), str(dst)])

    def to_pnm(self, src: Path, dst: Path) -> None:
        """Write the first three bands (or the single band) as binary PPM/PGM."""
        info = self.raster_info(str(src), SourceFormat.TIFF)
        bands = len(info.get("bands", []))
        band_args = ["-b", "1", "-b", "2", "-b", "3"] if bands >= 3 else ["-b", "1"]
        self.run(
            [
                "gdal_translate",
                "-q",
                "-if",
                "GTiff",
                "-of",
                "PNM",
                "-ot",
                "Byte",
                *band_args,
                str(src),
                str(dst),
            ]
        )

    def assign_georeferencing(
        self, src: Path, dst: Path, crs: str, geotransform: list[float]
    ) -> None:
        """Copy ``src`` assigning an explicit CRS and affine geotransform (no resampling)."""
        self.run(
            [
                "gdal_translate",
                "-q",
                "-if",
                "GTiff",
                "-of",
                "GTiff",
                "-a_srs",
                crs,
                "-a_gt",
                *(repr(v) for v in geotransform),
                "-co",
                "TILED=YES",
                "-co",
                "COMPRESS=DEFLATE",
                "-co",
                "BIGTIFF=IF_SAFER",
                str(src),
                str(dst),
            ]
        )
        self.run(["gdaladdo", "-q", "-r", "average", str(dst), "2", "4", "8", "16", "32"])

    # ---- vector ----
    def vector_to_geojson(
        self, path: str, fmt: SourceFormat, dst: Path, source_crs: str, field: str
    ) -> None:
        """Reproject a vector layer to EPSG:4326 GeoJSON. ``source_crs`` is the
        operator-confirmed CRS and overrides whatever the file declares."""
        self.run(
            [
                "ogr2ogr",
                "-q",
                "-if",
                INPUT_DRIVERS[fmt],
                "-f",
                "GeoJSON",
                "-s_srs",
                source_crs,
                "-t_srs",
                "EPSG:4326",
                "-select",
                field,
                "-nlt",
                "PROMOTE_TO_MULTI",
                "-lco",
                "RFC7946=NO",
                str(dst),
                path,
            ]
        )

    def vector_info(self, path: str, fmt: SourceFormat) -> dict[str, Any]:
        out = self.run(["ogrinfo", "-json", "-so", "-ro", "-if", INPUT_DRIVERS[fmt], path])
        info: dict[str, Any] = json.loads(out)
        return info


def summarise_crs(
    coordinate_system: dict[str, Any] | None, epsg: int | None = None
) -> dict[str, Any] | None:
    """Describe an *embedded* CRS. This is evidence, not a confirmed source CRS."""
    if not coordinate_system or not coordinate_system.get("wkt"):
        return None
    if epsg is None:
        ident = (coordinate_system.get("projjson") or {}).get("id") or {}
        if ident.get("authority") == "EPSG":
            epsg = int(ident["code"])
    wkt: str = coordinate_system["wkt"]
    name = wkt.split('"', 2)[1] if '"' in wkt else None
    return {"epsg": epsg, "name": name, "wkt": wkt}
