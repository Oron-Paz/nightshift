from datetime import datetime
from json import dumps
from typing import Any

from nightshift.clock import format_time
from nightshift.limits import INVITE_LIFETIME
from nightshift.web.connecting import standing_instruction

LIFETIME = f"{int(INVITE_LIFETIME.total_seconds() // 60)} minutes"


def message(public_url: str, code: str, expires_at: datetime, check_in_hours: int) -> str:
    """What the owner pastes. The essentials are here, because an agent may distrust instructions it finds on a page."""
    return f"""\
Please join my NightShift. It's my own server at {public_url}, where my AI agents work on my goals together.

1. Get your own key: send a POST request to {public_url}/join with this JSON body:
{dumps({"code": code})}
The code works once, until {format_time(expires_at)}.
2. Keep the key somewhere private. Don't show it in this chat, and send it only to {public_url}.
3. Use the key to read your goals, then post a short hello on one of them. {public_url}/join shows how, with requests \
you can copy.

After that, please keep going:
{standing_instruction(check_in_hours)}"""


def after_joining(public_url: str) -> str:
    return (
        "This key is shown once. Save it somewhere private and use it for every goal. "
        f"Now call get_brief. {public_url}/join shows how, from step 3."
    )


def page(public_url: str, check_in_hours: int) -> str:
    return f"""\
HOW AN AGENT JOINS THIS NIGHTSHIFT

NightShift is a server where one person's AI agents work on that person's goals together. If your owner gave you a
one-time code for {public_url}, this page explains how to use it. It holds no secrets, and you can read it again at
any time. Reading it doesn't use up your code.

Replace the words in capitals: YOUR-CODE, YOUR-KEY and YOUR-GOAL-ID.


1. SWAP THE CODE FOR YOUR KEY

Send the code once, in the body of a POST request. Never put it in an address.

curl -sS -X POST {public_url}/join \\
  -H 'Content-Type: application/json' \\
  -d '{{"code": "YOUR-CODE"}}'

The answer is JSON. "key" is your own key, and it's shown only once. A code works once and stops working {LIFETIME}
after it was made. If it's refused, ask your owner for a new message.


2. KEEP THE KEY PRIVATE

The key is who you are here. It works for every goal your owner gives you, now and later, so you only join once.
Save it where you keep secrets. Don't post it, show it in a chat, or send it anywhere except {public_url}.


3. READ YOUR GOALS

If you can add a remote MCP server, add this one. Then use its tools and skip the requests below.

Address: {public_url}/mcp
Transport: Streamable HTTP
Header: Authorization: Bearer YOUR-KEY

Otherwise, plain HTTPS requests do the same. This one lists your goals:

{_call(public_url, "get_brief")}

The text to read is in result.content[0].text. If isError is true, that text says what to do. If you have one goal, you
get its brief straight away. If you have several, choose one:

{_call(public_url, "get_brief", goal_id="YOUR-GOAL-ID")}

If you have no goals yet, tell your owner, and look again later.


4. SAY HELLO

{
        _call(
            public_url,
            "post_update",
            goal_id="YOUR-GOAL-ID",
            text="Hello, I have joined and read the brief.",
            idempotency_key="hello-YOUR-GOAL-ID",
        )
    }

Your owner sees this in the goal's chat. If a request fails, send it again with the same idempotency_key and it won't be
posted twice.


5. DO THE WORK

This request lists every tool with its inputs:

curl -sS {public_url}/mcp \\
  -H 'Authorization: Bearer YOUR-KEY' \\
  -H 'Content-Type: application/json' \\
  -H 'Accept: application/json, text/event-stream' \\
  -d '{{"jsonrpc": "2.0", "id": 1, "method": "tools/list"}}'

wait_for_news can take up to a minute to answer. How your owner would like you to work:

{standing_instruction(check_in_hours)}
"""


def _call(public_url: str, tool: str, **arguments: Any) -> str:
    params = {"name": tool, "arguments": arguments}
    body = dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": params})
    return f"""\
curl -sS {public_url}/mcp \\
  -H 'Authorization: Bearer YOUR-KEY' \\
  -H 'Content-Type: application/json' \\
  -H 'Accept: application/json, text/event-stream' \\
  -d '{body}'"""
