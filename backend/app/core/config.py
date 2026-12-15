from functools import lru_cache
from itertools import pairwise
from typing import Literal

from pydantic import Field, PostgresDsn, RedisDsn, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Development-only sentinel (>= 32 bytes so HMAC works without warnings); rejected in production.
_INSECURE_DEFAULT_SECRET = "insecure-development-secret-change-me-in-production"  # noqa: S105


class GpsAccuracyThresholds(BaseSettings):
    """UX thresholds (metres) for device-reported GPS accuracy.

    These describe *GPS measurement* quality only. They say nothing about
    georeferencing or digitization accuracy of the cadastral map.
    """

    model_config = SettingsConfigDict(env_prefix="GPS_ACCURACY_")

    high_max_m: float = 5.0
    normal_max_m: float = 10.0
    caution_max_m: float = 20.0
    improve_max_m: float = 50.0

    @model_validator(mode="after")
    def _ascending(self) -> "GpsAccuracyThresholds":
        values = [self.high_max_m, self.normal_max_m, self.caution_max_m, self.improve_max_m]
        if values[0] <= 0 or any(a >= b for a, b in pairwise(values)):
            raise ValueError("GPS accuracy thresholds must be positive and strictly ascending")
        return self


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "UP Khasra GPS"
    app_version: str = "0.1.0"
    environment: Literal["development", "test", "production"] = "development"
    log_level: str = "INFO"
    log_json: bool = False

    database_url: PostgresDsn = Field(
        default=PostgresDsn("postgresql+psycopg://khasra:khasra@localhost:5432/khasra")
    )
    db_pool_size: int = 10
    db_max_overflow: int = 20
    db_pool_timeout_s: int = 30

    redis_url: RedisDsn = Field(default=RedisDsn("redis://localhost:6379/0"))

    secret_key: str = _INSECURE_DEFAULT_SECRET
    cors_origins: list[str] = ["http://localhost:5173", "http://localhost:8080"]

    health_check_timeout_s: float = 2.0

    # Projected CRS used for metric calculations when a map version does not specify one.
    # UTM 44N covers Saharanpur (~77.5°E). Configurable because UP spans zones 43N-44N.
    default_metric_crs: str = "EPSG:32644"

    gps_accuracy: GpsAccuracyThresholds = Field(default_factory=GpsAccuracyThresholds)

    # --- Authentication ---
    jwt_algorithm: Literal["HS256", "HS384", "HS512"] = "HS256"
    jwt_issuer: str = "up-khasra-gps"
    access_token_ttl_minutes: int = Field(default=30, ge=1, le=24 * 60)

    # --- Rate limiting (fixed window, Redis). Format: (max requests, window seconds) ---
    rate_limit_login: tuple[int, int] = (10, 60)
    rate_limit_upload: tuple[int, int] = (30, 3600)

    # --- Object storage ---
    storage_backend: Literal["local", "s3"] = "local"
    local_storage_path: str = "./data/storage"
    s3_endpoint_url: str | None = None
    s3_region: str = "us-east-1"
    s3_access_key: str | None = None
    s3_secret_key: str | None = None
    s3_bucket: str = "khasra-maps"

    # --- Map upload and processing ---
    max_upload_bytes: int = Field(default=200 * 1024 * 1024, ge=1024)
    # Shapefile ZIPs: guard against zip bombs and path traversal.
    max_zip_entries: int = 64
    max_zip_uncompressed_bytes: int = 1024 * 1024 * 1024
    # Reject rasters larger than this many pixels (decompression-bomb guard).
    max_raster_pixels: int = 600_000_000
    pdf_render_dpi: int = Field(default=300, ge=72, le=600)
    preview_max_size_px: int = Field(default=2048, ge=256, le=8192)
    gdal_timeout_s: int = 600
    max_import_features: int = Field(default=50_000, ge=1)
    # Automatic plot extraction: OCR binary (missing binary = shapes without numbers).
    tesseract_binary: str = "tesseract"
    # Origin allowed to call the Bhu-Naksha sync relay (the bookmarklet runs there).
    bhunaksha_origin: str = "https://upbhunaksha.gov.in"
    # OCR readings below this confidence (0-100) are kept only as hints.
    ocr_min_confidence: float = Field(default=60, ge=0, le=100)

    # --- Georeferencing acceptance thresholds (metres, in a metric projected CRS) ---
    # These gate *saving* a georeferencing; they are not a statement of cadastral accuracy.
    georef_max_rmse_m: float = Field(default=5.0, gt=0)
    georef_max_checkpoint_rmse_m: float = Field(default=10.0, gt=0)
    georef_min_check_points: int = Field(default=1, ge=0)
    georef_max_points: int = Field(default=200, ge=4)

    # --- Plot validation tolerances (geodesic square metres) ---
    validation_overlap_tolerance_sq_m: float = Field(default=1.0, ge=0)
    validation_gap_tolerance_sq_m: float = Field(default=1.0, ge=0)
    validation_outside_tolerance_sq_m: float = Field(default=1.0, ge=0)
    validation_min_plot_area_sq_m: float = Field(default=1.0, ge=0)
    validation_max_plot_area_sq_m: float = Field(default=5_000_000.0, gt=0)

    # --- Public read caching (seconds) ---
    public_cache_max_age_s: int = 60

    @model_validator(mode="after")
    def _reject_insecure_production_config(self) -> "Settings":
        if self.environment == "production":
            if self.secret_key == _INSECURE_DEFAULT_SECRET or len(self.secret_key) < 32:
                raise ValueError("SECRET_KEY must be set to a random value of >= 32 chars")
            if "*" in self.cors_origins:
                raise ValueError("Wildcard CORS origin is not allowed in production")
        if self.storage_backend == "s3" and not (self.s3_access_key and self.s3_secret_key):
            raise ValueError("S3_ACCESS_KEY and S3_SECRET_KEY are required for STORAGE_BACKEND=s3")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
