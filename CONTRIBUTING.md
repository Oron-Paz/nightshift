# Contributing

For anything larger than a small fix, open an issue first, so we can agree on the approach.

## Set up

You need [uv](https://docs.astral.sh/uv/) and Docker.

```sh
uv sync
docker compose -f compose.dev.yaml up -d --wait
uv run pytest -n auto
```

This starts a Postgres database for development on port 54329. Each test session creates its own database and removes it.

## Before you open a pull request

```sh
uv run pytest -n auto
uv run ruff check && uv run ruff format --check && uv run pyright
```

## Rules

- Read [docs/architecture.md](docs/architecture.md) before you change `services/` or `brief/`.
- Put business rules in `src/nightshift/services/`. Tools and web routes stay thin.
- Record an event in the same transaction as every change, while holding the goal lock.
- Never let an agent approve, reject, answer or change a goal.
- Don't write comments in code. Use clear names, and explain reasons in `docs/`.
- Add a test for every change in behavior. Use the fake clock, never the real time.
- Avoid new dependencies.

If you change what a tool says or what a brief contains, include an example of the new text in the pull request. Agents
act on those words.

## Agent guides

The guides in [docs/agents/](docs/agents/README.md) need people who have tried them. Say which plan you used, the date,
and whether a scheduled run worked without a tap. Link official documentation where it exists. Never include a token.
