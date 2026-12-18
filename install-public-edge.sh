#!/bin/sh
set -eu
umask 077
export PATH="/usr/local/bin:/var/packages/ContainerManager/target/usr/bin:$PATH"
host=${1:?provide the DSM certificate hostname}
echo "$host" | grep -Eq '^[a-zA-Z0-9.-]+$'
test "$(id -u)" = 0
test -f .deploy.env && test -f .env && test -f compose.yaml || exit 1
test ! -e docs-edge || { echo "Edge already installed"; exit 1; }
cert=""
for f in /usr/syno/etc/certificate/_archive/*/cert.pem; do
  if openssl x509 -in "$f" -noout -checkhost "$host" 2>/dev/null | grep -q 'does match' && openssl x509 -in "$f" -noout -checkend 86400 >/dev/null; then
    cert=$(dirname "$f")
    break
  fi
done
test -n "$cert" || { echo "No matching DSM certificate"; exit 1; }
compose() { docker compose --project-name htmls-docs --env-file .env --env-file .deploy.env "$@"; }
app=$(sed -n 's/^DOCS_LOCAL_PORT=//p' .env)
viewer=$(sed -n 's/^DOCS_VIEWER_LOCAL_PORT=//p' .env)
echo "$app:$viewer" | grep -Eq '^[0-9]+:[0-9]+$'
test -n "$(compose ps -q docs)"
mkdir .deploy.lock
stamp=$(date -u +%Y%m%dT%H%M%SZ)
backup="backups/pre-edge-$stamp"
switched=0
edge=0
finish() {
  rc=$?
  trap - EXIT
  if [ "$rc" -ne 0 ]; then
    if [ "$edge" = 1 ]; then docker rm -f htmls-docs-edge || true; fi
    if [ "$switched" = 1 ]; then
      cp -p "$backup.env" .env
      compose up -d --wait docs
    fi
    if [ -d docs-edge ]; then mv docs-edge "docs-edge-failed-$stamp"; fi
  fi
  rm -f .deploy.lock/new.env
  rmdir .deploy.lock
  exit "$rc"
}
trap finish EXIT
mkdir docs-edge
cat > docs-edge/Caddyfile <<EOF
{
  admin unix//tmp/admin.sock
  auto_https off
  servers {
    protocols h1 h2
  }
}
https://$host:18443 {
  tls /cert/fullchain.pem /cert/privkey.pem
  reverse_proxy 127.0.0.1:$app
}
https://$host:18444 {
  tls /cert/fullchain.pem /cert/privkey.pem
  reverse_proxy 127.0.0.1:$viewer
}
EOF
cat > docs-edge/start.sh <<'EOF'
#!/bin/sh
set -eu
config=/edge/Caddyfile
fingerprint() { sha256sum /cert/fullchain.pem | cut -d' ' -f1; }
old=$(fingerprint)
(
  while sleep 3600; do
    new=$(fingerprint)
    if [ -n "$new" ] && [ "$new" != "$old" ]; then
      if caddy reload --force --config "$config" --address unix//tmp/admin.sock; then old=$new; fi
    fi
  done
) &
exec caddy run --config "$config"
EOF
cat > docs-edge/compose.yaml <<EOF
services:
  edge:
    container_name: htmls-docs-edge
    image: caddy:2-alpine
    restart: unless-stopped
    network_mode: host
    read_only: true
    cap_drop: [ALL]
    cap_add: [NET_BIND_SERVICE]
    security_opt: [no-new-privileges:true]
    environment:
      XDG_CONFIG_HOME: /tmp/config
      XDG_DATA_HOME: /tmp/data
    tmpfs:
      - /tmp
    volumes:
      - ./:/edge:ro
      - $cert:/cert:ro
    command: ["sh", "/edge/start.sh"]
EOF
proxy() { docker compose -p htmls-docs-edge -f docs-edge/compose.yaml "$@"; }
proxy run --rm --no-deps edge caddy validate --config /edge/Caddyfile
compose exec -T docs python manage.py backup "/$backup.sqlite3"
cp -p .env "$backup.env"
sed '/^DOCS_ORIGIN=/d; /^DOCS_VIEWER_ORIGIN=/d; /^DOCS_PUBLIC_HTTPS=/d' .env > .deploy.lock/new.env
printf '\nDOCS_ORIGIN=https://%s:18443\nDOCS_VIEWER_ORIGIN=https://%s:18444\nDOCS_PUBLIC_HTTPS=1\n' "$host" "$host" >> .deploy.lock/new.env
switched=1
mv .deploy.lock/new.env .env
compose up -d --wait --wait-timeout 90 docs
proxy up -d
edge=1
sleep 2
get() { curl --noproxy '*' -fsS --max-time 6 --resolve "$host:$1:127.0.0.1" "https://$host:$1$2"; }
get 18443 /login | grep -q 'name="username"'
get 18444 /health | grep -q '"status".*"ok"'
docker exec htmls-docs-edge caddy reload --force --config /edge/Caddyfile --address unix//tmp/admin.sock
echo "HTTPS ready, backup $backup"
