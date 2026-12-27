import argparse
import asyncio
import logging
from datetime import UTC

from pydantic import SecretStr

from nightshift.config import Settings
from nightshift.db import Database
from tests.conftest import SERVER_URL

from .temporary_database import temporary_database
from .world import Outcome, Scenario, World


def summary(outcome: Outcome) -> str:
    finished = f"finished {outcome.finished_at.astimezone(UTC):%a %H:%M} UTC" if outcome.finished_at else "not finished"
    return (
        f"\nGoal {finished}. {len(outcome.shifts)} wake-ups, {sum(s.crashed for s in outcome.shifts)} crashes, "
        f"{len(outcome.calls)} calls, {len(outcome.history)} events, "
        f"{len(outcome.events('task_done'))} tasks done, {len(outcome.events('lease_expired'))} claims taken over, "
        f"longest brief about {outcome.longest_brief:.0f} tokens."
    )


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m tests.simulation", description="Watch three agents finish a goal.")
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--days", type=int, default=10)
    parser.add_argument("--wordiness", type=int, default=0, help="how much filler the agents write, 0 to 90")
    args = parser.parse_args()

    logging.disable(logging.INFO)
    with temporary_database(SERVER_URL) as url:
        settings = Settings(
            _env_file=None,  # pyright: ignore[reportCallIssue]
            database_url=url,
            owner_password=SecretStr("simulated owner"),
            secret_key=SecretStr("s" * 32),
        )
        database = Database(url)
        scenario = Scenario(seed=args.seed, days=args.days, wordiness=args.wordiness)
        outcome = asyncio.run(World(scenario, settings, database, echo=print).run())
        database.dispose()
        print(summary(outcome))


if __name__ == "__main__":
    main()
