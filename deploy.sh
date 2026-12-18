#!/bin/sh
set -eu
umask 077

image=${1:?Provide the immutable image digest}
if ! printf '%s\n' "$image" | grep -Eq '^ghcr\.io/[a-z0-9_./-]+@sha256:[0-9a-f]{64}$'; then
  echo 'Expected a GHCR image digest' >&2
  exit 1
fi
cd "$(dirname "$0")"
mkdir .deploy.lock || { echo 'Deployment already running' >&2; exit 1; }
trap 'rm -f .deploy.lock/state; rmdir .deploy.lock' EXIT
mkdir -p backups

compose() {
  docker compose --env-file .env "$@"
}

if [ -f .deploy.env ]; then
  previous="$(sed -n 's/^DOCS_IMAGE=//p' .deploy.env)"
else
  previous=''
fi
export DOCS_IMAGE="$image"
compose config -q
compose pull docs
if [ -n "$previous" ]; then
  stamp="$(date -u +%Y%m%dT%H%M%SZ)"
  DOCS_IMAGE="$previous" compose exec -T docs python manage.py backup "/backups/predeploy-$stamp.sqlite3"
fi

healthy() {
  counter=0
  while [ "$counter" -lt 14 ]; do
    container="$(compose ps -q docs)"
    if [ -n "$container" ] && [ "$(docker inspect --format '{{.State.Health.Status}}' "$container")" = healthy ]; then
      return 0
    fi
    counter=$((counter + 1))
    sleep 5
  done
  return 1
}

if compose up -d docs && healthy; then
  printf 'DOCS_IMAGE=%s\n' "$image" > .deploy.lock/state
  mv .deploy.lock/state .deploy.env
  printf 'Deployed %s\n' "$image"
  exit 0
fi
echo 'New release failed health checks' >&2
if [ -n "$previous" ]; then
  export DOCS_IMAGE="$previous"
  if compose up -d docs && healthy; then
    echo 'Previous image restored. The pre-deploy database backup is available in backups.' >&2
  else
    echo 'Previous image failed health checks. Manual recovery is required.' >&2
  fi
else
  compose stop docs || true
fi
exit 1
