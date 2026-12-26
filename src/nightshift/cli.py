import argparse
import os

import uvicorn

from nightshift import migrate
from nightshift.app import create_app
from nightshift.config import Settings


def main() -> None:
    parser = argparse.ArgumentParser(prog="nightshift")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("migrate", help="create or upgrade the database schema")
    serve = commands.add_parser("serve", help="upgrade the schema, then run the server")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()

    settings = Settings()  # pyright: ignore[reportCallIssue]
    migrate.upgrade(settings.database_url)
    if args.command == "serve":
        uvicorn.run(
            create_app(settings),
            host=args.host,
            port=args.port,
            proxy_headers=True,
            forwarded_allow_ips=os.environ.get("NIGHTSHIFT_TRUSTED_PROXIES", "127.0.0.1"),
        )
