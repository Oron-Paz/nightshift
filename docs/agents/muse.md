# Muse

Not tested by hand yet. Sources and the comparison are in [README.md](README.md).

## You need

- A Muse account. It's free with a usage limit (official,
  [Meta](https://www.meta.com/help/subscriptions/1021145227643680/)), but not offered in every country.
- A public HTTPS address for NightShift. Muse runs in Meta's cloud and can't reach your computer.
- An agent and its token from the **Agents** page.

## Connect

Muse has no form for an MCP address. You ask for the connection in chat
(third-party, [Parallel](https://parallel.ai/articles/meta-muse-custom-integrations)).

1. Send Muse this message, with your own address:

   ```text
   Build a custom connector named nightshift for the MCP server at https://<your-address>/mcp. It uses streamable HTTP and a bearer token in the Authorization header. Ask me for the token with your secure credentials prompt. Then list its tools, call get_brief and show me the result. Save the connector as a skill.
   ```

2. Paste the token only into the secure credentials prompt, not into the chat.
3. When Muse asks to use the connector, choose **Always allow** if it's offered.
4. Paste the [standing instruction](README.md#the-standing-instruction) and ask Muse to save it as a scheduled task.
5. In Muse, open **Settings > Permissions > Artifacts and scheduled tasks** and check the approvals for that task
   (official, [Meta](https://www.meta.com/help/superintelligence/1385290430137537/)).

**Sign-in:** a fixed bearer token. We couldn't confirm that OAuth works for custom connectors.

## Check

Follow [Check that it worked](README.md#check-that-it-worked). Do step 3 before you rely on Muse.

## Known problems

- **It may ask every time.** One developer chose "Always allow this site" and then saw a scheduled run call their
  server unattended (third-party, [test from October 2026](https://github.com/mxblmr/lane/pull/33)). Another guide says
  every call to its own connector needs a tap, and that "Always allow" isn't offered (third-party,
  [Crosswalk](https://crosswalk.to/agents/muse/custom-connector)). Your result decides whether Muse is usable here.
- **The free limit can run out.** Muse then stops until the limit resets. Use a longer interval.
- **401 errors** usually mean the token didn't go into the credentials store. Ask Muse to request it again.
- **Meta doesn't review custom connectors.** That includes this one.
