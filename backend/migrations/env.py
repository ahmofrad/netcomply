"""Alembic environment configured from application settings."""
from __future__ import annotations

from logging.config import fileConfig

import os

from alembic import context
from sqlalchemy import engine_from_config, pool

from app.core.config import get_settings
from app.models import Base

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

config.set_main_option("sqlalchemy.url", get_settings().database_url_sync)
target_metadata = Base.metadata


def run_migrations_offline() -> None:
    context.configure(
        url=config.get_main_option("sqlalchemy.url"),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        test_schema = os.environ.get("ALEMBIC_TEST_SCHEMA")
        schema_metadata = target_metadata
        if test_schema:
            from sqlalchemy import MetaData

            schema_metadata = MetaData(schema=test_schema)
            for table in target_metadata.tables.values():
                table.tometadata(schema_metadata)
        context.configure(
            connection=connection,
            target_metadata=schema_metadata,
            version_table_schema=test_schema,
        )
        with context.begin_transaction():
            if test_schema:
                connection.exec_driver_sql(f'CREATE SCHEMA IF NOT EXISTS "{test_schema}"')
                connection.exec_driver_sql(f'SET search_path TO "{test_schema}"')
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
