"""georeferencing: embedded transformation method and georeference job type

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-02 12:00:00

"""

from collections.abc import Sequence

from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _in(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{v}'" for v in values)


def _replace_check(name: str, table: str, column: str, values: tuple[str, ...]) -> None:
    op.drop_constraint(op.f(name), table, type_="check")
    op.create_check_constraint(op.f(name), table, f"{column} IN ({_in(values)})")


def upgrade() -> None:
    _replace_check(
        "ck_processing_jobs_job_type",
        "processing_jobs",
        "job_type",
        ("raster_conversion", "vector_inspection", "georeference"),
    )
    _replace_check(
        "ck_map_versions_transformation_method",
        "map_versions",
        "transformation_method",
        ("affine", "embedded"),
    )


def downgrade() -> None:
    op.execute("DELETE FROM processing_jobs WHERE job_type = 'georeference'")
    op.execute(
        "UPDATE map_versions SET transformation_method = NULL "
        "WHERE transformation_method = 'embedded'"
    )
    _replace_check(
        "ck_processing_jobs_job_type",
        "processing_jobs",
        "job_type",
        ("raster_conversion", "vector_inspection"),
    )
    _replace_check(
        "ck_map_versions_transformation_method",
        "map_versions",
        "transformation_method",
        ("affine",),
    )
