from pathlib import Path
from typing import TYPE_CHECKING

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

from app.services.storage.base import StorageError, validate_key

if TYPE_CHECKING:
    from mypy_boto3_s3.client import S3Client


class S3Storage:
    """S3-compatible storage (MinIO in docker-compose; AWS S3, Garage, SeaweedFS, ...)."""

    def __init__(
        self,
        bucket: str,
        access_key: str,
        secret_key: str,
        endpoint_url: str | None = None,
        region: str = "us-east-1",
    ) -> None:
        self._bucket = bucket
        self._client: S3Client = boto3.client(
            "s3",
            endpoint_url=endpoint_url,
            aws_access_key_id=access_key,
            aws_secret_access_key=secret_key,
            region_name=region,
            config=Config(
                signature_version="s3v4",
                s3={"addressing_style": "path"},  # required by MinIO
                retries={"max_attempts": 3, "mode": "standard"},
                connect_timeout=5,
                read_timeout=60,
            ),
        )

    def put_file(self, key: str, source: Path, content_type: str) -> None:
        self._client.upload_file(
            str(source),
            self._bucket,
            validate_key(key),
            ExtraArgs={"ContentType": content_type},
        )

    def download_to(self, key: str, destination: Path) -> None:
        try:
            self._client.download_file(self._bucket, validate_key(key), str(destination))
        except ClientError as exc:
            raise StorageError(f"Could not download {key!r}") from exc

    def exists(self, key: str) -> bool:
        try:
            self._client.head_object(Bucket=self._bucket, Key=validate_key(key))
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") in {"404", "NoSuchKey", "NotFound"}:
                return False
            raise
        return True

    def check(self) -> str | None:
        self._client.head_bucket(Bucket=self._bucket)
        return "s3"
