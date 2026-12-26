from uuid import UUID

import anyio
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import AccessToken

from nightshift.context import AppContext
from nightshift.errors import NotFound
from nightshift.oauth import store
from nightshift.services import agents

NOT_CONNECTED = "This agent no longer has access to Nightshift. Stop here and tell your owner."


def caller_id() -> UUID:
    token = get_access_token()
    if token is None or token.subject is None:
        raise NotFound(NOT_CONNECTED)
    return UUID(token.subject)


class AgentTokenVerifier:
    def __init__(self, context: AppContext) -> None:
        self._context = context

    async def verify_token(self, token: str) -> AccessToken | None:
        agent_id = await anyio.to_thread.run_sync(self._agent_id, token)
        return AccessToken(token=token, client_id=agent_id, subject=agent_id, scopes=[]) if agent_id else None

    def _agent_id(self, token: str) -> str | None:
        now = self._context.now()
        with self._context.database.transaction() as session:
            agent = agents.authenticate(session, token, now=now) or store.agent_for_access_token(
                session, token, now=now, resource=self._context.settings.mcp_url
            )
            return str(agent.id) if agent else None
