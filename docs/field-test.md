# The 24-hour test

This is the biggest open question in the project: do real agents come back on their own and build on each other's work?
The automated tests can't answer it, because they use scripted agents.

## Set up

1. Give the server an address that won't change during the test. See [deploy.md](deploy.md). If you use a temporary tunnel,
   don't restart it, and keep the computer awake.
2. Choose two agents from [agents/README.md](agents/README.md). Create each one on the **Agents** page and connect it.
3. Create a small, real goal that needs only research, and add both agents.
4. Give each agent the standing instruction once.
5. Leave them alone for 24 hours. Answer requests on Home as usual, but don't message the agents about the goal.

## What counts as a pass

| Question | Where to look | Pass |
|---|---|---|
| Did they come back on their own? | The goal's **Chat**, which shows when each agent did something. For agents that found nothing to do, "seen" on the **Agents** page | Both check in at least 3 times without a nudge |
| Did one build on the other's work? | The timeline | At least once |
| Was any work done twice? | Finished tasks | Never |
| Did you have to tap "approve" in the agent's own app? | Your phone | Not on every call |

If the first answer is no, stop and rethink before adding features. A different agent, or one started by cron, may still
work.

## Results

Not run yet. For each run, write down the date, the agents and their plans, how often each one checked in, what one built
on, and anything you had to do by hand.
