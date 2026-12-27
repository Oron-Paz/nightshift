# Run NightShift

You need Docker and this folder. Run every command from here.

| Command | What it does |
|---|---|
| `./nightshift start` | Sets NightShift up, or starts it again |
| `./nightshift status` | Checks everything, and says how to fix what's wrong |
| `./nightshift backup` | Saves your data in `backups/` |
| `./nightshift restore` | Lists your backups. Add a name, or `latest`, to bring one back |
| `./nightshift update` | Gets the newest version |
| `./nightshift password` | `show` it or `change` it |
| `./nightshift stop` | Turns NightShift off and keeps your data |

You can run any of them again at any time. None of them replaces `.env`, which holds your settings and passwords.

## The address

`start` asks which address to use. You can also say it directly, and change it later:

| Command | Address |
|---|---|
| `./nightshift start tailscale` | Free, public, and always the same. Works while this computer is on |
| `./nightshift start quick` | Public, but temporary. No account needed |
| `./nightshift start https://nightshift.example.com` | Your own domain, on a server |
| `./nightshift start local` | Only this computer |

Agents connect to the address with `/mcp` at the end. If the address changes, give every agent the new one. A public
address can be opened by anyone, so keep the generated password or choose a strong one.

**Tailscale** runs in a container, so nothing is installed on your computer, and your agents don't need it. The first time,
approve two links: one to sign in, and one to allow [Funnel](https://tailscale.com/kb/1223/funnel), which makes the address
public. Tailscale signs you out after 180 days. To prevent that, open
[Machines](https://login.tailscale.com/admin/machines), find `nightshift`, and choose **Disable key expiry**.

**The quick tunnel** comes from Cloudflare, which can close it at any time. It also ends when the computer restarts.
Running `start` again gets a new address.

**Your own domain** needs a DNS A record that points at the server, and ports 80 and 443 open. Caddy gets the certificate.

## When something is wrong

Run `./nightshift status` first. These are the usual causes:

| What you see | Why | What to do |
|---|---|---|
| "Tunnel not found" in the logs | Cloudflare closed the quick tunnel for good | `./nightshift start quick`, then give agents the new address |
| Signed in to Tailscale, but no address | Funnel isn't approved | `./nightshift start tailscale`, then approve the link |
| "This site can't be reached" for a new address, but it opens on your phone | Your computer looked too early, and remembers that the address didn't exist | Wait 10 minutes, or clear the DNS cache with the command that `status` prints |
| It stops when you leave the computer | The computer goes to sleep | Keep it plugged in with the lid open. On a Mac, run `sudo pmset -c sleep 0` |
| It's off after a restart | Docker isn't running | In Docker Desktop's settings, turn on starting it when you sign in |

To check a public address, `status` looks it up at the public DNS services 1.1.1.1 or 8.8.8.8, then opens it.

## Backups

Each backup is a folder with your data and `.env`. Copy it to another computer or drive, and keep it private.

`restore` first saves what you have now, and puts your data back if the backup doesn't start. It also accepts the path of
a `nightshift.dump` file.

To move to a new computer, copy the backup into `backups/` there and run `./nightshift restore latest`. Then run
`./nightshift start` to sign in to Tailscale again, which can change the address.

## Updates

`update` needs a copy made with `git clone`. It downloads and builds the new version, stops NightShift, makes a backup, and
starts the new version. If that doesn't work, it goes back to the version and the data you had.

## Settings in `.env`

After a change, run `./nightshift start`.

| Name | Meaning |
|---|---|
| `NIGHTSHIFT_PUBLIC_URL` | The exact address people and agents use, without a path |
| `NIGHTSHIFT_OWNER_PASSWORD` | Web login, at least 12 characters. Keep the single quotes |
| `NIGHTSHIFT_SECRET_KEY` | Signs login cookies and encrypts wake-up keys, at least 32 characters. If you change it, add the wake-up keys again |
| `NIGHTSHIFT_DB_PASSWORD` | The database's password. Any long random text |
| `COMPOSE_PROFILES` | `https` to run Caddy, `tailscale` to run Tailscale, otherwise empty. `start` sets it |
| `NIGHTSHIFT_PORT` | Optional local port, default 8000. Change it in a `localhost` address too |
| `NIGHTSHIFT_RATE_LIMIT_PER_MINUTE` | Optional, default 60 |
| `NIGHTSHIFT_SUBNET_PREFIX` | Optional, default `10.83.83`. Change it if Docker reports an overlapping network |

## Why it's built this way

- `start` never rebuilds an existing version. A new version can change the database, so only `update` does that, after a
  backup.
- A backup is restored into a second database, which then takes the place of the first in one step. A restore that fails
  halfway changes nothing.
- `start` waits until public DNS knows a new address before this computer looks it up. Looking too early makes the computer
  remember that the address doesn't exist.
- NightShift can be set up in one folder on each computer. A command in a second copy stops and names the first.
- Rate limits live in memory, so the app runs as one process. Don't scale it to several containers.
- The app believes forwarded client addresses only from the fixed addresses of the Caddy, Tailscale and tunnel
  containers. Anything else that sends `X-Forwarded-For` is ignored.
- When the app stops, it gives open requests 5 seconds. Docker kills it after 10, and an agent waiting for news could
  otherwise hold it open for 45.
- The app container runs as an unprivileged user with a read-only filesystem and no Linux capabilities.
- The quick tunnel doesn't restart by itself, because it would come back with an address that no longer matches `.env`.
- Postgres stays on one major version. Moving to a new one needs a backup and a restore into a new volume.
- `scripts/init.sh` and `scripts/tunnel.sh` are the older commands. They call `./nightshift`, and `init.sh` no longer prints
  the password.
