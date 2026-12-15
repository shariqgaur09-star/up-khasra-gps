import uuid

import pytest
from alembic import command
from sqlalchemy import Engine, create_engine, text

from tests.conftest import alembic_config, create_scratch_database, drop_database

REQUIRED_TABLES = {
    "states",
    "districts",
    "tehsils",
    "villages",
    "village_aliases",
    "village_maps",
    "map_versions",
    "map_control_points",
    "khasra_plots",
    "khasra_attributes",
    "processing_jobs",
    "users",
    "roles",
    "audit_logs",
}


def _indexes(engine: Engine) -> dict[str, str]:
    with engine.connect() as conn:
        rows = conn.execute(
            text("SELECT indexname, indexdef FROM pg_indexes WHERE schemaname = 'public'")
        )
        return {r.indexname: r.indexdef for r in rows}


def test_all_required_tables_exist(engine: Engine) -> None:
    with engine.connect() as conn:
        tables = set(
            conn.execute(
                text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
            ).scalars()
        )
    assert tables >= REQUIRED_TABLES


@pytest.mark.parametrize(
    ("index", "column"),
    [("ix_villages_boundary", "boundary"), ("ix_khasra_plots_geometry", "geometry")],
)
def test_spatial_gist_indexes(engine: Engine, index: str, column: str) -> None:
    indexdef = _indexes(engine)[index]
    assert "USING gist" in indexdef
    assert f"({column})" in indexdef


def test_btree_indexes_for_village_id_and_khasra_number(engine: Engine) -> None:
    idx = _indexes(engine)
    assert "UNIQUE" in idx["uq_villages_village_code"]
    assert "(village_id, khasra_number_normalized)" in idx["ix_khasra_plots_village_number"]


def test_geometry_columns_are_multipolygon_4326(engine: Engine) -> None:
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT f_table_name, f_geometry_column, srid, type FROM geometry_columns "
                "WHERE f_table_schema = 'public'"
            )
        ).all()
    assert {(r[0], r[1], r[2], r[3]) for r in rows} == {
        ("villages", "boundary", 4326, "MULTIPOLYGON"),
        ("khasra_plots", "geometry", 4326, "MULTIPOLYGON"),
    }


def test_models_and_migrations_are_in_sync(database_url: str) -> None:
    """Fails if a model was changed without a matching Alembic migration."""
    command.check(alembic_config(database_url))


def test_downgrade_to_base_and_upgrade_again(base_database_url: str) -> None:
    name = f"khasra_mig_{uuid.uuid4().hex[:8]}"
    url = create_scratch_database(base_database_url, name)
    try:
        cfg = alembic_config(url)
        command.upgrade(cfg, "head")
        command.downgrade(cfg, "base")
        eng = create_engine(url)
        with eng.connect() as conn:
            remaining = set(
                conn.execute(
                    text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
                ).scalars()
            )
        eng.dispose()
        assert remaining & REQUIRED_TABLES == set()
        command.upgrade(cfg, "head")
    finally:
        drop_database(base_database_url, name)
