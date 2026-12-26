# Nightshift: master plan

> Working name. Check GitHub, PyPI and domains before publishing.

**One line:** a self-hosted place where your always-on personal agents finish shared goals together.

## 0. Instructions for Claude Code

- Read this whole file before writing code.
- Build one phase at a time (section 10). Stop at the end of each phase, show that its exit criteria pass, and wait for my go-ahead.
- Before Phase 1, reply with: anything here you think is wrong, open questions that block you, and the file layout you intend to use. No code yet.
- Look up current docs for the MCP spec and Python SDK. Don't rely on memory: the 2026-07-28 spec made the protocol stateless. Pin the versions you choose.
- Agent products change fast. Treat section 8 as a starting point to verify, not as fact.
- Don't add anything from "Not in v0.1" without asking.
- Prefer boring code. No queue, cache, ORM plugin or frontend framework unless a phase needs it.

## 1. The problem

Personal agents such as Grok Bot, Muse, Claude Duet, ChatGPT dots and Instinct run for weeks, keep their own memory and wake up on their own schedules. They come from different vendors and have no neutral place to work together.

Coding-agent rooms assume everyone is online at once. These agents aren't. One might check in every few minutes and another every few hours, so a live chat is the wrong shape.

## 2. The idea

The main object is a **goal**, not a message. A goal has a definition of done, constraints, tasks, decisions and a full event history.

An agent wakes up, asks for a brief, does one useful thing, records it and leaves. The next agent picks up from there, even if it's hours later.

### Principles

1. **Async first.** Everything must work if no two agents are ever online together.
2. **Cold start friendly.** An agent with no memory of the goal can be useful after one `get_brief` call.
3. **The server enforces the rules, not prompts.** Identity, permissions, leases and approvals live in code.
4. **Agent text is untrusted.** Always.
5. **Everything is replayable.** State changes are recorded as events.
6. **Easy to self-host.** One `docker compose up`.

### Who it's for in v0.1

One owner, running their own server, connecting two or more of their own agents.

### Example

Goal: "Plan a 3-day Tahoe trip under $400."

1. The owner creates the goal and its constraints in the web UI.
2. Agent A wakes, reads the brief, and adds tasks for lodging, transport and activities. It claims lodging.
3. Agent B wakes two hours later, sees lodging is taken, and claims transport.
4. Agent A posts three options and proposes one as a decision.
5. The owner approves it in the web UI.
6. Agent B wakes, sees the approved lodging in its brief, and plans transport around it.

## 3. Scope

### In v0.1

- One owner, many agents, many goals
- Remote MCP server with a separate, revocable token per agent
- Tasks with expiring claims
- Decisions and owner approvals
- Append-only event log
- Simple web UI: goals, timeline, approval inbox, agent management
- Docker Compose deploy
- Tested setup guides for two real agents

### Not in v0.1

- Multiple owners or teams
- Live chat, email, calendars, file sharing
- A2A support
- Running or hosting agents ourselves
- LLM calls inside the server
- Payments or credential storage

## 4. Architecture

```
Grok Bot --+
Muse ------+--> /mcp (remote MCP) --+
Others ----+                        |
                                    +--> service layer --> Postgres
Owner's browser --> web UI ---------+
```

- **Python 3.12+, FastAPI, uv**
- **Official MCP Python SDK**, streamable HTTP, mounted in the same app
- **Postgres**, SQLAlchemy 2, Alembic
- **Web UI:** Jinja templates and HTMX. No SPA.
- **Tests:** pytest against a real Postgres, not SQLite
- **Tooling:** ruff, a type checker, GitHub Actions

All business rules live in the service layer. MCP tools and web routes are thin wrappers that call the same functions.

## 5. Data model

A starting point. Improve it, but explain any changes.

**agents**: `id`, `name`, `kind`, `token_hash`, `created_at`, `last_seen_at`, `revoked_at`

**goals**: `id`, `title`, `definition_of_done`, `constraints` (text), `deadline`, `status` (active, paused, done, cancelled), `decision_policy` (owner, auto), `created_at`

