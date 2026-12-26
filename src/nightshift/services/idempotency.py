import hashlib
import json
from collections.abc import Callable
from datetime import datetime
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from nightshift import limits
from nightshift.errors import Conflict
from nightshift.models import Agent, IdempotencyRecord
from nightshift.services import validation


def run(
    session: Session,
    agent: Agent,
    key: str | None,
    request: dict[str, Any],
    action: Callable[[], str],
    *,
    now: datetime,
) -> str:
    """Run action once per agent and key. A retry with the same key returns the first response."""
    if key is None:
        return action()
    key = validation.text(key, "idempotency_key", limits.IDEMPOTENCY_KEY)
    request_hash = hashlib.sha256(json.dumps(request, sort_keys=True, default=str).encode()).hexdigest()
    session.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(f"{agent.id}:{key}", 0))))
    session.execute(
        delete(IdempotencyRecord).where(
            IdempotencyRecord.agent_id == agent.id,
            IdempotencyRecord.created_at < now - limits.IDEMPOTENCY_RETENTION,
        )
    )
    previous = session.get(IdempotencyRecord, (agent.id, key))
    if previous:
        if previous.request_hash != request_hash:
            raise Conflict("That idempotency_key was already used for a different request. Use a new key.")
        return previous.response
    response = action()
    session.add(
        IdempotencyRecord(agent_id=agent.id, key=key, request_hash=request_hash, response=response, created_at=now)
    )
    return response
