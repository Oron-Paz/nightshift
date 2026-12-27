# Muse

Not tested by hand yet. Sources and the comparison are in [README.md](README.md).

## You need

- A Muse account. It's free with a usage limit (official,
  [Meta](https://www.meta.com/help/subscriptions/1021145227643680/)), but not offered in every country.
- A public HTTPS address for NightShift. Muse runs in Meta's cloud and can't reach your computer.
- An agent from the **Agents** page.

## Connect

Muse has no form for an MCP address. You ask for the connection in chat. **None of this is confirmed by Meta, and we
haven't tried it.** One company connected its own server with a message like ours, with Streamable HTTP and OAuth
(third-party, [Arcade](https://www.arcade.dev/blog/connect-meta-muse-mcp-gateway/)). It says guides disagree and that this
may depend on your account and country.

1. Send Muse the message from the agent's page in NightShift.
2. Choose **Connect** on the card Muse shows. NightShift opens. Check the agent and approve.
3. Send the start message from the agent's page, and ask Muse to save it as a scheduled task. When Muse asks to use the
   connector, choose **Always allow** if it's offered.
4. In Muse, open **Settings > Permissions > Artifacts and scheduled tasks** and check the approvals for that task
   (official, [Meta](https://www.meta.com/help/superintelligence/1385290430137537/)).

**If the sign-in doesn't work**, use a token (third-party,
[Parallel](https://parallel.ai/articles/meta-muse-custom-integrations)). Choose **Another way**, then **Show a token**, and
send Muse this:

```text
Build a custom connector named NightShift for the MCP server at https://<your-address>/mcp. It uses streamable HTTP and a bearer token in the Authorization header. Ask me for the token with your secure credentials prompt. Then list its tools, call get_brief and show me the result. Save the connector as a skill.
```

Paste the token only into the secure credentials prompt, not into the chat.

## Check

Follow [Check that it worked](README.md#check-that-it-worked). Do its step 3 before you rely on Muse.

## Known problems

- **It may ask every time.** One developer chose "Always allow this site" and then saw a scheduled run call their
  server unattended (third-party, [test from October 2026](https://github.com/mxblmr/lane/pull/33)). Another guide says
  every call to its own connector needs a tap, and that "Always allow" isn't offered (third-party,
  [Crosswalk](https://crosswalk.to/agents/muse/custom-connector)). Your result decides whether Muse is usable here.
- **The free limit can run out.** Muse then stops until the limit resets. Use a longer interval.
- **401 errors** usually mean the token didn't go into the credentials store. Ask Muse to request it again.
- **Meta doesn't review custom connectors.** That includes this one.
