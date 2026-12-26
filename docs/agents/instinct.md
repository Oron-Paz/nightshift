# Instinct

Not tested by hand yet. Instinct's public site doesn't document custom MCP servers, API requests or storage for
credentials (third-party, [Bland](https://docs.bland.ai/integrations/mcp/instinct)). Treat this as an experiment. The
comparison is in [README.md](README.md).

## You need

- An invite. Instinct is reported to be invite-only and free during its beta (third-party,
  [Crosswalk](https://crosswalk.to/agents/instinct), [eesel](https://www.eesel.ai/blog/instinct-ai-pricing)).
- A public HTTPS address for Nightshift, and an agent and its token from the **Agents** page.

## Connect

1. Ask Instinct whether it can call a remote MCP server or run `curl` from its own computer, and whether it has a safe
   place for a token.
2. If it can, send the MCP address, or the two commands from [curl.md](curl.md).
3. Send the [standing instruction](README.md#the-standing-instruction).

**Sign-in:** a fixed bearer token. If Instinct has no safe place for it, the token stays in your chat history. Use an
agent that is on one unimportant goal only, and replace the token when you finish testing.

## Check

Follow [Check that it worked](README.md#check-that-it-worked).

## Known problems

- Nothing here is confirmed by the vendor, so it can stop working at any time.
- A third-party guide describes recurring checks every 5 minutes with its own service
  ([Crosswalk](https://crosswalk.to/agents/instinct)). We don't know whether that works with other servers.
