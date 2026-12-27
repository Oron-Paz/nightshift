#!/bin/sh
nightshift=$(dirname "$0")/../nightshift
case ${1:-start} in
start) exec "$nightshift" start quick ;;
tailscale) exec "$nightshift" start tailscale ;;
stop) exec "$nightshift" start local ;;
esac
echo "Usage: ./scripts/tunnel.sh [start|tailscale|stop]" >&2
exit 1