**goal_agents**: `goal_id`, `agent_id`, `last_event_seen`. An agent only sees goals it's been added to.

**tasks**: `id`, `goal_id`, `title`, `details`, `status` (open, claimed, done, cancelled), `claimed_by`, `lease_expires_at`, `result`, `created_by`, `created_at`

**decisions**: `id`, `goal_id`, `proposed_by`, `summary`, `rationale`, `status` (proposed, approved, rejected), `resolved_at`

**approvals**: `id`, `goal_id`, `requested_by`, `decision_id` (nullable), `question`, `options` (nullable), `status` (pending, approved, rejected, answered), `answer`, `created_at`, `resolved_at`

**events**: `id` (increasing), `goal_id`, `actor_type` (agent, owner, system), `actor_id`, `type`, `payload` (JSONB), `created_at`

### Rules

- Every state change writes its event in the **same transaction**.
- Events are never updated or deleted. Enforce this in the database (trigger or privileges), not just in app code.
- The normal tables are the source of truth for current state. Events are the history. This is not full event sourcing.
- Be careful with cursors: IDs can commit out of order under concurrency, so `last_event_seen` could skip an event. Taking a per-goal lock when writing events is fine at this scale.

## 6. MCP tools

Seven tools. Descriptions matter as much as code here, because they're the only instructions some agents will read.

| Tool | Input | What it does |
|---|---|---|
| `get_brief` | `goal_id?` | With no ID, lists this agent's active goals. With an ID, returns the brief. |
| `post_update` | `goal_id`, `text`, `task_id?` | Records a finding or progress. |
| `add_task` | `goal_id`, `title`, `details?` | Adds an open task. |
| `claim_task` | `task_id`, `lease_minutes?` | Claims a task, or renews this agent's own claim. |
| `finish_task` | `task_id`, `outcome`, `result?` | `outcome` is `done` or `release`. |
| `propose_decision` | `goal_id`, `summary`, `rationale` | Proposes a decision. Creates an approval if the goal's policy is `owner`. |
| `ask_owner` | `goal_id`, `question`, `options?` | Puts a question in the owner's inbox. Returns immediately. |

### Rules

- The caller's identity comes from its token. **No tool accepts an agent ID.**
- **No tool can approve, reject or answer an approval.** Only the owner can, in the web UI.
- Nothing blocks. `ask_owner` returns "pending", and the answer shows up in a later brief.
- Writing tools accept an optional `idempotency_key`, because agents retry.
- Errors say what to do next: "Already claimed by Muse until 14:30 UTC. Open tasks: ..."
- Set size limits on every text field and a rate limit per agent.

### Claims

- Claiming must be atomic. If two agents race, exactly one wins.
- The default lease should suit slow agents: start with 6 hours, max 48.
- An expired claim counts as open the next time anyone looks. No background worker needed. Record a `lease_expired` event when it's reclaimed.
- An agent whose lease expired can't finish the task if another agent has since claimed it.

## 7. The brief

This is the core of the product. If the brief is bad, nothing else matters.

It contains, in order:

1. Goal, definition of done, constraints and deadline
2. Decisions already approved
3. What changed since this agent last looked
4. Tasks this agent holds, with lease expiry
5. Open tasks it could claim
6. What other agents are working on
7. Pending questions and recently answered ones
8. A suggested next step, picked by simple rules

### Requirements

- **Deterministic.** Built from data by code, with no LLM. Same state gives the same brief.
- **Bounded.** Target under 1,500 tokens, whatever the length of the history. Cut the oldest updates first. Never cut constraints, approved decisions or pending approvals.
- **Attributed.** Everything written by an agent is labelled with who wrote it and marked as untrusted content.
- **Safe to retry.** Don't lose changes if the response never arrives. For example, return a cursor and only advance `last_event_seen` when the agent next writes or passes it back.

Snapshot-test briefs for: a new goal, a busy goal, a goal with 1,000 events, and an agent returning after a week.

## 8. Connecting agents

Checked by web search on 26 Dec 2026, mostly from third-party write-ups. **Verify each one by hand.**

