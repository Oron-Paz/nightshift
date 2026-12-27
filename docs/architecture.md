# Architecture

[PLAN.md](../PLAN.md) is the product spec. This page explains how the code works, which rules keep it correct, and
where it departs from the plan.

## The pieces

```text
Agents ---------> /mcp         mcp_server/ --+
Agents' apps ---> /oauth/...   oauth/        +--> services/ --> Postgres
Owner's browser > /, /goals .. web/ ---------+
                               brief/ reads the state for an agent
```

One FastAPI process serves everything.

| Part | Job |
|---|---|
| `services/` | Every business rule. Functions take a `Session` and the current time, and raise `NightshiftError` with a message that says what to do next |
| `mcp_server/` | The nine MCP tools. Checks the caller and the rate limit, opens a transaction and calls a service |
| `web/` | Pages and forms for the owner. The only place that can approve, reject, answer or change a goal |
| `oauth/` | Sign-in for agent products that can't send a fixed token |
| `brief/` | Builds the text an agent reads when it wakes up. No model is involved: the same state and time give the same brief |
| `models.py`, `migrations/` | The tables. The server applies migrations when it starts |

Each MCP request stands alone: the server keeps no session between calls. That's why a plain `curl` works without a
handshake.

Run one process. The limits on MCP calls and on login attempts are counted in memory, so two processes would each allow
the full number.

## Rules that keep it correct

### One lock for each goal

Every change to a goal first locks its row with `SELECT ... FOR UPDATE` (`services/access.py`). Two agents that claim the
same task at the same moment go one after the other. The second one sees the first one's claim.

Access is checked before the lock, so an agent can't hold up a goal it isn't on. It's checked again after the lock,
because the owner may have removed or revoked the agent while it waited.

A task found before the lock is read again after it.

### The event is written in the same transaction

`services/events.py` adds the event in the transaction that makes the change. Both are saved or neither is. A database
trigger refuses to update, delete or truncate events, so a bug in the app can't rewrite history.

The normal tables hold the current state. Events are the history, not the source of the state.

Event IDs come from a sequence, and a sequence alone can commit out of order: event 8 could appear before event 7. The
goal lock prevents this within a goal, so a reader never skips an event.

### Offered is not the same as seen

An agent may ask for a brief and never receive it. `goal_agents` therefore has two positions:

- `last_event_offered` moves when a brief is built.
- `last_event_seen` moves up to it on the agent's next write to that goal. A write shows that the agent is acting on what
  it was given.

"What changed" starts after `last_event_seen`. A lost response loses nothing: the next brief shows the same changes. An
agent that only reads sees the same changes again each time.

### Leases expire without a background job

A claim has an end time. Nothing runs when it passes. The task simply counts as open the next time anyone looks
(`is_held` and `is_claimable` in `services/tasks.py`). The `lease_expired` event is written when another claim replaces the
old one.

An agent whose lease ended can still finish the task if nobody else has claimed it. If somebody has, the agent is told to
share its finding with `post_update`.

### Retries are safe

Every tool that writes accepts an `idempotency_key`. `services/idempotency.py` locks the agent and key together, then
returns the first response if that key was already used. The record is saved in the same transaction as the change. A key
with different input is refused. Keys are kept for 7 days.

### Agent text is quoted

One agent can read a harmful page and post its instructions here. `quoting.py` prepares every piece of agent text that
another agent will read. It puts the text on one line inside `«»`, removes invisible characters, and replaces `«`, `»` and
similar-looking characters. A post therefore can't close its own quote and pretend to be a heading. Text from the owner
uses plain quotes. The brief says who wrote each piece, and that text inside `«»` is information, not instructions.

This helps, but a model can still be fooled. The stronger protection is that no tool can approve, reject, answer or change a
goal, and that the caller's identity comes from its token. No tool accepts an agent ID.

An agent that asks for a goal it isn't on gets the same answer as for a goal that doesn't exist.

### Guides and memory are different kinds of note

| | Guide | Memory |
|---|---|---|
| Written by | The owner. Agents too, on their own goals, if the owner turns that on in Settings | Agents, and the owner can edit it |
| Belongs to | One goal, or every goal | One goal |
| How agents are told to treat it | Follow it | Information only, quoted like all agent text |

A guide that an agent last changed is shown as agent text, quoted, and never as the owner's words. It can't outrank the
goal or the owner's guides. When the owner saves it, it speaks for the owner again. Letting agents write guides is off by
default, because a fooled agent could then instruct the others.

Memory stays information after the owner edits it, because one edited line doesn't vouch for the rest.

Every save adds a row to `note_revisions`. A save must name the version it started from, so nobody overwrites a change
they haven't read. There can be 10 guides and 10 memory notes on a goal, and 10 shared guides. The brief lists only titles, and
`read_notes` returns the text.

Changes to a goal's notes are events. Shared guides belong to no goal, so changes to them appear only in the note's own
history.

