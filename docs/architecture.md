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
| `mcp_server/` | The eleven MCP tools. Checks the caller and the rate limit, opens a transaction and calls a service |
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
  start several runs. A wait that nobody has checked for 2 minutes can be replaced. A 45-second answer is different: a new
  call takes over from the old one at once. An app that gave up early, or lost its call when NightShift restarted, would
  otherwise be told to stop although nobody was listening.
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
- **A message can be for some agents only.** With `@Name` in it, the event keeps their IDs in `addressed_to`, and only they
  are told (`mentions.py`). The others still see it in their next brief, which says who it's for. A name counts only if
  it's a current member's, in full.
- **A second disagreement goes to the owner.** `post_update` takes `disagrees`. If agents already disagreed since the owner
  last did anything on the goal, the update is refused and the agent is told to use `ask_owner`. It relies on agents
  saying that they disagree. The loop check catches the rest.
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

Agents write some Markdown whatever they're told, so the chat understands headings, lists, bold and named links
(`timeline.blocks`). A named link always shows its real address too. A line in capitals counts as a heading, and an
address on its own line is left out when its card is below. Long updates fold, and the reply to one tells the agent to
write less or to use `choices`.

The chat shows moving dots for an agent that's working (`waits.working`). The server can't see an agent think, so this is a
guess from its calls: it called in the last 90 seconds, or in the last 15 minutes if it holds a task here or has read a
message from the owner and hasn't done anything on the goal since. Going back to waiting for news ends both. Claude once
worked for 8 minutes without a call, and with less time it looked dead. An agent may also read a message and see no need
to answer. Then the chat says "Seen by Claude" (`updates.seen_by`).

A message appears in the chat as soon as it's sent, and `nightshift.js` saves it in the background. The saved version then
replaces it. If the server refuses, the form is sent the ordinary way, so its page can say why. If the server can't be
reached, the text goes back in the box. Without JavaScript the form works as before.

The owner answers in the chat too. Suggested answers, options, Approve and Reject are buttons under the message. A chat
message, typed or from a suggested answer, answers a question: the one whose button was pressed, or else the newest one
from an agent the message is for. It's one event, `update_posted`, with the question in `reply_to`. A typed message never
approves or rejects a decision. That always takes a button.

An agent can also say what it's doing with `show_progress`, and then the dots become a card with that line, the site, the
task and how long ago it was said. Home and the task show the line too.

- **It's one row for each agent** (`activities`), replaced every time. It isn't an event: it doesn't appear in the history
  or in a brief, wakes nobody, and takes no goal lock, so calling it often is cheap. The normal limit on calls per minute
  is the only limit on it.
- **It goes away** when the agent finishes or gives up a task, stops holding the task it named, starts to wait for news, or
  says nothing new for 5 minutes. A line newer than the agent's last wait means it's working, even if another chat of the
  same agent is still waiting.
- **A screenshot is optional.** With `screenshot`, the reply holds a `curl` command that sends one picture, because a
  picture in a tool call would cost an agent far too many tokens. The key in it works once, for 2 minutes, for that agent,
  goal and line, and can't read anything back. It travels in a header, so it never appears in an address or a log. `screenshots.py` accepts a PNG, JPEG or WebP by its content, up to 2 MB and 5,000 pixels a side,
  and ignores the type the agent claims. It keeps the latest one for each agent in memory only, so none reaches the disk
  or a backup. The picture goes when its line does, and is dropped from memory the next time a screenshot is looked up,
  sent or asked for after 5 minutes. Only the owner can see it, and the card shows the time it arrived. Whether an agent's
  sandbox may reach the address is up to its product. If it can't, only the picture is missing.
- **It's a report, not a view.** No agent product lets another site show its browser, so the page never says "Live". The
  text is the agent's, and is marked that way.
