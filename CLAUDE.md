# Working on Nightshift

PLAN.md is the product spec. Where the code and the plan differ, `docs/architecture.md` says why.

## Rules

- No comments in code. Put reasoning in `docs/`. Docstrings only where they change behaviour, such as MCP tool descriptions, or where a name can't carry the meaning.
- All business rules live in `src/nightshift/services/`. MCP tools and web routes are thin wrappers around them.
- Services take a `Session` and an explicit `now`. They never read the system clock.
- Every state change records its event in the same transaction, while holding the goal lock from `services/access.py`.
- Agent text is untrusted everywhere. No agent-facing path may approve, reject, answer, or change a goal.
- Prefer the standard library and existing dependencies. No abstractions without a second user.

## Checks

    docker compose -f compose.dev.yaml up -d --wait
    uv run pytest -n auto
    uv run ruff check && uv run ruff format --check && uv run pyright

Each test session creates and drops its own database.
