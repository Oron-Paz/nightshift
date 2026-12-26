#!/bin/sh
set -eu
cd "$(dirname "$0")/.."

fail() {
    echo "$1" >&2
    exit 1
}

set_public_url() {
    umask 077
    sed "s|^NIGHTSHIFT_PUBLIC_URL=.*|NIGHTSHIFT_PUBLIC_URL=$1|" .env >.env.tmp
    mv .env.tmp .env
    docker compose up -d --wait app
}

[ -f .env ] || fail "There is no .env yet. Run ./scripts/init.sh first."
current=$(sed -n 's/^NIGHTSHIFT_PUBLIC_URL=//p' .env)
case $current in
http://localhost:* | http://127.0.0.1:* | https://*.trycloudflare.com) ;;
*) fail "NIGHTSHIFT_PUBLIC_URL in .env is '$current'. A quick tunnel would replace it, so nothing was changed." ;;
esac

case ${1:-start} in
start)
    docker compose --profile tunnel up -d --wait
    url=$(docker compose logs --no-log-prefix tunnel |
        grep -Eo 'https://[a-z0-9]+(-[a-z0-9]+)+\.trycloudflare\.com' | tail -n 1)
    [ -n "$url" ] || fail "The tunnel started but gave no address. See: docker compose logs tunnel"
    set_public_url "$url"
    echo "Web UI:  $url"
    echo "MCP URL: $url/mcp"
    ;;
stop)
    docker compose --profile tunnel rm --stop --force tunnel
    port=$(docker compose config --format json app | sed -n 's/.*"published": "\([0-9]*\)".*/\1/p')
    set_public_url "http://localhost:$port"
    echo "Tunnel stopped. Web UI: http://localhost:$port"
    ;;
*)
    fail "Usage: ./scripts/tunnel.sh [start|stop]"
    ;;
esac
