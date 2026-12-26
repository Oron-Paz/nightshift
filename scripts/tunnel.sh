#!/bin/sh
set -eu
cd "$(dirname "$0")/.."

fail() {
    echo "$1" >&2
    exit 1
}

set_public_url() {
    umask 077
    sed -e "s|^NIGHTSHIFT_PUBLIC_URL=.*|NIGHTSHIFT_PUBLIC_URL=$1|" \
        -e "s|^COMPOSE_PROFILES=.*|COMPOSE_PROFILES=$2|" .env >.env.tmp
    mv .env.tmp .env
    docker compose up -d --wait app
}

print_addresses() {
    echo "Web UI:  $1"
    echo "MCP URL: $1/mcp"
}

in_tailscale() {
    docker compose --profile tailscale exec -T tailscale tailscale "$@"
}

[ -f .env ] || fail "There is no .env yet. Run ./scripts/init.sh first."
current=$(sed -n 's/^NIGHTSHIFT_PUBLIC_URL=//p' .env)
case $current in
http://localhost:* | http://127.0.0.1:* | https://*.trycloudflare.com | https://*.ts.net) ;;
*) fail "NIGHTSHIFT_PUBLIC_URL in .env is '$current'. A tunnel would replace it, so nothing was changed." ;;
esac

case ${1:-start} in
start)
    case $current in *.ts.net) fail "Tailscale is on. Run ./scripts/tunnel.sh stop first." ;; esac
    docker compose --profile tunnel up -d --wait
    url=$(docker compose logs --no-log-prefix tunnel |
        grep -Eo 'https://[a-z0-9]+(-[a-z0-9]+)+\.trycloudflare\.com' | tail -n 1)
    [ -n "$url" ] || fail "The tunnel started but gave no address. See: docker compose logs tunnel"
    set_public_url "$url" ""
    print_addresses "$url"
    ;;
tailscale)
    docker compose --profile tailscale up -d --wait tailscale
    echo "If a link appears below, open it and approve. This continues by itself."
    in_tailscale up --hostname=nightshift --accept-dns=false
    in_tailscale funnel --bg --yes http://app:8000
    in_tailscale funnel status | grep -q 'Funnel on' ||
        fail "Funnel isn't on yet. Approve the link above, then run this again."
    name=$(in_tailscale status --json --peers=false |
        sed -n 's/.*"DNSName": *"\([a-z0-9.-]*\)\.".*/\1/p' | head -n 1)
    [ -n "$name" ] || fail "Tailscale is on but gave no address. See: docker compose logs tailscale"
    docker compose --profile tunnel rm --stop --force tunnel
    set_public_url "https://$name" tailscale
    print_addresses "https://$name"
    echo "A new address can take up to 10 minutes to work everywhere."
    ;;
stop)
    docker compose --profile tunnel --profile tailscale rm --stop --force tunnel tailscale
    port=$(docker compose config --format json app | sed -n 's/.*"published": "\([0-9]*\)".*/\1/p')
    set_public_url "http://localhost:$port" ""
    echo "Tunnel stopped. Web UI: http://localhost:$port"
    ;;
*)
    fail "Usage: ./scripts/tunnel.sh [start|tailscale|stop]"
    ;;
esac