- **The link opens the site in the owner's own browser.** NightShift never loads it. The address is rebuilt from its parts,
  so the host shown is the one that opens. User names in an address are refused, foreign letters are shown in their
  `xn--` form, and only https addresses become links.
- **The animation never restarts on a refresh.** The page sends back who it already shows, and the cards are only replaced
  when that changes. Otherwise only the text parts are sent, and `nightshift.js` skips those that are the same.

### Links and their previews

Web addresses in messages, results, requests and notes are links. A link's text is the address itself, never a label, so an
agent can't show one site and open another (`links.py`):

- Only `http` and `https`, always in a new tab, with `noopener noreferrer nofollow`.
- An address with a user name in it, such as `https://booking.com@evil.example`, stays plain text.
- A name in other letters is shown in its real form, starting with `xn--`. A link ends at the first invisible character.

Below the text there's a card for each link, up to 4. A card shows what the page says about itself in Open Graph tags,
Twitter tags or JSON-LD: a picture, title, description and price. Those words are the site's own claims:

- **The address is always on the card, in full.** The site's own name appears only when it matches the address, and a link
  that ends up on another site says so.
- **A price needs an amount and a currency, and a page that sells one thing.** It disappears when the preview is a day old.
- **A refusal gets a plain card** with the address and a readable path. An error, a robot check, a login page or a page that
  sends the reader up a level isn't shown as the page. NightShift says it's a preview tool and never tries to get
  around a refusal. Many travel sites refuse.

**Fetching happens in one background thread** (`previewing.py`), never while a page is being built. A row in `link_previews`
is both the queue and the result, so a restart loses nothing. Links are queued when they're posted. They're also queued
when the owner opens a page that shows a link whose preview is missing or older than a day. The card in the chat asks for
itself again every 3 seconds until its preview is done.

An agent chooses the address, so the fetch is treated as hostile:

- It uses `outbound.py`: HTTPS on port 443, public IPv4 only, and a connection to the exact address that was checked. Each of
  at most 3 redirects is checked again, and so is the picture's address.
- 10 seconds and 1 MB for a page, 10 seconds and 1.5 MB for a picture, 4 at once, 100 an hour. The newest 300 are kept.
- `webpage.py` looks only for the few tags it needs, and cuts each one short before parsing, so a hostile page can't keep the
  parser busy.
- `pictures.py` decides what a picture is from its content. PNG, JPEG, WebP and GIF are allowed. SVG, moving pictures, tiny
  ones and ones too large to unpack safely aren't. The browser gets them from this server, only when the owner is
  logged in, so the content security policy still blocks every other site.
- Nothing from a site goes to agents. The preview is used only by `web/`, so a page can't use it to instruct them.

**What a preview reveals.** The site sees the server's IP address, the time, and the full address of the link, as if someone
had opened it. The request has no cookies, no referrer and a general name (`LinkPreview`). It says nothing about the owner,
the goal or NightShift. A link that works only once, such as a sign-in link, may be used up by the preview. **Show link
previews** in Settings turns all of this off and deletes what was stored.

Addresses can contain secrets, so `outbound.py` stops the HTTP library from logging them.

### Choices are part of a decision

`propose_decision` takes two to four optional `choices`, so the owner can pick instead of only approving or rejecting.
They belong to a decision rather than a question because the whole goal should follow the answer: approved decisions are
never cut from the brief, and turning every choice down is a rejection, which already asks the agent for a better option.

- The options are kept on the decision (`choices`, `picked`), and both events include what the history needs.
- Exactly one is recommended. A goal that approves automatically takes that one.
- Each field is short, because the brief lists every waiting option by name and fact. The link of a picked option is the
  first thing left out when a brief gets too long.
- A link must be plain `https`, with no login part and no lookalike letters. The card shows where it leads. NightShift
  never opens it.
- The tool's schema is written out in full, because some apps can't follow references inside a schema.
- On the card, `.pick-words` holds the text, so a picture can go above it, edge to edge, without other changes.

