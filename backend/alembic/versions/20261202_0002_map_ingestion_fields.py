"""map ingestion fields

Adds the sniffed source format, GDAL-derived source metadata and preview key to
map_versions, and constrains processing_jobs.job_type to known job types.

map_versions could not receive rows before this revision (no upload API existed),
so adding a NOT NULL column without a default is safe.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-02 10:33:56.432645

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SOURCE_FORMATS = ("pdf", "jpeg", "png", "tiff", "geojson", "shapefile_zip")
JOB_TYPES = ("raster_conversion", "vector_inspection")


def _in(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{v}'" for v in values)


def upgrade() -> None:
    op.add_column("map_versions", sa.Column("source_format", sa.String(32), nullable=False))
    op.create_check_constraint(
        op.f("ck_map_versions_source_format"),
        "map_versions",
        f"source_format IN ({_in(SOURCE_FORMATS)})",
    )
    op.add_column(
        "map_versions",
        sa.Column("source_metadata", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column("map_versions", sa.Column("preview_key", sa.String(length=512), nullable=True))

    op.alter_column(
        "processing_jobs",
        "job_type",
        existing_type=sa.VARCHAR(length=64),
        type_=sa.String(32),
        existing_nullable=False,
    )
    op.create_check_constraint(
        op.f("ck_processing_jobs_job_type"), "processing_jobs", f"job_type IN ({_in(JOB_TYPES)})"
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_processing_jobs_job_type"), "processing_jobs", type_="check")
    op.alter_column(
        "processing_jobs",
        "job_type",
        existing_type=sa.String(32),
        type_=sa.VARCHAR(length=64),
        existing_nullable=False,
    )
    op.drop_column("map_versions", "preview_key")
    op.drop_column("map_versions", "source_metadata")
    op.drop_constraint(op.f("ck_map_versions_source_format"), "map_versions", type_="check")
    op.drop_column("map_versions", "source_format")
