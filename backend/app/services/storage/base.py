"""Object storage abstraction.

Keys are always generated server-side (never from user-supplied filenames) and are
validated again here as defence in depth. Originals are write-once: the API exposes
no way to overwrite or delete them.
"""

import re
from pathlib import Path
from typing import Protocol

_KEY_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*(/[a-z0-9][a-z0-9._-]*)*$")


class StorageError(Exception):
    pass


def validate_key(key: str) -> str:
    if len(key) > 512 or not _KEY_RE.fullmatch(key) or ".." in key.split("/"):
        raise StorageError(f"Invalid storage key: {key!r}")
    return key


class ObjectStorage(Protocol):
    def put_file(self, key: str, source: Path, content_type: str) -> None: ...

    def download_to(self, key: str, destination: Path) -> None: ...

    def exists(self, key: str) -> bool: ...

    def check(self) -> str | None:
        """Raise if storage is unreachable; optionally return a detail string."""
        ...
