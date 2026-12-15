import os
import stat
import uuid
import zipfile
from pathlib import Path

import pytest

from app.core.errors import UnsupportedFileError
from app.models.enums import SourceFormat
from app.services.ingestion.file_validation import (
    detect_file,
    safe_display_filename,
    sniff_format,
    validate_shapefile_zip,
)
from app.services.storage import LocalStorage, S3Storage, StorageError, validate_key
from tests import synthetic_files as sf


@pytest.mark.parametrize(
    ("head", "expected"),
    [
        (b"%PDF-1.4", SourceFormat.PDF),
        (b"\xff\xd8\xff\xe0", SourceFormat.JPEG),
        (b"\x89PNG\r\n\x1a\n", SourceFormat.PNG),
        (b"II*\x00", SourceFormat.TIFF),
        (b"MM\x00*", SourceFormat.TIFF),
        (b"II+\x00", SourceFormat.TIFF),
        (b"PK\x03\x04", SourceFormat.SHAPEFILE_ZIP),
        (b'\xef\xbb\xbf  {"type": "FeatureCollection"', SourceFormat.GEOJSON),
        (b"<VRTDataset>", None),
        (b"GIF89a", None),
        (b"{\xff\xfe", None),
    ],
)
def test_sniff_format(head: bytes, expected: SourceFormat | None) -> None:
    assert sniff_format(head) is expected


def test_detect_requires_matching_extension() -> None:
    assert detect_file("Map.JPEG", b"\xff\xd8\xff").extension == ".jpg"
    with pytest.raises(UnsupportedFileError, match="does not match"):
        detect_file("map.pdf", b"\xff\xd8\xff")


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("C:\\maps\\sheet 1.pdf", "sheet 1.pdf"),
        ("../../x.png", "x.png"),
        ("\x00\x1b.png", ".png"),
        ("", "upload"),
    ],
)
def test_safe_display_filename(raw: str, expected: str) -> None:
    assert safe_display_filename(raw) == expected


def _zip(tmp_path: Path, entries: dict[str, bytes], *, symlink: str | None = None) -> Path:
    path = tmp_path / f"{uuid.uuid4().hex}.zip"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
        if symlink:
            info = zipfile.ZipInfo(symlink)
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
            zf.writestr(info, "/etc/passwd")
    return path


SHP = {"a.shp": b"x", "a.shx": b"x", "a.dbf": b"x"}


def test_valid_shapefile_zip(tmp_path: Path) -> None:
    facts = validate_shapefile_zip(sf.shapefile_zip(tmp_path / "s.zip"), 64, 10**9)
    assert facts["shapefile_member"] == "plots.shp"
    assert facts["has_prj"] is True
    assert facts["warnings"] == []


@pytest.mark.parametrize(
    ("entries", "symlink", "message"),
    [
        ({**SHP, "../evil.prj": b"x"}, None, "Unsafe path"),
        ({**SHP, "/abs.prj": b"x"}, None, "Unsafe path"),
        (SHP, "a.prj", "Symbolic links"),
        ({"a.shp": b"x", "a.shx": b"x"}, None, "missing required"),
        ({**SHP, "b.shp": b"x", "b.shx": b"x", "b.dbf": b"x"}, None, "exactly one .shp"),
        ({**SHP, "run.sh": b"x"}, None, "Unexpected file"),
        ({"a.shp": b"\x00" * 1_000_000, "a.shx": b"x", "a.dbf": b"x"}, None, "compression ratio"),
    ],
)
def test_unsafe_or_incomplete_zips_rejected(
    tmp_path: Path, entries: dict[str, bytes], symlink: str | None, message: str
) -> None:
    with pytest.raises(UnsupportedFileError, match=message):
        validate_shapefile_zip(_zip(tmp_path, entries, symlink=symlink), 64, 10**9)


def test_zip_limits(tmp_path: Path) -> None:
    path = _zip(tmp_path, {**SHP, "a.prj": b"x" * 100})
    with pytest.raises(UnsupportedFileError, match="too many entries"):
        validate_shapefile_zip(path, 2, 10**9)
    with pytest.raises(UnsupportedFileError, match="expands beyond"):
        validate_shapefile_zip(path, 64, 50)


def test_macos_metadata_is_ignored(tmp_path: Path) -> None:
    path = _zip(tmp_path, {**SHP, "__MACOSX/._a.shp": b"x", ".DS_Store": b"x"})
    assert validate_shapefile_zip(path, 64, 10**9)["shapefile_member"] == "a.shp"


def test_corrupt_zip(tmp_path: Path) -> None:
    path = tmp_path / "x.zip"
    path.write_bytes(b"PK\x03\x04garbage")
    with pytest.raises(UnsupportedFileError, match="Corrupt"):
        validate_shapefile_zip(path, 64, 10**9)


# ---------------------------------------------------------------- storage
@pytest.mark.parametrize(
    "key", ["../x", "/abs", "a/../b", "A/upper", "a//b", "a/b/", "", "a b", "x" * 513]
)
def test_invalid_storage_keys(key: str) -> None:
    with pytest.raises(StorageError):
        validate_key(key)


def test_local_storage_roundtrip(tmp_path: Path) -> None:
    store = LocalStorage(tmp_path / "root")
    src = tmp_path / "src.bin"
    src.write_bytes(b"payload")

    store.put_file("villages/x/original/abc.pdf", src, "application/pdf")

    assert store.exists("villages/x/original/abc.pdf")
    assert not store.exists("villages/x/original/missing.pdf")
    out = tmp_path / "out.bin"
    store.download_to("villages/x/original/abc.pdf", out)
    assert out.read_bytes() == b"payload"
    assert store.check() == "local"
    assert not any(p.name.startswith(".upload-") for p in (tmp_path / "root").rglob("*"))
    with pytest.raises(StorageError):
        store.download_to("villages/x/original/missing.pdf", out)


@pytest.mark.skipif(
    not os.environ.get("TEST_S3_ENDPOINT"),
    reason="TEST_S3_ENDPOINT not set (S3 integration test needs MinIO)",
)
def test_s3_storage_roundtrip_against_minio(tmp_path: Path) -> None:
    store = S3Storage(
        bucket=os.environ["TEST_S3_BUCKET"],
        access_key=os.environ["TEST_S3_ACCESS_KEY"],
        secret_key=os.environ["TEST_S3_SECRET_KEY"],
        endpoint_url=os.environ["TEST_S3_ENDPOINT"],
    )
    key = f"tests/{uuid.uuid4().hex}/original.bin"
    src = tmp_path / "src.bin"
    src.write_bytes(b"s3 payload")

    assert store.check() == "s3"
    assert not store.exists(key)
    try:
        store.put_file(key, src, "application/octet-stream")
        assert store.exists(key)
        out = tmp_path / "out.bin"
        store.download_to(key, out)
        assert out.read_bytes() == b"s3 payload"
        with pytest.raises(StorageError):
            store.download_to(f"tests/{uuid.uuid4().hex}/missing", out)
    finally:
        # The storage API deliberately has no delete (originals are write-once); clean up directly.
        store._client.delete_object(Bucket=os.environ["TEST_S3_BUCKET"], Key=key)
