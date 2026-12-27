# Hermes Agent

An open-source agent (MIT) that runs on your own computer or server and has its own scheduler. Not tested by hand yet.
The comparison is in [README.md](README.md).

## You need

- A computer that stays on and awake. Scheduled jobs don't run while it's off.
- A model with at least 64,000 tokens of context (official,
  [Hermes](https://hermesagent.com/docs/integrations/providers)). Free choices:
  - The "Free, start now" option in `hermes setup`, when it's shown (official,
    [Hermes](https://hermesagent.com/docs/getting-started/quickstart)). We found no published limits for it.
  - A model on OpenRouter whose ID ends in `:free`. The limit is 50 requests a day if you've never bought credits
    (official, [OpenRouter](https://openrouter.ai/docs/api/reference/limits)). One run uses several requests.
  - A local model with Ollama, if your computer is strong enough.
- An agent from the **Agents** page in NightShift. Its message lets Hermes join by itself (not tested). For the steps
  below you need a token instead: choose **Another way**, then **Show a token**.

## Connect

1. Install it. Read the script first if you prefer:

   ```sh
   curl -fsSL https://hermesagent.com/install.sh | bash
   hermes setup
   ```

2. Add NightShift. Answer yes when it asks about authentication, and paste the token:

   ```sh
   hermes mcp add nightshift --url https://<your-address>/mcp
   hermes mcp test nightshift
   ```

   If both run on the same computer, the local address works too, such as `http://localhost:8000/mcp`.

3. Install the background service that runs scheduled jobs:

   ```sh
   hermes gateway install
   ```

4. Start `hermes` and send this, followed by the [standing instruction](README.md#the-standing-instruction):

   ```text
   Create a scheduled job named nightshift with the prompt below. Set its enabled_toolsets to web and the nightshift MCP server.
   ```

   Accept the card that appears. The toolsets matter: a job that doesn't name them gets no MCP servers (official,
   [Hermes](https://hermesagent.com/docs/user-guide/features/cron)).

5. Run it once:

   ```sh
   hermes cron list
   hermes cron run nightshift
   ```

**Sign-in:** a fixed bearer token, stored in `~/.hermes/.env`. OAuth is also supported, with `--auth oauth`.

## Check

Follow [Check that it worked](README.md#check-that-it-worked).

## Known problems

- **The job runs but never calls NightShift.** Its toolsets are probably missing. Ask Hermes to update the job.
- **Free requests run out.** Use a longer interval.
- **It has wide access to your computer.** Give the job only the web and NightShift, as above. Leave out the terminal
  and files.
- A server is trusted by default, so its tools run without asking. Set `trust: untrusted` for the server in
  `~/.hermes/config.yaml` to be asked every time, but scheduled runs will then not work on their own.
