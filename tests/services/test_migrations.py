from collections.abc import Iterator
from uuid import uuid4

import psycopg
import pytest
from alembic import command
from psycopg import sql
from sqlalchemy import create_engine, inspect, make_url, text

from nightshift import migrate
from nightshift.models import Base

SCHEMA = text("""
SELECT conrelid::regclass::text, conname, pg_get_constraintdef(oid) FROM pg_constraint
WHERE connamespace = 'public'::regnamespace AND conrelid <> 0
UNION ALL
SELECT tablename, indexname, indexdef FROM pg_indexes WHERE schemaname = 'public'
""")


@pytest.fixture
def empty_database(database_url: str) -> Iterator[str]:
    name = f"nightshift_test_{uuid4().hex}"
    admin = make_url(database_url).set(drivername="postgresql").render_as_string(hide_password=False)
    with psycopg.connect(admin, autocommit=True) as connection:
        connection.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    yield make_url(database_url).set(database=name).render_as_string(hide_password=False)
    with psycopg.connect(admin, autocommit=True) as connection:
        connection.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))


def schema(url: str) -> set[tuple[str, str, str]]:
    engine = create_engine(url)
    with engine.connect() as connection:
        rows = {(row[0], row[1], row[2]) for row in connection.execute(SCHEMA) if row[0] != "alembic_version"}
    engine.dispose()
    return rows


def test_models_match_the_migrations(database_url, empty_database):
    command.check(migrate.config(database_url))
    engine = create_engine(empty_database)
    Base.metadata.create_all(engine)
    engine.dispose()
    assert schema(database_url) == schema(empty_database)


def test_downgrade_and_upgrade_round_trip(empty_database):
    migrate.upgrade(empty_database)
    before = schema(empty_database)
    command.downgrade(migrate.config(empty_database), "base")
    engine = create_engine(empty_database)
    assert inspect(engine).get_table_names() == ["alembic_version"]
    engine.dispose()
    migrate.upgrade(empty_database)
    assert schema(empty_database) == before
