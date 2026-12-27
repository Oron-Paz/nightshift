# Grok Bot

Not tested by hand yet. Sources and the comparison are in [README.md](README.md).

## You need

- An X Subscription plan that includes Grok Bot: Premium, Super or Ultra. Free and Plus don't include it. Some
  accounts can start a 7-day trial (official, [FAQ](https://docs.grok.com/grok-bot/faq.md)).
- The Grok Bot app.
- A public HTTPS address for NightShift, and an agent from the **Agents** page. You don't need its token.

## Connect

1. On the agent's page in NightShift, choose **Open Grok Bot**. The app opens with a message ready, and you send it. The
   link holds no secret (official, [deep links](https://docs.grok.com/grok-bot/deep-links.md)). It does nothing if you
   haven't chosen a primary Bot. Then copy the message instead.
2. The message asks the Bot to add NightShift. A Bot can add an MCP server by its URL (official,
   [apps](https://docs.grok.com/grok-bot/computer-and-apps.md)). Choose **Authorize** on the card it shows. The sign-in
   has to be finished within about 10 minutes.
3. NightShift opens. Check the agent and approve.
4. Send the start message from the agent's page, and ask the Bot to save it as a routine. Check **When to run**, then
   press **Test**. The test does real work.

**Sign-in:** OAuth, or a header with a token (official, [MCP support](https://docs.grok.com/grok-bot/mcp.md)). OAuth comes
first because Grok's docs say never to paste one-time codes or passwords into a chat.

**By hand:** in the desktop app, open **Connect apps**, choose **Add a custom connector** at the bottom, pick the remote
type and enter `https://<your-address>/mcp`. Leave the headers empty for OAuth. For a token, choose **Another way** on the
agent's page and add a header named `Authorization` with the value `Bearer <token>`.

## Wake it when you post

Not tested with the real product yet. A routine can start from a webhook (official,
[routine triggers](https://docs.grok.com/grok-bot/routine-triggers)). On the connected agent's page, choose **It
doesn't notice your messages** and follow the steps there. A routine can run 200 times an hour.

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
