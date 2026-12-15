"""Bhu-Naksha sync sessions and job type

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-04 02:00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JOB_CK = "ck_processing_jobs_job_type"
JOB_BASE = (
    "raster_conversion",
    "vector_inspection",
    "georeference",
    "plot_import",
    "plot_extraction",
)


def _job_types(values: tuple[str, ...]) -> None:
    op.drop_constraint(op.f(JOB_CK), "processing_jobs", type_="check")
    allowed = ", ".join(f"'{v}'" for v in values)
    op.create_check_constraint(op.f(JOB_CK), "processing_jobs", f"job_type IN ({allowed})")


def upgrade() -> None:
    _job_types((*JOB_BASE, "bhunaksha_sync"))
    op.create_table(
        "sync_sessions",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("village_id", sa.UUID(), nullable=False),
        sa.Column("map_version_id", sa.UUID(), nullable=True),
        sa.Column("token_sha256", sa.String(length=64), nullable=False),
        sa.Column("gis_code", sa.String(length=32), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "active",
                "done",
                "failed",
                name="sync_status",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            server_default="active",
            nullable=False,
        ),
        sa.Column("stage", sa.String(length=32), nullable=False),
        sa.Column("progress", sa.SmallInteger(), server_default=sa.text("0"), nullable=False),
        sa.Column("message", sa.Text(), nullable=True),
        sa.Column("state", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("report", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("created_by", sa.UUID(), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["village_id"],
            ["villages.id"],
            name=op.f("fk_sync_sessions_village_id_villages"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["map_version_id"],
            ["map_versions.id"],
            name=op.f("fk_sync_sessions_map_version_id_map_versions"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["users.id"],
            name=op.f("fk_sync_sessions_created_by_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_sync_sessions")),
        sa.UniqueConstraint("token_sha256", name=op.f("uq_sync_sessions_token_sha256")),
    )
    op.create_index(op.f("ix_sync_sessions_village_id"), "sync_sessions", ["village_id"])


def downgrade() -> None:
    op.drop_index(op.f("ix_sync_sessions_village_id"), table_name="sync_sessions")
    op.drop_table("sync_sessions")
    op.execute("DELETE FROM processing_jobs WHERE job_type = 'bhunaksha_sync'")
    _job_types(JOB_BASE)
