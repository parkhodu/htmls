#!/bin/sh
set -eu
umask 077

if [ "$(id -u)" -ne 0 ]; then
  echo 'Run this script with sudo on the NAS.' >&2
  exit 1
fi
cd "$(dirname "$0")"
case "$(pwd -P)" in
  /volume[0-9]*/*) ;;
  *) echo 'Extract this package into a Synology shared folder under /volumeN.' >&2; exit 1 ;;
esac
if [ -e .deploy.env ]; then
  echo 'A release already exists here. Use the existing deployment configuration.' >&2
  exit 1
fi
if [ -e .env ]; then
  echo 'This directory already contains .env. Use a new application directory for the first deployment.' >&2
  exit 1
fi

mkdir .deploy.lock || { echo 'Another deployment is running.' >&2; exit 1; }
trap 'rm -f .deploy.lock/environment; rmdir .deploy.lock' EXIT
tailscale_bin="$(command -v tailscale || true)"
[ -n "$tailscale_bin" ] || tailscale_bin=/usr/local/bin/tailscale
docker info --format '{{.ServerVersion}}' >/dev/null
"$tailscale_bin" serve status --json >/dev/null

image=nas-docs:bootstrap
docker build --tag "$image" .
decode() {
  docker run --rm -i --network none "$image" python -c "$1"
}

host="$("$tailscale_bin" status --json | decode '
import json, re, sys
s = json.load(sys.stdin)
if s.get("BackendState") != "Running":
    sys.exit("Sign in to Tailscale on the NAS first.")
host = (s.get("Self") or {}).get("DNSName", "").rstrip(".")
if not re.fullmatch(r"[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)+\.ts\.net", host):
    sys.exit("The NAS does not have an eligible Tailscale DNS name.")
print(host)
')"

app_port=8443
viewer_port=10000
app_local=18080
viewer_local=18081
"$tailscale_bin" serve status --json | decode "
import json, sys
state = json.load(sys.stdin) or {}
ports = {'$app_port', '$viewer_port'}
entries = (state.get('TCP') or {}).keys()
web = (state.get('Web') or {}).keys()
funnel = [key for key, active in (state.get('AllowFunnel') or {}).items() if active]
if ports.intersection([*entries, *(key.rsplit(':',1)[-1] for key in [*web, *funnel])]):
    sys.exit('Tailscale already uses 8443 or 10000. Stop here to preserve the existing config.')
"

if [ ! -e backups ]; then
  mkdir -m 700 backups
  chown 10001:10001 backups
fi
docker run --rm --network none -v "$(pwd -P)/backups:/backups" "$image" +  python -c 'import os, sys; sys.exit(0 if os.access("/backups", os.W_OK) else "The existing backups folder must be writable by UID 10001.")'

printf 'DOCS_ORIGIN=https://%s:%s\nDOCS_VIEWER_ORIGIN=https://%s:%s\nDOCS_LOCAL_PORT=%s\nDOCS_VIEWER_LOCAL_PORT=%s\n' +  "$host" "$app_port" "$host" "$viewer_port" "$app_local" "$viewer_local" > .deploy.lock/environment
compose() {
  DOCS_IMAGE="$image" docker compose --env-file .deploy.lock/environment "$@"
}
compose config -q
compose up -d --wait docs

# Save the working Compose configuration before touching the Tailscale proxy.
mv .deploy.lock/environment .env
printf 'DOCS_IMAGE=%s\n' "$image" > .deploy.env
"$tailscale_bin" serve --bg --https="$app_port" "http://127.0.0.1:$app_local"
"$tailscale_bin" serve --bg --https="$viewer_port" "http://127.0.0.1:$viewer_local"
printf '\nApp: https://%s:%s\nViewer: https://%s:%s\n' "$host" "$app_port" "$host" "$viewer_port"
printf 'Create the initial app account with:\n  docker compose --env-file .env --env-file .deploy.env exec docs python manage.py user owner --admin\n'
