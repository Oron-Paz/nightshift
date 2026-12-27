import argparse
import os
import sys

import uvicorn
from pydantic import ValidationError
from sqlalchemy.exc import ArgumentError, OperationalError

from nightshift import migrate
from nightshift.app import create_app
from nightshift.config import Settings

SHUTDOWN_SECONDS = 5


def main() -> None:
    parser = argparse.ArgumentParser(prog="nightshift")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("migrate", help="create or upgrade the database schema")
    serve = commands.add_parser("serve", help="upgrade the schema, then run the server")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()

    settings = load_settings()
    upgrade_database(settings.database_url)
    if args.command == "serve":
        uvicorn.run(
            create_app(settings),
            host=args.host,
            port=args.port,
            workers=1,
            proxy_headers=True,
            forwarded_allow_ips=os.environ.get("NIGHTSHIFT_TRUSTED_PROXIES", "127.0.0.1"),
            timeout_graceful_shutdown=SHUTDOWN_SECONDS,
        )


def load_settings() -> Settings:
    try:
        return Settings()  # pyright: ignore[reportCallIssue]
    except ValidationError as error:
        problems = [f"  NIGHTSHIFT_{str(item['loc'][0]).upper()}: {item['msg']}" for item in error.errors()]
        sys.exit("\n".join(["NightShift can't start. Fix these settings:", *problems]))


def upgrade_database(database_url: str) -> None:
    try:
        migrate.upgrade(database_url)
    except ArgumentError:
        sys.exit("NightShift can't start. NIGHTSHIFT_DATABASE_URL is not a valid database URL.")
    except OperationalError as error:
        sys.exit(f"NightShift can't use the database in NIGHTSHIFT_DATABASE_URL:\n{error.orig}")
