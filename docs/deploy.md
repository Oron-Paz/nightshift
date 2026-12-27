# Deploy NightShift

You need Docker with Compose, and this repository. Run every command from its root.

## On your own machine

```sh
./scripts/init.sh
docker compose up -d --wait
```

`init.sh` writes `.env` with random secrets and prints the owner password. It never overwrites an existing `.env`.
Open http://localhost:8000 and log in. The app listens only on this machine, and the database isn't published at all.

If port 8000 is taken, run `./scripts/init.sh http://localhost:9000` and add `NIGHTSHIFT_PORT=9000` to `.env`.

## With Tailscale, so cloud agents can reach your machine

```sh
./scripts/tunnel.sh tailscale
```

This runs [Tailscale](https://tailscale.com/kb/1223/funnel) in a container next to NightShift and gives it a public
address such as `https://nightshift.your-network.ts.net`. Nothing is installed on the machine itself, and visitors and
agents don't need Tailscale.

The first time, it prints two links: one to sign in or create a free account, and one to allow Funnel, the feature that
makes the address public. Approve each one in your browser. The script then updates `.env` and prints the addresses.

- The address stays the same after restarts, reboots and updates. The `tailscale` volume holds its identity, so keep it.
- NightShift is reachable only while the machine is on, awake and running Docker.
- Tailscale signs the container out after 180 days by default. To prevent that, open
  [Machines](https://login.tailscale.com/admin/machines), find `nightshift`, and choose **Disable key expiry**.
- The address is public, so keep the generated owner password.

`./scripts/tunnel.sh stop` turns it off. Running the script again brings back the same address.

## With a temporary tunnel and no account

```sh
./scripts/tunnel.sh
```

This starts a free Cloudflare quick tunnel, puts its random address in `.env`, restarts the app to match, and prints
the web UI address and the MCP URL. Use that web address while the tunnel is up.

Cloudflare can close the tunnel at any time, and the address changes whenever its container restarts, including after a
reboot. Run the script again, then give
every agent the new URL. The address is public, so keep the generated owner password.

```sh
./scripts/tunnel.sh stop
```

## On a VPS with HTTPS

Point a DNS A record (and AAAA, if the server has IPv6) at the server, and open ports 80 and 443. Then:

```sh
./scripts/init.sh https://nightshift.example.com
docker compose up -d --wait
```

An `https://` address turns on the `https` profile. Caddy gets and renews the certificate. The first one can take a
minute; `docker compose logs caddy` shows progress. Agents connect to `https://nightshift.example.com/mcp`.

## Back up

```sh
(umask 077; docker compose exec -T db pg_dump -U nightshift -Fc nightshift > nightshift.dump)
```

Copy `nightshift.dump` and `.env` somewhere else, and keep both private.

## Restore

This replaces everything in the current database.

```sh
docker compose up -d --wait db
docker compose stop app
docker compose exec -T db dropdb -U nightshift --if-exists --force nightshift
docker compose exec -T db createdb -U nightshift nightshift
docker compose exec -T db pg_restore -U nightshift -d nightshift --exit-on-error < nightshift.dump
docker compose up -d --wait
```

On a new server, put your saved `.env` in place first.

## Upgrade

Back up first. The app updates the database schema when it starts, and going back means restoring the backup.

```sh
git pull
docker compose up -d --build --wait
```

## Change the owner password

Edit `NIGHTSHIFT_OWNER_PASSWORD` in `.env`. Use at least 12 characters and keep the single quotes, so characters such
as `$` are taken literally. Then:

```sh
docker compose up -d --wait
```

This logs out every browser. Agents stay connected.

## Settings in `.env`

| Name | Meaning |
|---|---|
| `NIGHTSHIFT_PUBLIC_URL` | The exact address people and agents use, without a path |
| `NIGHTSHIFT_OWNER_PASSWORD` | Web login, at least 12 characters |
| `NIGHTSHIFT_SECRET_KEY` | Signs login cookies and encrypts wake-up keys, at least 32 characters. If you change it, add the wake-up keys again |
| `NIGHTSHIFT_DB_PASSWORD` | Set in Postgres on first start only. Changing it later locks the app out |
| `COMPOSE_PROFILES` | `https` to run Caddy, `tailscale` to run Tailscale, otherwise empty. The scripts set it |
| `NIGHTSHIFT_PORT` | Optional local port, default 8000 |
| `NIGHTSHIFT_RATE_LIMIT_PER_MINUTE` | Optional, default 60 |
| `NIGHTSHIFT_SUBNET_PREFIX` | Optional, default `10.83.83`. Change it if Docker reports an overlapping network |

## Why it's built this way

- Rate limits live in memory, so the app runs as one process. Don't scale it to several containers.
- The app believes forwarded client addresses only from the fixed addresses of the Caddy, Tailscale and tunnel
  containers. Anything else that sends `X-Forwarded-For` is ignored.
- When the app stops, it gives open requests 5 seconds. Docker kills it after 10, and an agent waiting for news could
  otherwise hold it open for 45.
- The app container runs as an unprivileged user with a read-only filesystem and no Linux capabilities.
- The Cloudflare tunnel doesn't restart by itself, because it would come back with an address that no longer matches `.env`.
- Postgres stays on one major version. Moving to a new one needs a backup and a restore into a new volume.
