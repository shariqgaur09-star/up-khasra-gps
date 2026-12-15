"""automatic plot extraction job type and digitization method

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-02 16:00:00

"""

from collections.abc import Sequence

from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JOB_CK = "ck_processing_jobs_job_type"
JOB_BASE = ("raster_conversion", "vector_inspection", "georeference", "plot_import")
METHOD_CK = "ck_khasra_plots_digitization_method"
METHOD_BASE = ("manual", "ocr_assisted", "imported")


def _set(table: str, name: str, column: str, values: tuple[str, ...]) -> None:
    op.drop_constraint(op.f(name), table, type_="check")
    allowed = ", ".join(f"'{v}'" for v in values)
    op.create_check_constraint(op.f(name), table, f"{column} IN ({allowed})")


def upgrade() -> None:
    _set("processing_jobs", JOB_CK, "job_type", (*JOB_BASE, "plot_extraction"))
    _set("khasra_plots", METHOD_CK, "digitization_method", (*METHOD_BASE, "auto_extracted"))


def downgrade() -> None:
    op.execute(
        "UPDATE khasra_plots SET digitization_method = 'manual' "
        "WHERE digitization_method = 'auto_extracted'"
    )
    _set("khasra_plots", METHOD_CK, "digitization_method", METHOD_BASE)
    op.execute("DELETE FROM processing_jobs WHERE job_type = 'plot_extraction'")
    _set("processing_jobs", JOB_CK, "job_type", JOB_BASE)
