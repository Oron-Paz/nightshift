import base64
import hashlib
import hmac
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from nightshift.errors import Invalid, NotFound
from nightshift.models import Agent, OAuthClient, OAuthGrant
from nightshift.services import agents
from nightshift.services.agents import hash_secret

REQUEST_LIFETIME = timedelta(minutes=10)
CODE_LIFETIME = timedelta(minutes=5)
ACCESS_LIFETIME = timedelta(hours=1)
REFRESH_LIFETIME = timedelta(days=30)
REFRESH_RETRY = timedelta(minutes=1)

MAX_UNUSED_CLIENTS = 100
UNUSED_CLIENT_LIFETIME = timedelta(days=7)
UNUSED_CLIENT_LIFETIME_WHEN_FULL = timedelta(hours=1)
CLEANUP_LOCK = 0x6F61757468


class GrantKind(StrEnum):
    REQUEST = "request"
    CODE = "code"
    ACCESS = "access"
    REFRESH = "refresh"


@dataclass(frozen=True)
class Tokens:
    access_token: str
    refresh_token: str


def agent_for_access_token(session: Session, token: str, *, now: datetime, resource: str | None = None) -> Agent | None:
    query = (
        select(Agent)
        .join(OAuthGrant, OAuthGrant.agent_id == Agent.id)
        .where(
            OAuthGrant.secret_hash == hash_secret(token),
            OAuthGrant.kind == GrantKind.ACCESS,
            OAuthGrant.expires_at > now,
            Agent.revoked_at.is_(None),
        )
    )
    if resource is not None:
        query = query.where(OAuthGrant.data["resource"].astext == resource)
    agent = session.scalar(query)
    if agent:
        agents.mark_seen(agent, now=now)
    return agent


def find_client(session: Session, client_id: str) -> OAuthClient | None:
    return None if "\x00" in client_id else session.get(OAuthClient, client_id)


def is_approved(client: OAuthClient) -> bool:
    return "approved" in client.data


def register_client(session: Session, data: dict[str, Any], *, now: datetime) -> OAuthClient | None:
    _lock_cleanup(session)
    for lifetime in (UNUSED_CLIENT_LIFETIME, UNUSED_CLIENT_LIFETIME_WHEN_FULL):
        _delete_unused_clients(session, before=now - lifetime)
        if _count_unused_clients(session) < MAX_UNUSED_CLIENTS:
            client = OAuthClient(client_id=f"nsc_{secrets.token_urlsafe(24)}", data=data, created_at=now)
            session.add(client)
            session.flush()
            return client
    return None


def remember_client(session: Session, client_id: str, data: dict[str, Any], *, now: datetime) -> None:
    _lock_cleanup(session)
    statement = insert(OAuthClient).values(client_id=client_id, data=data, created_at=now)
    session.execute(
        statement.on_conflict_do_update(
            index_elements=[OAuthClient.client_id],
            set_={"data": OAuthClient.data.op("||")(statement.excluded.data), "created_at": now},
        )
    )


def start_request(session: Session, client_id: str, data: dict[str, Any], *, now: datetime) -> str:
    _lock_cleanup(session)
    session.execute(delete(OAuthGrant).where(OAuthGrant.agent_id.is_(None), OAuthGrant.expires_at <= now))
    if session.get(OAuthClient, client_id) is None:
        raise NotFound("This app's registration expired. Remove the connection in the app and add it again.")
    secret = _add_grant(session, GrantKind.REQUEST, uuid4(), client_id, None, data, now + REQUEST_LIFETIME)
    _delete_unused_clients(session, before=now - UNUSED_CLIENT_LIFETIME)
    return secret


def requested_redirect(session: Session, secret: str, *, now: datetime) -> str:
    return _find_request(session, secret, now=now).data["redirect_uri"]


def approve_request(session: Session, secret: str, agent_id: UUID, *, now: datetime) -> tuple[dict[str, Any], str]:
    agent = _lock_agent(session, agent_id)
    if agent is None or agent.revoked_at:
        raise Invalid("Choose an active agent.")
    request = _take_request(session, secret, now=now)
    client = session.get_one(OAuthClient, request.client_id, with_for_update=True)
    client.data = client.data | {"approved": True}
    data = {key: request.data[key] for key in ("redirect_uri", "code_challenge", "resource")}
    code = _add_grant(session, GrantKind.CODE, uuid4(), request.client_id, agent.id, data, now + CODE_LIFETIME)
    return request.data, code


def deny_request(session: Session, secret: str, *, now: datetime) -> dict[str, Any]:
    return _take_request(session, secret, now=now).data


def redeem_code(
    session: Session,
    code: str,
    *,
    client_id: str,
    verifier: str,
    redirect_uri: str | None,
    resource: str,
    now: datetime,
) -> Tokens | None:
    grant = _usable_grant(session, GrantKind.CODE, code, client_id=client_id, resource=resource, now=now)
    if grant is None or redirect_uri not in (None, grant.data["redirect_uri"]):
        return None
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=")
    if not hmac.compare_digest(challenge, grant.data["code_challenge"].encode()):
        return None
    return _exchange(session, grant, now=now)