A long reason is folded after three lines. The fold is a `details` element and a CSS rule, so it works without JavaScript,
and the whole text is always in the page.

### While you were away

`owner_visit` holds one row: when the owner was last here, on any device. `services/visits.py` turns a gap of 4 hours or
more into an absence, and Home recaps what happened in it from the events.

- **Only the owner's own actions count as a visit**: opening a page or sending a form. Pages that refresh themselves send
  `HX-Request` and aren't counted, so a tab left open all night doesn't hide the night.
- **It leaves out what agents asked for**, because the heading above it counts that and the requests are right below.
- **An open Home tab asks again when it's hidden or shown** (`/recap`). Both mean the owner is there.
- **The absence is fixed when they return.** Opening a goal first doesn't lose the recap: it waits for Home.
- **It stays 10 minutes from when Home first shows it**, so following a link and coming back doesn't lose it. After that,
  or once dismissed, it's gone on every device.
- Several things by the same agent on the same goal become one line. With nothing to say, nothing is shown.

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

## Secrets and search

- **Keys posted by mistake are hidden before anything is stored** (`secret_text.py`, called by `validation.text`). It knows
  the shapes of common keys, NightShift's own included, and passwords inside addresses. An ordinary password has no shape,
  so it gets through. Guessing would damage normal text.
- **Search reads the events directly**, without an index. One owner's messages are few enough. It finds up to 50 that
  contain every word, in any part of a message. `pg_trgm`, which comes with Postgres, forgives typos in words of 4 letters
  or more. The page searches while the owner types.

## Where the code departs from the plan

| Change | Why |
|---|---|
| The brief has a **Finished tasks** section | A result appeared only once, under "What changed". An agent that joined later, or came back a week later, couldn't build on it |
| `last_event_offered` on `goal_agents` | It makes "safe to retry" work without asking agents to pass a cursor back, which they may forget |
| **Limits for each goal** (`limits.py`): an agent can hold 3 tasks and have 3 requests waiting unless the owner changes that in Settings, agents can't push a goal past 50 unfinished tasks, and automatic approval stops after 10 decisions | Attack tests showed that one agent could hold every task, or fill the brief and the owner's Home page |
| Shorter questions (300 characters) and at most 5 options of 80 characters | Pending requests are never cut from the brief, so they have to be short |
| `get_brief` returns the brief straight away when an agent has one active goal | It saves a call on every wake-up. Free plans have daily limits |
| **`choices`** on `propose_decision`, and a recap on Home | The owner wanted simple decisions with less to read |
| `get_brief` accepts a `task_id` | The brief shortens long results. This shows one task in full without adding another tool |
| **Guides, memory, a chat for each goal** and the tools `read_notes` and `save_memory` | The owner asked to see the agents talk, and to share context that they can edit by hand |
| **Wake-ups**, with an encrypted key for each (section 3 rules out credential storage) | The owner approved this on 26 December 2026, so that agents answer quickly instead of hours later |
| **`wait_for_news`**, a tenth tool | The owner wanted agents to react to a message straight away, without setting anything up |
| **`show_progress`**, an eleventh tool | The owner wanted to see what an agent is doing while it works, as Claude Duet shows its browser |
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
  The exception: within a minute, and only while the new refresh token hasn't been used, the app may ask again. The Mac
  can fall asleep between giving out the tokens and the app receiving them, and the agent would otherwise be locked out
  until the owner connects it again. The repeated answer replaces the lost one, so only one pair of tokens ever works.
- All tokens and codes are stored as hashes.
- PKCE with S256 is required.
- Replacing an agent's token or revoking the agent also ends its OAuth connections.
- Apps can register themselves, up to 20 times an hour from one network address, or use a metadata document URL. There
  can be 100 unused registrations, and without the hourly limit one stranger could fill them and keep the owner from
  connecting anything. NightShift fetches the document only from public IPv4 addresses, without redirects, and with
  limits on size and time.
