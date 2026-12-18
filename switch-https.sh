#!/bin/sh
set -eu
umask 077

host=${1:?Usage: sudo sh switch-https.sh nas.example.net}
if ! printf '%s\n' "$host" | grep -Eq '^[a-zA-Z0-9]([a-zA-Z0-9-]*[a-zA-Z0-9])?(\.[a-zA-Z0-9]([a-zA-Z0-9-]*[a-zA-Z0-9])?)+$'; then
  echo 'Provide the NAS hostname without a protocol, port, or path.' >&2
  exit 1
fi
if [ "$(id -u)" -ne 0 ]; then
  echo 'Run this script with sudo on the NAS.' >&2
  exit 1
fi
cd "$(dirname "$0")"
if [ -f docs-edge/compose.yaml ]; then
  echo "Public HTTPS edge already installed. Use the regular ZIP deployment." >&2
  exit 1
fi
case "$(pwd -P)" in
  /volume[0-9]*/*) ;;
  *) echo 'Run from the existing application folder in a Synology shared folder.' >&2; exit 1 ;;
esac
if [ ! -f .env ] || [ ! -f .deploy.env ]; then
  echo 'The current Compose configuration is missing.' >&2
  exit 1
fi

mkdir .deploy.lock || { echo 'Another deployment is running.' >&2; exit 1; }
trap 'rm -f .deploy.lock/public.env .deploy.lock/image.env; rmdir .deploy.lock' EXIT
stamp="$(date -u +%Y%m%dT%H%M%SZ)"
previous="$(sed -n 's/^DOCS_IMAGE=//p' .deploy.env)"
[ -n "$previous" ] || { echo 'No previous image is recorded.' >&2; exit 1; }
candidate="nas-docs:public-$stamp"

old_compose() {
  DOCS_IMAGE="$previous" docker compose --env-file .env "$@"
}
new_compose() {
  DOCS_IMAGE="$candidate" docker compose --env-file .deploy.lock/public.env "$@"
}

docker build --tag "$candidate" .
sed '/^DOCS_ORIGIN=/d; /^DOCS_VIEWER_ORIGIN=/d; /^DOCS_LOCAL_PORT=/d; /^DOCS_VIEWER_LOCAL_PORT=/d; /^DOCS_PUBLIC_HTTPS=/d' .env > .deploy.lock/public.env
printf '\nDOCS_ORIGIN=https://%s:18443\nDOCS_VIEWER_ORIGIN=https://%s:18444\nDOCS_LOCAL_PORT=18080\nDOCS_VIEWER_LOCAL_PORT=18081\nDOCS_PUBLIC_HTTPS=1\n' "$host" "$host" >> .deploy.lock/public.env
new_compose config -q

old_compose exec -T docs python manage.py backup "/backups/pre-https-$stamp.sqlite3"
cp .env "backups/settings-pre-https-$stamp.env"
if ! new_compose up -d --wait docs; then
  echo 'The HTTPS release failed. Restoring the previous container.' >&2
  old_compose up -d --wait docs
  exit 1
fi
printf 'DOCS_IMAGE=%s\n' "$candidate" > .deploy.lock/image.env
mv .deploy.lock/public.env .env
mv .deploy.lock/image.env .deploy.env
printf 'App: https://%s:18443\nViewer: https://%s:18444\n' "$host" "$host"
printf 'Use DSM HTTPS reverse proxy targets 127.0.0.1:18080 and 127.0.0.1:18081.\n'