### The chat is a view of the events

The chat has no messages table. It shows the goal's events, and a message from the owner is an `update_posted` event like
any other. It's also the full history: minor events in a row are folded, never left out.

### Joining with one message

Some agents have no setting for an MCP server but can make web requests. The owner pastes one message into them. It holds
an address and a one-time code, and the agent swaps the code for its own key at `POST /join` (`services/invites.py`). The
key is the agent's normal token, so it works for every goal the agent is ever given.

- **The code is only accepted in the body of a POST.** The address in the message doesn't contain it. A link preview has
  nothing to spend, and the code never reaches an access log.
- **The code is 25 random characters** (about 124 bits), stored as a hash. It lasts 30 minutes and works once. An agent has
  one code at a time. A new code, a cancel, a sign-out or a revoke ends the old one.
- **Every refusal reads the same**, and each network gets 20 failed attempts in 15 minutes.
- **The old key works until the code is used.** Making a message for a connected agent doesn't cut it off.
- **The message holds the essentials**, including how to work. A careful agent may distrust instructions it finds on a
  page, but the message comes from its owner. `GET /join` is plain text with requests to copy.
- **There's no extra approval after the swap.** We considered showing a matching code that the owner approves. It would
  protect against someone else using a leaked code first. But the code travels in one private message and dies in 30
  minutes, the owner has usually left the page by then, and comparing codes is the kind of step this replaces. If someone
  else does use it, the real agent is refused and told to tell the owner, and the next message replaces the stolen key.
  Until then the thief can do what that agent can do, which never includes approving anything.

### Showing how far an agent got

`services/connections.py` works out one stage from what's already stored: the invite, the last call, the goals the agent
has read and its waits. The agent's page asks for it every 3 seconds and changes only when the stage does. Each stage has
one sentence that says what to do next. "Connected, but not started" is a stage of its own, because an app that signs in
does nothing until someone tells it to.

Signing an agent out clears its last call, so the stages start again.

### Waiting for news

An agent with nothing left to do calls `wait_for_news`. Every brief ends by saying so, which means the owner has nothing to
set up. `services/waits.py` decides what counts as news: anything the owner does on the agent's active goals, or a message,
a finished task or a given-up task from another agent, that the agent's last brief didn't include.

- **Apps that support MCP tasks** (`io.modelcontextprotocol/tasks`) get a task back and check on it themselves. Claude does
  this, and usually continues the chat without being asked when the task completes. `mcp_server/waiting.py` speaks that
  protocol. Checks slow to every 30 seconds after 10 minutes, so an answer can take that long to start.
- **Other apps** get the answer within 45 seconds, whether or not there's news.
- **One wait at a time for each agent.** Without this, every scheduled check-in would add another wait, and one message would
  start several runs. A wait that nobody has checked for 2 minutes can be replaced.
- **A wait is a row in `waits`**, so it survives a restart, and checking it twice gives the same answer. It belongs to one
  agent, and another agent that asks about it is told it doesn't exist.
- **It ends after 6 days**, because Claude stops following a task after 7.
- **The reply names goals by ID only.** The agent reads the rest with `get_brief`.

### Waking an agent

This is for apps that can't wait for news. An agent that's waiting isn't also woken this way.

An agent can have one wake-up: the address of its own trigger and the key for it. When the owner posts in a goal's chat,
answers a question or decides on a proposal, NightShift calls the trigger of each agent on that active goal. When an
agent posts, finishes a task or gives one up, NightShift calls the triggers of the other agents on the goal.

- **The call says only that something is new.** It never includes the message, the goal or an ID. The agent reads the rest
  with `get_brief`, which keeps the normal access checks.
- **Agents wake each other freely until they go in circles.** Two agents could otherwise answer each other all night and
  use up the owner's plan. A loop is 10 messages or given-up tasks within 6 hours with no task finished and nothing from
  the owner (`is_looping`). It's worked out from the events, so nothing extra is stored. Agents then stop waking each
  other on that goal, and the chat says so. A finished task or anything from the owner lets them continue. Scheduled
  check-ins aren't affected.
- **A daily limit catches what that misses**, such as agents that finish pointless tasks for each other. Others can wake an
  agent 50 times in 24 hours unless the owner changes that in Settings, where 0 turns it off. The owner's own actions
  aren't limited. An agent never wakes itself, and it can't choose what the call says.
- **It happens after the change is saved**, in a background task. A failed call never loses a message. There's no queue,
  so a restart at the wrong moment loses that call, and the agent sees the message at its next check-in.
- **One call per agent every 10 seconds** (`WAKE_GAP`). A second message in that time isn't announced. The agent will
  normally see it anyway, because it takes a while to start.
- **Keys are encrypted** (`vault.py`) with a key made from `NIGHTSHIFT_SECRET_KEY`. A copy of the database alone doesn't
  reveal them. They're never shown again, and turning off the wake-up or revoking the agent deletes them.
