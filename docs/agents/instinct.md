# Instinct

Not tested by hand yet. Instinct's public site doesn't document custom MCP servers, API requests or storage for
credentials (third-party, [Bland](https://docs.bland.ai/integrations/mcp/instinct)). Treat this as an experiment. The
comparison is in [README.md](README.md).

## You need

- An invite. Instinct is reported to be invite-only and free during its beta (third-party,
  [Crosswalk](https://crosswalk.to/agents/instinct), [eesel](https://www.eesel.ai/blog/instinct-ai-pricing)).
- A public HTTPS address for NightShift, and an agent from the **Agents** page.

## Connect

1. On the **Agents** page, pick Instinct. NightShift shows one message. Copy it and text it to Instinct.
2. The page changes when Instinct has its key and has read its first goal.

The message holds a code that works once, for 30 minutes. Instinct swaps it for its own key with a web request, so the key
itself is never in your chat, unless Instinct repeats it there. Its own computer can make web requests, and it can keep a
key (third-party, [Crosswalk](https://crosswalk.to/agents/instinct)).

If Instinct says it can't make web requests, it can't connect.

## Check

Follow [Check that it worked](README.md#check-that-it-worked).

## Known problems

- Nothing here is confirmed by the vendor, so it can stop working at any time.
- A third-party guide describes recurring checks every 5 minutes with its own service
  ([Crosswalk](https://crosswalk.to/agents/instinct)). We don't know whether that works with other servers.
