"""Validation of uploaded cadastral map files.

The format is decided from file *content* (magic bytes) and must agree with the
file extension; the client-supplied Content-Type is ignored. Deep validation
(can GDAL actually read it?) happens in the background worker.
"""

import stat
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from app.core.errors import UnsupportedFileError
from app.models.enums import SourceFormat

EXTENSIONS: dict[str, SourceFormat] = {
    ".pdf": SourceFormat.PDF,
    ".jpg": SourceFormat.JPEG,
    ".jpeg": SourceFormat.JPEG,
    ".png": SourceFormat.PNG,
    ".tif": SourceFormat.TIFF,
    ".tiff": SourceFormat.TIFF,
    ".geojson": SourceFormat.GEOJSON,
    ".json": SourceFormat.GEOJSON,
    ".zip": SourceFormat.SHAPEFILE_ZIP,
}

MIME_TYPES: dict[SourceFormat, str] = {
    SourceFormat.PDF: "application/pdf",
    SourceFormat.JPEG: "image/jpeg",
    SourceFormat.PNG: "image/png",
    SourceFormat.TIFF: "image/tiff",
    SourceFormat.GEOJSON: "application/geo+json",
    SourceFormat.SHAPEFILE_ZIP: "application/zip",
}

CANONICAL_EXTENSION: dict[SourceFormat, str] = {
    SourceFormat.PDF: ".pdf",
    SourceFormat.JPEG: ".jpg",
    SourceFormat.PNG: ".png",
    SourceFormat.TIFF: ".tif",
    SourceFormat.GEOJSON: ".geojson",
    SourceFormat.SHAPEFILE_ZIP: ".zip",
}

SNIFF_BYTES = 8192

_TIFF_MAGICS = (b"II*\x00", b"MM\x00*", b"II+\x00", b"MM\x00+")  # classic + BigTIFF


def sniff_format(head: bytes) -> SourceFormat | None:
    if head.startswith(b"%PDF-"):
        return SourceFormat.PDF
    if head.startswith(b"\xff\xd8\xff"):
        return SourceFormat.JPEG
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return SourceFormat.PNG
    if head[:4] in _TIFF_MAGICS:
        return SourceFormat.TIFF
    if head.startswith(b"PK\x03\x04"):
        return SourceFormat.SHAPEFILE_ZIP
    text = head.removeprefix(b"\xef\xbb\xbf").lstrip(b" \t\r\n")
    if text.startswith(b"{"):
        try:
            # The head may end mid-character; only the prefix needs to be valid UTF-8.
            text[: SNIFF_BYTES - 4].decode("utf-8")
        except UnicodeDecodeError:
            return None
        return SourceFormat.GEOJSON
    return None


@dataclass(frozen=True)
class DetectedFile:
    format: SourceFormat
    mime_type: str
    extension: str


def detect_file(filename: str, head: bytes) -> DetectedFile:
    ext = PurePosixPath(filename.replace("\\", "/")).suffix.lower()
    expected = EXTENSIONS.get(ext)
    if expected is None:
        allowed = ", ".join(sorted(EXTENSIONS))
        raise UnsupportedFileError(
            f"Unsupported file extension {ext or '(none)'!r}; allowed: {allowed}"
        )
    actual = sniff_format(head)
    if actual is None:
        raise UnsupportedFileError("File content is not a recognised map format")
    if actual is not expected:
        raise UnsupportedFileError(
            f"File content ({actual.value}) does not match its extension ({ext})"
        )
    return DetectedFile(actual, MIME_TYPES[actual], CANONICAL_EXTENSION[actual])


def safe_display_filename(filename: str) -> str:
    """Basename without control characters, for display/provenance only (never a path)."""
    name = PurePosixPath(filename.replace("\\", "/")).name
    cleaned = "".join(ch for ch in name if ch.isprintable()).strip()
    return (cleaned or "upload")[:255]


_SHAPEFILE_REQUIRED = (".shp", ".shx", ".dbf")
_SHAPEFILE_ALLOWED = {
    ".shp",
    ".shx",
    ".dbf",
    ".prj",
    ".cpg",
    ".qix",
    ".sbn",
    ".sbx",
    ".xml",
    ".qmd",
}
_MAX_COMPRESSION_RATIO = 200


def validate_shapefile_zip(
    path: Path, max_entries: int, max_uncompressed_bytes: int
) -> dict[str, Any]:
    """Check a Shapefile ZIP without extracting it. Returns facts for source_metadata."""
    try:
        zf = zipfile.ZipFile(path)
    except zipfile.BadZipFile as exc:
        raise UnsupportedFileError("Corrupt ZIP archive") from exc

    with zf:
        infos = zf.infolist()
        if len(infos) > max_entries:
            raise UnsupportedFileError(f"ZIP has too many entries (max {max_entries})")
        total = 0
        stems: dict[str, set[str]] = {}
        for info in infos:
            name = info.filename
            parts = PurePosixPath(name).parts
            if name.startswith(("/", "\\")) or "\\" in name or ".." in parts or ":" in name:
                raise UnsupportedFileError(f"Unsafe path in ZIP: {name!r}")
            if info.flag_bits & 0x1:
                raise UnsupportedFileError("Encrypted ZIP archives are not supported")
            if stat.S_ISLNK(info.external_attr >> 16):
                raise UnsupportedFileError("Symbolic links in ZIP are not allowed")
            if info.is_dir() or parts[0] == "__MACOSX" or parts[-1].startswith("."):
                continue
            total += info.file_size
            if total > max_uncompressed_bytes:
                raise UnsupportedFileError("ZIP expands beyond the allowed size")
            if info.compress_size and info.file_size / info.compress_size > _MAX_COMPRESSION_RATIO:
                raise UnsupportedFileError("Suspicious ZIP compression ratio")
            suffix = PurePosixPath(name).suffix.lower()
            if suffix not in _SHAPEFILE_ALLOWED:
                raise UnsupportedFileError(f"Unexpected file in Shapefile ZIP: {name!r}")
            stem = name[: -len(suffix)].lower()
            stems.setdefault(stem, set()).add(suffix)

    shp_stems = [s for s, exts in stems.items() if ".shp" in exts]
    if len(shp_stems) != 1:
        raise UnsupportedFileError(
            f"ZIP must contain exactly one .shp file (found {len(shp_stems)})"
        )
    stem = shp_stems[0]
    missing = [e for e in _SHAPEFILE_REQUIRED if e not in stems[stem]]
    if missing:
        raise UnsupportedFileError(
            f"Shapefile is missing required component(s): {', '.join(missing)}"
        )
    shp_member = next(i.filename for i in infos if i.filename.lower() == f"{stem}.shp")
    has_prj = ".prj" in stems[stem]
    return {
        "shapefile_member": shp_member,
        "has_prj": has_prj,
        "uncompressed_bytes": total,
        "warnings": [] if has_prj else ["No .prj file: the coordinate reference system is unknown"],
    }
