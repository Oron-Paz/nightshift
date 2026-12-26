from pathlib import Path

from alembic import command
from alembic.config import Config


def config(database_url: str) -> Config:
    result = Config()
    result.set_main_option("script_location", str(Path(__file__).with_name("migrations")).replace("%", "%%"))
    result.set_main_option("file_template", "%%(rev)s_%%(slug)s")
    result.attributes["database_url"] = database_url
    return result


def upgrade(database_url: str) -> None:
    command.upgrade(config(database_url), "head")