def refresh(session: Session, token: str, *, client_id: str, resource: str, now: datetime) -> Tokens | None:
    grant = _usable_grant(session, GrantKind.REFRESH, token, client_id=client_id, resource=resource, now=now)
    return _exchange(session, grant, now=now) if grant else None


def revoke_token(session: Session, token: str, *, client_id: str) -> None:
    grant = session.get(OAuthGrant, hash_secret(token))
    if grant is None or grant.client_id != client_id or grant.agent_id is None:
        return
    _lock_agent(session, grant.agent_id)
    if grant.kind == GrantKind.REFRESH:
        _delete_family(session, grant.family_id)
    elif grant.kind == GrantKind.ACCESS:
        session.execute(delete(OAuthGrant).where(OAuthGrant.secret_hash == grant.secret_hash))


def _usable_grant(
    session: Session, kind: GrantKind, secret: str, *, client_id: str, resource: str, now: datetime
) -> OAuthGrant | None:
    query = select(OAuthGrant).where(
        OAuthGrant.secret_hash == hash_secret(secret), OAuthGrant.kind == kind, OAuthGrant.client_id == client_id
    )
    found = session.scalar(query)
    if found is None or found.agent_id is None:
        return None
    agent = _lock_agent(session, found.agent_id)
    grant = session.scalar(query.execution_options(populate_existing=True))
    if agent is None or agent.revoked_at or grant is None:
        return None
    if grant.used_at and not _answer_was_lost(session, grant, now=now):
        _delete_family(session, grant.family_id)
        return None
    if grant.expires_at <= now or grant.data["resource"] != resource:
        return None
    return grant


def _answer_was_lost(session: Session, grant: OAuthGrant, *, now: datetime) -> bool:
    """Whether the app may ask again, because the tokens it was given a moment ago were never used to refresh."""
    if grant.kind != GrantKind.REFRESH or grant.used_at is None or now - grant.used_at > REFRESH_RETRY:
        return False
    moved_on = select(OAuthGrant.secret_hash).where(
        OAuthGrant.family_id == grant.family_id,
        OAuthGrant.kind == GrantKind.REFRESH,
        OAuthGrant.secret_hash != grant.secret_hash,
        OAuthGrant.used_at >= grant.used_at,
    )
    return session.scalar(moved_on.limit(1)) is None


def _exchange(session: Session, grant: OAuthGrant, *, now: datetime) -> Tokens:
    if grant.used_at:
        unused = (OAuthGrant.family_id == grant.family_id, OAuthGrant.used_at.is_(None))
        session.execute(delete(OAuthGrant).where(*unused))
    grant.used_at = grant.used_at or now
    session.flush()
    session.execute(delete(OAuthGrant).where(OAuthGrant.agent_id == grant.agent_id, OAuthGrant.expires_at <= now))
    data = {"resource": grant.data["resource"]}
    owner = (grant.family_id, grant.client_id, grant.agent_id, data)
    return Tokens(
        access_token=_add_grant(session, GrantKind.ACCESS, *owner, now + ACCESS_LIFETIME),
        refresh_token=_add_grant(session, GrantKind.REFRESH, *owner, now + REFRESH_LIFETIME),
    )


def _add_grant(
    session: Session,
    kind: GrantKind,
    family_id: UUID,
    client_id: str,
    agent_id: UUID | None,
    data: dict[str, Any],
    expires_at: datetime,
) -> str:
    secret = secrets.token_urlsafe(32)
    session.add(
        OAuthGrant(
            secret_hash=hash_secret(secret),
            kind=kind,
            family_id=family_id,
            client_id=client_id,
            agent_id=agent_id,
            data=data,
            expires_at=expires_at,
        )
    )
    session.flush()
    return secret


def _find_request(session: Session, secret: str, *, now: datetime) -> OAuthGrant:
    request = session.scalar(
        select(OAuthGrant)
        .where(
            OAuthGrant.secret_hash == hash_secret(secret),
            OAuthGrant.kind == GrantKind.REQUEST,
            OAuthGrant.expires_at > now,
        )
        .with_for_update()
    )
    if request is None:
        raise NotFound("This request expired or was already answered. Start again from the app you're connecting.")
    return request


def _take_request(session: Session, secret: str, *, now: datetime) -> OAuthGrant:
    request = _find_request(session, secret, now=now)
    session.delete(request)
    session.flush()
    return request


def _lock_agent(session: Session, agent_id: UUID) -> Agent | None:
    return session.scalar(
        select(Agent)
        .where(Agent.id == agent_id)
        .with_for_update(key_share=True)
        .execution_options(populate_existing=True)
    )


def _delete_family(session: Session, family_id: UUID) -> None:
    session.execute(delete(OAuthGrant).where(OAuthGrant.family_id == family_id))


def _lock_cleanup(session: Session) -> None:
    session.execute(select(func.pg_advisory_xact_lock(CLEANUP_LOCK)))


def _delete_unused_clients(session: Session, *, before: datetime) -> None:
    in_use = select(OAuthGrant.client_id).where(OAuthGrant.client_id == OAuthClient.client_id).exists()
    session.execute(
        delete(OAuthClient).where(~OAuthClient.data.has_key("approved"), OAuthClient.created_at < before, ~in_use)
    )


def _count_unused_clients(session: Session) -> int:
    return session.scalar(select(func.count()).where(~OAuthClient.data.has_key("approved"))) or 0
