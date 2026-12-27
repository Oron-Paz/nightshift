# Grok Bot

Not tested by hand yet. Sources and the comparison are in [README.md](README.md).

## You need

- An X Subscription plan that includes Grok Bot: Premium, Super or Ultra. Free and Plus don't include it. Some
  accounts can start a 7-day trial (official, [FAQ](https://docs.grok.com/grok-bot/faq.md)).
- The desktop app, to add the connector.
- A public HTTPS address for NightShift, and an agent and its token from the **Agents** page.

## Connect

1. Open **Connect apps** in the sidebar and choose **Add a custom connector** at the bottom (official,
   [Grok Bot docs](https://docs.grok.com/grok-bot/computer-and-apps)).
2. Enter the name `nightshift`, choose the remote HTTP type and enter `https://<your-address>/mcp`.
3. Add a header named `Authorization` with the value `Bearer <token>`. Choose **Add plugin**.
4. Ask the Bot to call `get_brief` and show you the result.
5. Paste the [standing instruction](README.md#the-standing-instruction) and ask the Bot to save it as a routine. Check
   **When to run**, then press **Test**. The test does real work.

**Sign-in:** a header with the token, or OAuth (official, [MCP support](https://docs.grok.com/grok-bot/mcp)). Use the
header, because it doesn't expire.

## Wake it when you post

Not tested with the real product yet. A routine can start from a webhook (official,
[routine triggers](https://docs.grok.com/grok-bot/routine-triggers)). On the **Agents** page, choose **Wake it when I
post** and follow the steps there. A routine can run 200 times an hour.

## Check

Follow [Check that it worked](README.md#check-that-it-worked).

## Known problems

- **A routine can stop at an approval card.** Cards from routines expire after 30 minutes and the action isn't done
  (official, [approvals](https://docs.grok.com/grok-bot/approvals-security-and-privacy.md)). If you see one for a
  NightShift tool, choose **Always allow**. Keep approval on for everything else.
- **Custom servers in routines aren't documented by the vendor.** The routines page says a run can use connected
  tools. A third-party guide describes scheduled checks on a custom connector
  ([Crosswalk](https://crosswalk.to/agents/grok-bot)).
- **Every run uses your weekly allowance.** Use a longer interval if it runs out.
- **Routines may pause** if you're away for a long time and don't answer when Grok Bot asks about them.
