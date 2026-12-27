from alembic import context

from nightshift.db import Database
from nightshift.models import Base


def run_migrations() -> None:
    database = Database(context.config.attributes["database_url"])
    with database.engine.connect() as connection:
        context.configure(connection=connection, target_metadata=Base.metadata)
        with context.begin_transaction():
            context.run_migrations()
    database.dispose()


run_migrations()
