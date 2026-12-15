"""initial schema

Creates the full Milestone 1 schema. The villages -> map_versions FK is circular
(map_versions -> village_maps -> villages), so it is added after both tables exist.

Revision ID: 0001
Revises:
Create Date: 2026-11-28 15:12:17.252180

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from geoalchemy2 import Geometry
from sqlalchemy.dialects import postgresql

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


FK_CURRENT_VERSION = "fk_villages_current_published_version_id_map_versions"


def upgrade() -> None:
    # Managed PostgreSQL services may not pre-install PostGIS (the docker image does).
    op.execute("CREATE EXTENSION IF NOT EXISTS postgis")
    op.create_table(
        "roles",
        sa.Column("id", sa.SmallInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("name", sa.String(length=32), nullable=False),
        sa.Column("description", sa.String(length=255), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_roles")),
        sa.UniqueConstraint("name", name=op.f("uq_roles_name")),
    )
    op.create_table(
        "states",
        sa.Column("country", sa.String(length=64), nullable=False),
        sa.Column("code", sa.String(length=16), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("lgd_code", sa.String(length=16), nullable=True),
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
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
        sa.PrimaryKeyConstraint("id", name=op.f("pk_states")),
        sa.UniqueConstraint("country", "code", name=op.f("uq_states_country_code")),
    )
    op.create_table(
        "users",
        sa.Column("email", sa.String(length=254), nullable=False),
        sa.Column("full_name", sa.String(length=128), nullable=False),
        sa.Column("password_hash", sa.String(length=255), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("last_login_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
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
        sa.CheckConstraint("email = lower(email)", name=op.f("ck_users_email_lowercase")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_users")),
        sa.UniqueConstraint("email", name=op.f("uq_users_email")),
    )
    op.create_table(
        "audit_logs",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column(
            "occurred_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("actor_user_id", sa.UUID(), nullable=True),
        sa.Column("action", sa.String(length=64), nullable=False),
        sa.Column("entity_type", sa.String(length=64), nullable=False),
        sa.Column("entity_id", sa.String(length=64), nullable=True),
        sa.Column("before", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("after", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("ip_address", postgresql.INET(), nullable=True),
        sa.Column("user_agent", sa.String(length=512), nullable=True),
        sa.Column("request_id", sa.String(length=128), nullable=True),
        sa.ForeignKeyConstraint(
            ["actor_user_id"],
            ["users.id"],
            name=op.f("fk_audit_logs_actor_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_audit_logs")),
    )
    op.create_index(
        op.f("ix_audit_logs_actor_user_id"), "audit_logs", ["actor_user_id"], unique=False
    )
    op.create_index(
        "ix_audit_logs_entity", "audit_logs", ["entity_type", "entity_id"], unique=False
    )
    op.create_index("ix_audit_logs_occurred_at", "audit_logs", ["occurred_at"], unique=False)
    op.create_table(
        "districts",
        sa.Column("state_id", sa.UUID(), nullable=False),
        sa.Column("code", sa.String(length=16), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("lgd_code", sa.String(length=16), nullable=True),
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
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
            ["state_id"],
            ["states.id"],
            name=op.f("fk_districts_state_id_states"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_districts")),
        sa.UniqueConstraint("state_id", "code", name=op.f("uq_districts_state_id_code")),
    )
    op.create_index(op.f("ix_districts_state_id"), "districts", ["state_id"], unique=False)
    op.create_table(
        "user_roles",
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("role_id", sa.SmallInteger(), nullable=False),
        sa.ForeignKeyConstraint(
            ["role_id"], ["roles.id"], name=op.f("fk_user_roles_role_id_roles"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_user_roles_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("user_id", "role_id", name=op.f("pk_user_roles")),
    )
    op.create_table(
        "tehsils",
        sa.Column("district_id", sa.UUID(), nullable=False),
        sa.Column("code", sa.String(length=16), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("lgd_code", sa.String(length=16), nullable=True),
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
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
            ["district_id"],
            ["districts.id"],
            name=op.f("fk_tehsils_district_id_districts"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_tehsils")),
        sa.UniqueConstraint("district_id", "code", name=op.f("uq_tehsils_district_id_code")),
    )
    op.create_index(op.f("ix_tehsils_district_id"), "tehsils", ["district_id"], unique=False)
    op.create_geospatial_table(
        "villages",
        sa.Column("village_code", sa.String(length=64), nullable=False),
        sa.Column("tehsil_id", sa.UUID(), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("lgd_code", sa.String(length=16), nullable=True),
        sa.Column(
            "boundary",
            Geometry(
                geometry_type="MULTIPOLYGON",
                srid=4326,
                dimension=2,
                spatial_index=False,
                from_text="ST_GeomFromEWKT",
                name="geometry",
            ),
            nullable=True,
        ),
        sa.Column("boundary_source", sa.String(length=64), nullable=True),
        sa.Column(
            "onboarding_status",
            sa.Enum(
                "pending_map",
                "map_uploaded",
                "georeferencing",
                "digitizing",
                "validating",
                "published",
                "suspended",
                name="onboarding_status",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            server_default="pending_map",
            nullable=False,
        ),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("current_published_version_id", sa.UUID(), nullable=True),
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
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
            ["tehsil_id"],
            ["tehsils.id"],
            name=op.f("fk_villages_tehsil_id_tehsils"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_villages")),
        sa.UniqueConstraint("village_code", name=op.f("uq_villages_village_code")),
    )
    op.create_geospatial_index(
        "ix_villages_boundary",
        "villages",
        ["boundary"],
        unique=False,
        postgresql_using="gist",
        postgresql_ops={},
    )
    op.create_index(
        "ix_villages_published_active",
        "villages",
        ["id"],
        unique=False,
        postgresql_where=sa.text("is_active AND current_published_version_id IS NOT NULL"),
    )
    op.create_index(op.f("ix_villages_tehsil_id"), "villages", ["tehsil_id"], unique=False)
    op.create_table(
        "village_aliases",
        sa.Column("village_id", sa.UUID(), nullable=False),
        sa.Column("alias", sa.String(length=128), nullable=False),
        sa.Column("language", sa.String(length=16), nullable=True),
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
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
            name=op.f("fk_village_aliases_village_id_villages"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_village_aliases")),
        sa.UniqueConstraint(
            "village_id", "alias", name=op.f("uq_village_aliases_village_id_alias")
        ),
    )
    op.create_index(
        op.f("ix_village_aliases_village_id"), "village_aliases", ["village_id"], unique=False
    )
    op.create_table(
        "village_maps",
        sa.Column("village_id", sa.UUID(), nullable=False),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("sheet_reference", sa.String(length=128), nullable=True),
        sa.Column("source_authority", sa.String(length=255), nullable=True),
        sa.Column("source_description", sa.Text(), nullable=True),
        sa.Column("created_by", sa.UUID(), nullable=True),
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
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
            ["created_by"],
            ["users.id"],
            name=op.f("fk_village_maps_created_by_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["village_id"],
            ["villages.id"],
            name=op.f("fk_village_maps_village_id_villages"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_village_maps")),
    )
    op.create_index(
        op.f("ix_village_maps_village_id"), "village_maps", ["village_id"], unique=False
    )
    op.create_table(
        "map_versions",
        sa.Column("village_map_id", sa.UUID(), nullable=False),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column("original_file_key", sa.String(length=512), nullable=False),
        sa.Column("original_filename", sa.String(length=255), nullable=False),
        sa.Column("original_mime_type", sa.String(length=128), nullable=False),
        sa.Column("original_size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("original_sha256", sa.String(length=64), nullable=False),
        sa.Column("processed_raster_key", sa.String(length=512), nullable=True),
        sa.Column("georeferenced_raster_key", sa.String(length=512), nullable=True),
        sa.Column("source_crs", sa.String(length=64), nullable=True),
        sa.Column(
            "transformation_method",
            sa.Enum(
                "affine",
                name="transformation_method",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=True,
        ),
        sa.Column("transformation_params", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("georeference_rmse_m", sa.Double(), nullable=True),
        sa.Column("checkpoint_rmse_m", sa.Double(), nullable=True),
        sa.Column(
            "processing_status",
            sa.Enum(
                "uploaded",
                "converting",
                "converted",
                "georeferenced",
                "digitized",
                "failed",
                name="processing_status",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            server_default="uploaded",
            nullable=False,
        ),
        sa.Column(
            "validation_status",
            sa.Enum(
                "not_validated",
                "valid",
                "warnings",
                "invalid",
                name="validation_status",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            server_default="not_validated",
            nullable=False,
        ),
        sa.Column(
            "publication_status",
            sa.Enum(
                "draft",
                "published",
                "superseded",
                "withdrawn",
                name="publication_status",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            server_default="draft",
            nullable=False,
        ),
        sa.Column("validation_report", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("uploaded_by", sa.UUID(), nullable=True),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("published_by", sa.UUID(), nullable=True),
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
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
            ["published_by"],
            ["users.id"],
            name=op.f("fk_map_versions_published_by_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["uploaded_by"],
            ["users.id"],
            name=op.f("fk_map_versions_uploaded_by_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["village_map_id"],
            ["village_maps.id"],
            name=op.f("fk_map_versions_village_map_id_village_maps"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_map_versions")),
        sa.UniqueConstraint(
            "village_map_id",
            "version_number",
            name=op.f("uq_map_versions_village_map_id_version_number"),
        ),
    )
    op.create_index(
        op.f("ix_map_versions_original_sha256"), "map_versions", ["original_sha256"], unique=False
    )
    op.create_index(
        op.f("ix_map_versions_village_map_id"), "map_versions", ["village_map_id"], unique=False
    )
    op.create_geospatial_table(
        "khasra_plots",
        sa.Column("village_id", sa.UUID(), nullable=False),
        sa.Column("map_version_id", sa.UUID(), nullable=False),
        sa.Column("khasra_number", sa.String(length=64), nullable=False),
        sa.Column("khasra_number_normalized", sa.String(length=64), nullable=False),
        sa.Column(
            "geometry",
            Geometry(
                geometry_type="MULTIPOLYGON",
                srid=4326,
                dimension=2,
                spatial_index=False,
                from_text="ST_GeomFromEWKT",
                name="geometry",
                nullable=False,
            ),
            nullable=False,
        ),
        sa.Column("area_sq_m", sa.Double(), nullable=True),
        sa.Column(
            "digitization_method",
            sa.Enum(
                "manual",
                "ocr_assisted",
                "imported",
                name="digitization_method",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column(
            "validation_status",
            sa.Enum(
                "unverified",
                "verified",
                "invalid",
                name="plot_validation_status",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            server_default="unverified",
            nullable=False,
        ),
        sa.Column("verified_by", sa.UUID(), nullable=True),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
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
            ["map_version_id"],
            ["map_versions.id"],
            name=op.f("fk_khasra_plots_map_version_id_map_versions"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["verified_by"],
            ["users.id"],
            name=op.f("fk_khasra_plots_verified_by_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["village_id"],
            ["villages.id"],
            name=op.f("fk_khasra_plots_village_id_villages"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_khasra_plots")),
    )
    op.create_geospatial_index(
        "ix_khasra_plots_geometry",
        "khasra_plots",
        ["geometry"],
        unique=False,
        postgresql_using="gist",
        postgresql_ops={},
    )
    op.create_index(
        op.f("ix_khasra_plots_map_version_id"), "khasra_plots", ["map_version_id"], unique=False
    )
    op.create_index(
        "ix_khasra_plots_village_number",
        "khasra_plots",
        ["village_id", "khasra_number_normalized"],
        unique=False,
    )
    op.create_table(
        "map_control_points",
        sa.Column("map_version_id", sa.UUID(), nullable=False),
        sa.Column("label", sa.String(length=64), nullable=True),
        sa.Column("pixel_x", sa.Double(), nullable=False),
        sa.Column("pixel_y", sa.Double(), nullable=False),
        sa.Column("ground_x", sa.Double(), nullable=False),
        sa.Column("ground_y", sa.Double(), nullable=False),
        sa.Column("ground_crs", sa.String(length=64), nullable=False),
        sa.Column("is_check_point", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("residual_x", sa.Double(), nullable=True),
        sa.Column("residual_y", sa.Double(), nullable=True),
        sa.Column("residual_m", sa.Double(), nullable=True),
        sa.Column("created_by", sa.UUID(), nullable=True),
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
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
            ["created_by"],
            ["users.id"],
            name=op.f("fk_map_control_points_created_by_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["map_version_id"],
            ["map_versions.id"],
            name=op.f("fk_map_control_points_map_version_id_map_versions"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_map_control_points")),
    )
    op.create_index(
        op.f("ix_map_control_points_map_version_id"),
        "map_control_points",
        ["map_version_id"],
        unique=False,
    )
    op.create_table(
        "processing_jobs",
        sa.Column("job_type", sa.String(length=64), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "queued",
                "running",
                "succeeded",
                "failed",
                "cancelled",
                name="job_status",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            server_default="queued",
            nullable=False,
        ),
        sa.Column("progress", sa.SmallInteger(), server_default=sa.text("0"), nullable=False),
        sa.Column("map_version_id", sa.UUID(), nullable=True),
        sa.Column("village_id", sa.UUID(), nullable=True),
        sa.Column("celery_task_id", sa.String(length=64), nullable=True),
        sa.Column("params", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("result", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_by", sa.UUID(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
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
        sa.CheckConstraint(
            "progress BETWEEN 0 AND 100", name=op.f("ck_processing_jobs_progress_range")
        ),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["users.id"],
            name=op.f("fk_processing_jobs_created_by_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["map_version_id"],
            ["map_versions.id"],
            name=op.f("fk_processing_jobs_map_version_id_map_versions"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["village_id"],
            ["villages.id"],
            name=op.f("fk_processing_jobs_village_id_villages"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_processing_jobs")),
    )
    op.create_index(
        op.f("ix_processing_jobs_celery_task_id"),
        "processing_jobs",
        ["celery_task_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_processing_jobs_map_version_id"),
        "processing_jobs",
        ["map_version_id"],
        unique=False,
    )
    op.create_index(
        "ix_processing_jobs_status_created",
        "processing_jobs",
        ["status", "created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_processing_jobs_village_id"), "processing_jobs", ["village_id"], unique=False
    )
    op.create_table(
        "khasra_attributes",
        sa.Column("plot_id", sa.UUID(), nullable=False),
        sa.Column("key", sa.String(length=64), nullable=False),
        sa.Column("value", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("source", sa.String(length=255), nullable=True),
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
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
            ["plot_id"],
            ["khasra_plots.id"],
            name=op.f("fk_khasra_attributes_plot_id_khasra_plots"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_khasra_attributes")),
        sa.UniqueConstraint("plot_id", "key", name=op.f("uq_khasra_attributes_plot_id_key")),
    )
    op.create_index(
        op.f("ix_khasra_attributes_plot_id"), "khasra_attributes", ["plot_id"], unique=False
    )
    op.create_foreign_key(
        FK_CURRENT_VERSION,
        "villages",
        "map_versions",
        ["current_published_version_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint(FK_CURRENT_VERSION, "villages", type_="foreignkey")
    op.drop_index(op.f("ix_khasra_attributes_plot_id"), table_name="khasra_attributes")
    op.drop_table("khasra_attributes")
    op.drop_index(op.f("ix_processing_jobs_village_id"), table_name="processing_jobs")
    op.drop_index("ix_processing_jobs_status_created", table_name="processing_jobs")
    op.drop_index(op.f("ix_processing_jobs_map_version_id"), table_name="processing_jobs")
    op.drop_index(op.f("ix_processing_jobs_celery_task_id"), table_name="processing_jobs")
    op.drop_table("processing_jobs")
    op.drop_index(op.f("ix_map_control_points_map_version_id"), table_name="map_control_points")
    op.drop_table("map_control_points")
    op.drop_index("ix_khasra_plots_village_number", table_name="khasra_plots")
    op.drop_index(op.f("ix_khasra_plots_map_version_id"), table_name="khasra_plots")
    op.drop_geospatial_index(
        "ix_khasra_plots_geometry",
        table_name="khasra_plots",
        postgresql_using="gist",
        column_name="geometry",
    )
    op.drop_geospatial_table("khasra_plots")
    op.drop_index(op.f("ix_map_versions_village_map_id"), table_name="map_versions")
    op.drop_index(op.f("ix_map_versions_original_sha256"), table_name="map_versions")
    op.drop_table("map_versions")
    op.drop_index(op.f("ix_village_maps_village_id"), table_name="village_maps")
    op.drop_table("village_maps")
    op.drop_index(op.f("ix_village_aliases_village_id"), table_name="village_aliases")
    op.drop_table("village_aliases")
    op.drop_index(op.f("ix_villages_tehsil_id"), table_name="villages")
    op.drop_index(
        "ix_villages_published_active",
        table_name="villages",
        postgresql_where=sa.text("is_active AND current_published_version_id IS NOT NULL"),
    )
    op.drop_geospatial_index(
        "ix_villages_boundary",
        table_name="villages",
        postgresql_using="gist",
        column_name="boundary",
    )
    op.drop_geospatial_table("villages")
    op.drop_index(op.f("ix_tehsils_district_id"), table_name="tehsils")
    op.drop_table("tehsils")
    op.drop_table("user_roles")
    op.drop_index(op.f("ix_districts_state_id"), table_name="districts")
    op.drop_table("districts")
    op.drop_index("ix_audit_logs_occurred_at", table_name="audit_logs")
    op.drop_index("ix_audit_logs_entity", table_name="audit_logs")
    op.drop_index(op.f("ix_audit_logs_actor_user_id"), table_name="audit_logs")
    op.drop_table("audit_logs")
    op.drop_table("users")
    op.drop_table("states")
    op.drop_table("roles")
