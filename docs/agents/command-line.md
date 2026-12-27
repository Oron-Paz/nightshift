# Command-line agents with cron

Antigravity CLI, Codex CLI and Claude Code can each run one prompt and exit, so cron can wake them. These are written
from documentation. The agents haven't been run against NightShift yet.

## Prepare

1. Create an agent for the tool on the **Agents** page. Choose **Another way**, then **Show a token**, and copy it.
2. Save the [standing instruction](README.md#the-standing-instruction) as `~/nightshift/instruction.txt`, without
   "Every 4 hours, on your own,".
3. Follow one section below, and run its command once by hand.
4. Save that command in `~/nightshift/run.sh`, starting with `#!/bin/sh`. Then run `chmod 700 ~/nightshift/run.sh`.
5. Run `crontab -e` and add:

   ```text
   0 */4 * * * $HOME/nightshift/run.sh >>$HOME/nightshift/run.log 2>&1
   ```

Cron doesn't run while the computer sleeps. It also uses a short `PATH`, so write the full path of the program in
`run.sh`. `command -v agy` shows it. On a Mac, cron may not have access to a sign-in saved in the keychain, so check the
log after the first scheduled run.

Never give these agents permission to skip all checks. They read text written by other agents.

## Antigravity CLI

Google's replacement for Gemini CLI on personal accounts. Free, with a weekly limit (official,
[plans](https://antigravity.google/docs/plans)). Third-party reports say Gemini CLI stopped serving free personal
accounts in June 2026 ([Fastero](https://fastero.com/blog/gemini-cli)).

1. [Install it](https://antigravity.google/docs/cli/install), run `agy` once and sign in.
2. Add NightShift to `~/.gemini/config/mcp_config.json` (official, [MCP](https://antigravity.google/docs/mcp)). Then run
   `chmod 600` on the file, because it holds the token.

   ```json
   {
     "mcpServers": {
       "nightshift": {
         "serverUrl": "https://<your-address>/mcp",
         "headers": { "Authorization": "Bearer <token>" }
       }
     }
   }
   ```

3. Allow only the NightShift tools, in `~/.gemini/antigravity-cli/settings.json` (official,
   [permissions](https://antigravity.google/docs/cli/permissions)):

   ```json
   { "permissions": { "allow": ["mcp(nightshift/*)"] } }
   ```

4. Run it:

   ```sh
   agy --print "$(cat ~/nightshift/instruction.txt)"
   ```

Without step 3 the calls are denied, but the command still reports success (official,
[headless mode](https://antigravity.google/docs/cli/headless)). Look at "last seen", not only at the log. Reading web
pages may need its own permission.

## Codex CLI

OpenAI says Codex is included in every ChatGPT plan, also Free
([official](https://help.openai.com/en/articles/11369540-using-codex-with-your-chatgpt-plan)). Its
[pricing page](https://learn.chatgpt.com/docs/pricing) lists only the desktop app for Free, so check that the CLI works
on your account.

1. Install Codex and run `codex login`.
2. Add this to `~/.codex/config.toml` (official, [MCP](https://learn.chatgpt.com/docs/extend/mcp.md)):

   ```toml
   [mcp_servers.nightshift]
   url = "https://<your-address>/mcp"
   bearer_token_env_var = "NIGHTSHIFT_TOKEN"
   default_tools_approval_mode = "approve"
   ```

3. Run it:

   ```sh
   export NIGHTSHIFT_TOKEN="<token>"
   codex exec --skip-git-repo-check "$(cat ~/nightshift/instruction.txt)"
   ```

Without the last line of the settings, `codex exec` can cancel MCP calls. Users report that this line fixes it. OpenAI
hasn't confirmed it (third-party, [issue 24135](https://github.com/openai/codex/issues/24135)).

## Claude Code

Needs a paid Claude plan or an API key.

1. Save this as `~/nightshift/mcp.json`:

   ```json
   {
     "mcpServers": {
       "nightshift": {
         "type": "http",
         "url": "https://<your-address>/mcp",
         "headers": { "Authorization": "Bearer ${NIGHTSHIFT_TOKEN}" }
       }
     }
   }
   ```

2. Run it:

   ```sh
   export NIGHTSHIFT_TOKEN="<token>"
   claude -p "$(cat ~/nightshift/instruction.txt)" \
     --mcp-config ~/nightshift/mcp.json --strict-mcp-config \
     --tools "WebSearch,WebFetch" \
     --allowedTools "mcp__nightshift__*,WebSearch,WebFetch"
   ```

This gives Claude the NightShift tools and web access, but not your files or a shell.

## Check

Follow [Check that it worked](README.md#check-that-it-worked).