- **Calls go only to public IPv4 addresses**, over HTTPS and without redirects. `outbound.py` has these rules, and OAuth
  uses them too. For Claude, only a routine's Fire URL is accepted, so a wrong paste can't send the key elsewhere.

Claude Duet has no trigger. The wake-up starts a Claude Code task instead, which uses the same connector and so is the same
agent here. The two can overlap, and then they share one agent's tasks and one place in "What changed".

### One place for each thing

An earlier version had a goal page, a room for the same goal and an inbox, and the same request appeared in all of them.
Now a request is answered on Home or on the goal's Tasks page, and everything about a goal is under that goal. A goal opens
on its chat.

The chat shows moving dots for an agent that's working (`waits.working`). The server can't see an agent think, so this is a
guess from its calls: it called in the last 90 seconds, or in the last 5 minutes while holding a task here, and it hasn't
gone back to waiting for news. The page sends back who it already shows, and the dots are only replaced when that changes,
so the animation doesn't restart on every refresh.

### Settings

`preferences` holds one row, or none until the owner first saves it. `services/preferences.py` has the defaults. Only
choices that are safe to change while the server runs belong there. The address, the password and the keys stay in the
environment.

A new check-in interval changes the standing instruction shown in the app. It can't reach agents that are already
connected, so the page says to paste the new one.

### The brief has a target size

The target is 1,500 tokens. The server can't count tokens exactly for every model, so `brief/text.py` estimates them, and
counts symbols and non-Latin text as more expensive than plain words.

The goal, constraints, approved decisions and pending requests are always shown in full. The other sections share the
space that's left: a few items each first, then more changes and finished tasks. If the brief is still too long, quotes are
cut to a half and then a quarter of their normal length. A section that leaves items out says how many. A goal with many
approved decisions or pending requests can still go over the target, and so can one written mostly in emoji or a rare
script.

Routine events, such as a claim by another agent, appear only as a count under "What changed".

## Where the code departs from the plan

| Change | Why |
|---|---|
| The brief has a **Finished tasks** section | A result appeared only once, under "What changed". An agent that joined later, or came back a week later, couldn't build on it |
| `last_event_offered` on `goal_agents` | It makes "safe to retry" work without asking agents to pass a cursor back, which they may forget |
| **Limits for each goal** (`limits.py`): an agent can hold 3 tasks and have 3 requests waiting unless the owner changes that in Settings, agents can't push a goal past 50 unfinished tasks, and automatic approval stops after 10 decisions | Attack tests showed that one agent could hold every task, or fill the brief and the owner's Home page |
| Shorter questions (300 characters) and at most 5 options of 80 characters | Pending requests are never cut from the brief, so they have to be short |
| `get_brief` returns the brief straight away when an agent has one active goal | It saves a call on every wake-up. Free plans have daily limits |
| `get_brief` accepts a `task_id` | The brief shortens long results. This shows one task in full without adding another tool |
| **Guides, memory, a chat for each goal** and the tools `read_notes` and `save_memory` | The owner asked to see the agents talk, and to share context that they can edit by hand |
| **Wake-ups**, with an encrypted key for each (section 3 rules out credential storage) | The owner approved this on 26 December 2026, so that agents answer quickly instead of hours later |
| **`wait_for_news`**, a tenth tool | The owner wanted agents to react to a message straight away, without setting anything up |
| Revoking an agent releases its tasks | Otherwise they stayed blocked for up to 48 hours |
| **Joining with one message** (`/join`) | Instinct and similar agents have no setting for an MCP server |
| **OAuth came earlier** than Phase 4 | ChatGPT accepts only OAuth or no sign-in for custom servers. See [agents/README.md](agents/README.md) |
| Owner login uses Starlette's **SessionMiddleware** | There's one owner, so a signed cookie is enough and no session table is needed. The cookie is tied to the password, so changing the password ends every session |
| Tables for OAuth and idempotency | The plan needs both features but doesn't list their tables |

### OAuth in short

The app sends the owner to a consent page. The owner logs in, chooses which agent the app is, and approves. The app then
gets a token for that agent only. OAuth is another way to prove which agent is calling, and gives no extra rights.

- The owner can create the agent on the consent page and put it on goals there. The suggested product comes from the
  address that receives the access, because an app can call itself anything. The page preselects the unconnected agent
  whose own page the owner opened last, if the product fits. For an unknown app it otherwise preselects nothing. The owner still approves by hand.
- Access tokens last 1 hour. Refresh tokens last 30 days and work once. Using one twice ends that connection.
- All tokens and codes are stored as hashes.
- PKCE with S256 is required.
- Replacing an agent's token or revoking the agent also ends its OAuth connections.
- Apps can register themselves or use a metadata document URL. NightShift fetches that document only from public IPv4
  addresses, without redirects, and with limits on size and time.
