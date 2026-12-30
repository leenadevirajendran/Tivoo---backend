"""Alembic: migrations build the same tables as the models, and the baseline is safe on old databases."""
from __future__ import annotations

import re
from pathlib import Path

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext
from sqlalchemy import create_engine, inspect

from app.db.migrations_check import alembic_config, pending_migrations
from app.db.session import Base, import_all_models


def _upgrade(url: str) -> None:
    cfg = alembic_config()
    cfg.cmd_opts = type("Opts", (), {"x": [f"url={url}"]})()
    command.upgrade(cfg, "head")


def test_migrations_match_the_models(tmp_path):
    url = f"sqlite:///{tmp_path / 'fresh.db'}"
    _upgrade(url)
    import_all_models()
    engine = create_engine(url)
    with engine.connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn), Base.metadata)
    # A model changed without a migration: add one (see docs/VPS_DEPLOY.md).
    assert diff == []
    assert pending_migrations(engine) == []


def _baseline_tables() -> list[str]:
    baseline = next(Path(__file__).resolve().parents[1].glob("migrations/versions/*_0001_baseline.py"))
    return re.findall(r'_has_table\(bind, "([^"]+)"\)', baseline.read_text())


def test_baseline_keeps_an_existing_database(tmp_path):
    url = f"sqlite:///{tmp_path / 'old.db'}"
    engine = create_engine(url)
    import_all_models()
    # How the live database was made before Alembic: create_all of the tables that existed then.
    old = [Base.metadata.tables[name] for name in _baseline_tables()]
    assert len(old) == 37
    Base.metadata.create_all(engine, tables=old)
    with engine.begin() as conn:
        conn.exec_driver_sql("INSERT INTO gift_catalog (id, code, name, category, icon, animation_url, coin_cost, "
                             "diamond_value, tagline, sort_order, is_active, created_at) VALUES "
                             "('g1','rose','Rose','basic','r','',1,1,'',0,1,'2026-01-01')")
    assert pending_migrations(engine)  # behind before upgrading

    _upgrade(url)
    assert pending_migrations(engine) == []
    names = inspect(engine).get_table_names()
    assert "gift_catalog" in names and "admin_actions" in names  # later migrations ran
    with engine.connect() as conn:
        assert conn.exec_driver_sql("SELECT name FROM gift_catalog").scalar() == "Rose"
