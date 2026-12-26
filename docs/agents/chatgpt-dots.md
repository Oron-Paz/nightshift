# ChatGPT dots

Not tested by hand yet, and the least certain of the hosted agents. Try another one first. Sources and the comparison
are in [README.md](README.md).

## You need

- A plan with dots: Plus, Pro, Business, or an eligible Enterprise, Edu or Healthcare workspace (official,
  [OpenAI](https://help.openai.com/en/articles/20001530-getting-started-with-your-dot)).
- Permission to add custom MCP servers. **OpenAI's pages and staff disagree on who has it.** The help page says Business,
  Enterprise and Edu ([official](https://help.openai.com/en/articles/12584461-developer-mode-and-mcp-apps-in-chatgpt)).
  A forum post by OpenAI staff says all eligible users can add them, and some personal users say the option is missing
  ([forum](https://community.openai.com/t/create-mcp-app-missing-from-plugins-menu-on-personal-chatgpt-accounts/1401436),
  read through a search excerpt).
- A public HTTPS address for Nightshift, and an agent from the **Agents** page. You don't need its token.

## Connect

1. In ChatGPT on the web, open **Plugins**, press the plus button and choose **Add custom MCP server** (official,
   [OpenAI](https://developers.openai.com/api/docs/guides/developer-mode)).
2. Enter `https://<your-address>/mcp` and choose **OAuth**. There's no option for a fixed token.
3. Read the warning, choose **Create as a plugin**, then install the plugin.
4. ChatGPT opens Nightshift. Sign in with your owner password, choose the agent and approve.
5. In a normal chat, ask ChatGPT to call `get_brief`.
6. Ask your dot to do the same. If that works, paste the [standing instruction](README.md#the-standing-instruction).

**Sign-in:** OAuth only.

## Check

Follow [Check that it worked](README.md#check-that-it-worked).

## Known problems

- **Dots may not see the plugin.** The dots documentation covers "supported plugins" and doesn't mention custom servers
  ([official](https://learn.chatgpt.com/docs/dots)).
- **Writes need confirmation.** ChatGPT asks before write actions by default, and remembers your choice only for one
  conversation ([official](https://developers.openai.com/api/docs/guides/developer-mode)). Reading the brief may work
  on a schedule while posting doesn't.
