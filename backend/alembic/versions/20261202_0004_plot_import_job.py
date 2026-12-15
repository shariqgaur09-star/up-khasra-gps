"""plot import job type

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-02 13:00:00

"""

from collections.abc import Sequence

from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NAME = "ck_processing_jobs_job_type"
BASE = ("raster_conversion", "vector_inspection", "georeference")


def _set(values: tuple[str, ...]) -> None:
    op.drop_constraint(op.f(NAME), "processing_jobs", type_="check")
    allowed = ", ".join(f"'{v}'" for v in values)
    op.create_check_constraint(op.f(NAME), "processing_jobs", f"job_type IN ({allowed})")


def upgrade() -> None:
    _set((*BASE, "plot_import"))


def downgrade() -> None:
    op.execute("DELETE FROM processing_jobs WHERE job_type = 'plot_import'")
    _set(BASE)