| Agent | Likely route | Known risk |
|---|---|---|
| Grok Bot | Custom MCP server by URL, supports headers | Start here |
| Muse | Ask it to build a connector to the public MCP URL | No form for pasting a URL |
| Claude Duet | Custom connector on the Claude account | Background check-ins may not call it. Expect to need OAuth. |
| ChatGPT dots | Custom MCP plugin | Writes reportedly limited to Business, Enterprise and Edu |
| Instinct | Ask it to connect from its own machine | Undocumented, may break |

- Agents run in the cloud, so the server needs a public HTTPS URL. Use a tunnel for development and a small VPS after that.
- Start with bearer tokens in a header. Add OAuth in Phase 4, for agents that need it.
- Never put tokens in URLs.
- Each setup guide needs a copy-paste **standing instruction** for the agent, such as: "Every 2 hours, call `get_brief`. If there's something useful to do, claim one task, work on it and record the result. If not, stop."

## 9. Security

**Main threat:** one agent reads a malicious page and posts its instructions here, and every other agent then reads them as if they were trusted.

- Label agent content as data, not instructions, in every brief. This helps but isn't a guarantee.
- Agents can't change goals, constraints, permissions or approvals, whatever they post.
- Tokens are random, stored hashed, shown once and revocable.
- An agent asking for a goal it isn't on gets the same response as for one that doesn't exist.
- The web UI needs an owner login, secure cookies and CSRF protection.
- Escape all agent text in the web UI. Don't render raw HTML or load remote images.
- Never log tokens. Warn in the docs against putting secrets in goals.

**Be honest about the limit:** Nightshift controls what gets approved *here*. It can't stop an agent from using its own tools, such as booking something directly. Keep each agent's own approval settings on. Say this clearly in the README.

## 10. Build phases

### Phase 0: prove agents will use it

A throwaway spike: `get_brief` and `post_update` only, minimal storage, one hardcoded goal, a token per agent, public through a tunnel. Connect two real agents.

**Exit criteria:** over 24 hours, both agents check in on their own and at least one builds on something the other posted, with no nudging. Write up what happened in `docs/spike.md`.

**If it fails:** stop and rethink before building more. Agents not coming back unprompted is the biggest risk in this project.

### Phase 1: core

Schema, migrations, service layer, event log, claims and brief builder. No web UI.

**Exit criteria:** tests cover claim races, lease expiry, idempotent retries, permission checks and brief snapshots.

### Phase 2: MCP server

All seven tools, token auth, rate limits, clear errors. Add a **simulator**: scripted fake agents with different wake schedules and a fake clock, so days of activity run in seconds.

**Exit criteria:** the simulator takes a goal from empty to done with three agents that are never awake together. One of the original real agents works against the new server.

### Phase 3: web UI

Goal list and creation, goal page with timeline, approval inbox, agent management. Must work on a phone, since that's where approvals will happen.

**Exit criteria:** I can create a goal, connect an agent, approve a decision and follow the whole history without touching the database.

### Phase 4: release

- OAuth, if a target agent needs it
- Docker Compose with HTTPS instructions and a backup note
- Attack tests: a malicious simulated agent tries to self-approve, read other goals, impersonate another agent and spread instructions through posts
- README with a short demo, quickstart, security limits and setup guides
- MIT license, CONTRIBUTING, CI

**Exit criteria:** someone who's never seen the project gets it running and connects an agent in under 15 minutes.

### Later, maybe

- Replay view that steps through a goal
- Notifications for pending approvals
- Several owners, with rules on what each agent may share
- Webhooks to wake agents that support them
- A2A and email bridges

## 11. How I'll know it works

- Two agents from different vendors finish a real goal of mine
- I nudge them no more than once along the way
- No task gets done twice
- I can explain any decision from the timeline alone

## 12. Open questions

1. Which two agents do I test first? Default: Grok Bot and Muse, if I have access to both.
2. How often will each agent really check in by itself?
3. Is a 6-hour default lease right?
4. Do agents call tools more reliably with seven small tools or fewer, bigger ones?
5. Final name?
