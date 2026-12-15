import os
import shutil
import tempfile
from pathlib import Path

from app.services.storage.base import StorageError, validate_key


class LocalStorage:
    """Filesystem storage for development and tests."""

    def __init__(self, root: str | Path) -> None:
        self._root = Path(root).resolve()
        self._root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        path = (self._root / validate_key(key)).resolve()
        if not path.is_relative_to(self._root):
            raise StorageError(f"Key escapes storage root: {key!r}")
        return path

    def put_file(self, key: str, source: Path, content_type: str) -> None:
        dest = self._path(key)
        dest.parent.mkdir(parents=True, exist_ok=True)
        # Copy to a temp file in the same directory then rename: readers never see partial files.
        fd, tmp = tempfile.mkstemp(dir=dest.parent, prefix=".upload-")
        try:
            with os.fdopen(fd, "wb") as out, source.open("rb") as src:
                shutil.copyfileobj(src, out, length=1024 * 1024)
            os.replace(tmp, dest)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise

    def download_to(self, key: str, destination: Path) -> None:
        src = self._path(key)
        if not src.is_file():
            raise StorageError(f"Object not found: {key!r}")
        shutil.copyfile(src, destination)

    def exists(self, key: str) -> bool:
        return self._path(key).is_file()

    def check(self) -> str | None:
        if not os.access(self._root, os.W_OK):
            raise StorageError("Storage root is not writable")
        return "local"
