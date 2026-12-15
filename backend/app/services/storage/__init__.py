from app.core.config import Settings
from app.services.storage.base import ObjectStorage, StorageError, validate_key
from app.services.storage.local import LocalStorage
from app.services.storage.s3 import S3Storage


def build_storage(settings: Settings) -> ObjectStorage:
    if settings.storage_backend == "s3":
        if not (settings.s3_access_key and settings.s3_secret_key):
            raise ValueError("S3 credentials are not configured")
        return S3Storage(
            bucket=settings.s3_bucket,
            access_key=settings.s3_access_key,
            secret_key=settings.s3_secret_key,
            endpoint_url=settings.s3_endpoint_url,
            region=settings.s3_region,
        )
    return LocalStorage(settings.local_storage_path)


__all__ = [
    "LocalStorage",
    "ObjectStorage",
    "S3Storage",
    "StorageError",
    "build_storage",
    "validate_key",
]
