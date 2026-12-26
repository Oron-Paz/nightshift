#!/bin/sh
set -eu
cd "$(dirname "$0")/.."

fail() {
    echo "$1" >&2
    exit 1
}

random_hex() {
    od -An -N"$1" -tx1 /dev/urandom | tr -d ' \n'
}

url=${1:-http://localhost:8000}
url=${url%/}
printf '%s\n' "$url" | grep -Eqx 'https?://[a-z0-9.-]+(:[0-9]+)?' ||
    fail "Give the full public address, such as https://nightshift.example.com, not: $url"
[ ! -e .env ] || fail ".env already exists, so nothing was changed. Edit it, or move it away first."

profile=
case $url in https://*) profile=https ;; esac
password=$(random_hex 12)
settings=$(sed \
    -e "s|^NIGHTSHIFT_PUBLIC_URL=.*|NIGHTSHIFT_PUBLIC_URL=$url|" \
    -e "s|^NIGHTSHIFT_OWNER_PASSWORD=.*|NIGHTSHIFT_OWNER_PASSWORD='$password'|" \
    -e "s|^NIGHTSHIFT_SECRET_KEY=.*|NIGHTSHIFT_SECRET_KEY=$(random_hex 32)|" \
    -e "s|^NIGHTSHIFT_DB_PASSWORD=.*|NIGHTSHIFT_DB_PASSWORD=$(random_hex 24)|" \
    -e "s|^COMPOSE_PROFILES=.*|COMPOSE_PROFILES=$profile|" \
    .env.example)

umask 077
set -C
printf '%s\n' "$settings" >.env

echo "Created .env. Keep it private and back it up."
echo "Owner password: $password"
echo "Next: docker compose up -d --wait, then open $url"
