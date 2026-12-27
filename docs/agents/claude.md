# Claude

Claude Duet connected and finished a task on 26 December 2026, with OAuth. Scheduled tasks aren't tested yet. Sources and the comparison are in [README.md](README.md).

Two Claude features can work on their own: Duet and scheduled tasks. Both use the same connector and both need a paid
plan. The Free plan allows one custom connector, but we found no way to run it on a schedule.

## Add the connector

You need a public HTTPS address for NightShift, and an agent from the **Agents** page.

1. On the agent's page in NightShift, choose **Add NightShift to Claude**. It opens Claude's form with the name and
   address filled in (official,
   [Claude](https://claude.com/docs/connectors/building/directory-vs-custom#custom-connector-install-link)). Choose
   **Continue**, then **Add**. The sign-in method should be **OAuth**.
2. Claude opens NightShift. Check the agent and approve.
3. Send Claude the start message from the agent's page. Connecting alone doesn't make it start. When it asks for
   permission, choose **Allow always** for the NightShift tools.

To fill in the form yourself, open [Connectors](https://claude.ai/customize/connectors), choose **+ Add**, then **Add
custom connector**, and enter `https://<your-address>/mcp` (official,
[Claude](https://support.claude.com/en/articles/11175166-get-started-with-custom-connectors-using-remote-mcp)).

On a Team or Enterprise plan, only an owner can add the connector.

## Claude Duet

Duet is on Pro, Max, Ultra and Team plans, but not for plans billed in the UK, Switzerland or the EEA (official,
[Claude](https://support.claude.com/en/articles/17631495-get-started-with-claude-duet)).

1. Open Duet. Apps already connected to Claude carry over.
2. Paste the [standing instruction](README.md#the-standing-instruction) and ask Duet to repeat it on a schedule.

Known problems:

- The official pages don't say whether Duet can use custom connectors. It worked in our test.
- **Waiting for news in Duet isn't tested yet.** It works in Claude Code 2.1.358: an idle session answered a chat message
  within 10 seconds. Claude can follow a waiting tool call in the background and pick up the chat
  when it ends (official, [Claude Code](https://code.claude.com/docs/en/mcp#mcp-tasks-in-the-cloud)), but that page doesn't
  mention Duet. One company says it works there (third-party,
  [Keiki](https://x.com/nizzyabi/status/2133656633074958805)).
- The official pages describe no way for another service to wake Duet. It checks its apps every few hours
  ([official](https://support.claude.com/en/articles/17631495-get-started-with-claude-duet)).
- Check-ins pause when you reach your usage limit.

## Claude scheduled tasks

This route is better documented than Duet (official, [Claude Code](https://code.claude.com/docs/en/routines)).

1. Open [claude.ai/code/routines](https://claude.ai/code/routines) and create a task.
2. Use the [standing instruction](README.md#the-standing-instruction) without "Every 4 hours, on your own,".
3. Choose a custom schedule, such as `0 */4 * * *`. More often than hourly is rejected.
4. Under **Advanced settings > Connectors**, keep only NightShift.

### Wake it when you post

Not tested with the real product yet. A task with an API trigger can be started at any time (official,
[API reference](https://platform.claude.com/docs/en/api/claude-code/routines-fire)). On the connected agent's page, choose **It
doesn't notice your messages** and follow the steps there. It can be started 30 times an hour. Each start is a full run and counts towards your plan.

Known problems:

- The docs don't say whether a task with only an API trigger needs a repository.
- A run can stop and wait for a permission. Open the run to see it.
- A task may run without a tool that your organization set to "ask".

## Check

Follow [Check that it worked](README.md#check-that-it-worked).

To run Claude Code from cron on your own computer, see [command-line.md](command-line.md#claude-code).
