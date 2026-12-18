"""Deploy a source ZIP to the existing Synology document workspace."""

import argparse
import hashlib
from pathlib import Path, PurePosixPath
import re
import shlex
import stat
import subprocess
import tempfile
import time
from urllib.parse import urlsplit
from zipfile import ZipFile


DEPLOY = r"""
set -eu
export PATH="/usr/local/bin:/var/packages/ContainerManager/target/usr/bin:/var/packages/Docker/target/usr/bin:$PATH"
umask 077
trap 'rm -f -- "$bundle"; rmdir -- "$(dirname "$bundle")"' EXIT
printf '%s  %s\n' "$digest" "$bundle" | sha256sum -c
cd "$deploy"
mkdir .deploy.lock || { echo 'Another deployment owns .deploy.lock' >&2; exit 1; }
lock="$(pwd -P)/.deploy.lock"
source="$lock/source"
cutover=0

compose() {
    docker compose --project-name htmls-docs --env-file .env --env-file .deploy.env "$@"
}

finish() {
    status=$?
    trap - EXIT
    if [ "$status" -ne 0 ] && [ "$cutover" -eq 1 ]; then
        echo 'Upgrade failed. Restoring the previous image and Compose configuration.' >&2
        mv -f -- "$lock/previous-compose" compose.yaml
        mv -f -- "$lock/previous-image" .deploy.env
        compose up -d --wait --wait-timeout 90 docs || echo 'Previous container could not be restarted.' >&2
    fi
    rm -rf -- "$lock"
    rm -f -- "$bundle"
    rmdir -- "$(dirname "$bundle")"
    exit "$status"
}
trap finish EXIT

current="$(compose ps -q docs)"
test -n "$current"
docker inspect --format '{{.State.Health.Status}}' "$current" | grep -qx healthy
previous="$(docker inspect --format '{{.Config.Image}}' "$current")"
image="htmls-docs:zip-$(printf '%s' "$digest" | cut -c1-16)"
cp -p -- compose.yaml "$lock/previous-compose"
cp -p -- .deploy.env "$lock/previous-image"
mkdir -m 755 "$source"
docker run --rm --network none --user 0:0 \
    -v "$bundle:/tmp/package.zip:ro" -v "$source:/out" \
    "$previous" python -m zipfile -e /tmp/package.zip /out
docker build --tag "$image" "$source"
docker run --rm --network none \
    -v "$source/tests:/app/tests:ro" -v "$source/mcp_upload.py:/app/mcp_upload.py:ro" \
    "$image" python -m unittest discover -s tests -v
DOCS_IMAGE="$image" docker compose --project-name htmls-docs --project-directory "$deploy" \
    --env-file .env -f "$source/compose.yaml" config -q

stamp="$(date -u +%Y%m%dT%H%M%SZ)"
backup="pre-zip-$stamp-$(printf '%s' "$digest" | cut -c1-8).sqlite3"
compose exec -T docs python manage.py backup "/backups/$backup"
echo "Saved database backup: $deploy/backups/$backup"
mkdir -m 700 "$lock/check"
cp -- "backups/$backup" "$lock/check/documents.sqlite3"
chown 10001:10001 "$lock/check" "$lock/check/documents.sqlite3"
docker run --rm --network none -v "$lock/check:/data" "$image" python -c \
    'from storage import database, initialize; initialize(); ctx = database(); con = ctx.__enter__(); assert con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"; ctx.__exit__(None, None, None)'
echo 'The new image opened a copy of the current database.'

cp -- "$source/compose.yaml" "$lock/next-compose"
printf 'DOCS_IMAGE=%s\n' "$image" > "$lock/next-image"
cutover=1
mv -f -- "$lock/next-compose" compose.yaml
mv -f -- "$lock/next-image" .deploy.env
compose up -d --wait --wait-timeout 90 docs
compose ps docs
active="$(compose ps -q docs)"
origin() {
    docker exec "$active" python -c 'import os,sys; print(os.environ[sys.argv[1]])' "$1"
}
if [ "$(origin DOCS_PUBLIC_HTTPS)" = 1 ]; then
    probe_ip=127.0.0.1
else
    ts="$(command -v tailscale || true)"
    [ -n "$ts" ] || ts=/var/packages/Tailscale/target/bin/tailscale
    probe_ip="$("$ts" ip -4 | head -1)"
fi
app="$(origin DOCS_ORIGIN)"
viewer="$(origin DOCS_VIEWER_ORIGIN)"
serve_get() {
    base="$1"
    path="$2"
    authority="${base#https://}"
    host="${authority%%:*}"
    port="${authority#*:}"
    [ "$port" != "$authority" ] || port=443
    curl -fsS --noproxy '*' --max-time 15 --retry 2 \
        --resolve "$host:$port:$probe_ip" "$base$path"
}
serve_get "$app" /login > "$lock/login"
grep -q 'name="username"' "$lock/login"
serve_get "$app" /static/editor.js > "$lock/editor"
test -s "$lock/editor"
serve_get "$viewer" /health | grep -q '"status".*"ok"'
echo "App: $app/login"
echo "Viewer: $viewer/health"
echo "Deployed image: $image"
"""


def read_settings(path):
    settings = {}
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        match = re.fullmatch(r"\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*", line)
        if match:
            name, value = match.groups()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
                value = value[1:-1]
            settings[name] = value
    required = ("NAS_URL", "SSH_PORT", "SSH_ID", "SSH_PASSWD", "HOME_DIR")
    if any(not settings.get(name) for name in required):
        raise SystemExit("Missing NAS SSH settings in .env.")
    return settings


def package_digest(path):
    with ZipFile(path) as archive:
        for entry in archive.infolist():
            name = PurePosixPath(entry.filename)
            if (name.is_absolute() or ".." in name.parts or "\\" in entry.filename
                    or ":" in entry.filename or stat.S_ISLNK(entry.external_attr >> 16)
                    or any(part.startswith(".env") and part != ".env.example" for part in name.parts)):
                raise SystemExit("The ZIP contains an unsafe path or an environment file.")
        required = {"Dockerfile", "compose.yaml", ".dockerignore", "tests/test_workspace.py", "mcp_upload.py"}
        if not required.issubset(archive.namelist()) or archive.testzip() is not None:
            raise SystemExit("The ZIP is incomplete or corrupt.")
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def deploy(path):
    digest = package_digest(path)
    settings = read_settings(Path(__file__).with_name(".env"))
    address = settings["NAS_URL"]
    host = urlsplit(address if "://" in address else "//" + address).hostname
    home = settings["HOME_DIR"].rstrip("/")
    password = settings["SSH_PASSWD"]
    port = int(settings["SSH_PORT"])
    if not host or not re.fullmatch(r"/volume\d+/.+", home) or "\n" in password or "\r" in password:
        raise SystemExit("Invalid NAS SSH settings.")

    with tempfile.TemporaryDirectory(prefix="docs-deploy-") as temporary:
        secret = Path(temporary) / "password"
        secret.write_bytes((password + "\n").encode())
        ssh = ["plink", "-ssh", "-batch", "-noagent", "-T", "-P", str(port),
               "-l", settings["SSH_ID"], "-pwfile", str(secret), host]
        upload = ('set -eu; umask 077; dir="$(mktemp -d /tmp/htmls-release.XXXXXXXX)"; '
                  'cat > "$dir/package.zip"; printf "%s\\n" "$dir/package.zip"')
        for attempt in range(3):
            with path.open("rb") as archive:
                result = subprocess.run(ssh + [upload], stdin=archive, capture_output=True)
            if b"Connection reset by peer" not in result.stderr or attempt == 2:
                break
            time.sleep(3)
        if result.returncode:
            raise SystemExit(result.stderr.decode(errors="replace").replace(password, "[redacted]"))
        remote_zip = result.stdout.decode().strip()
        if not re.fullmatch(r"/tmp/htmls-release\.[A-Za-z0-9]+/package\.zip", remote_zip):
            raise SystemExit("Unexpected NAS upload path.")

        values = {"bundle": remote_zip, "digest": digest, "deploy": f"{home}/htmls-docs"}
        script = "\n".join(f"{key}={shlex.quote(value)}" for key, value in values.items()) + "\n" + DEPLOY
        command = "sudo -k -S -p '' sh -c " + shlex.quote(script)
        print(f"Uploaded {path.name} ({digest[:16]}).", flush=True)
        with subprocess.Popen(ssh + [command], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT) as remote:
            remote.stdin.write((password + "\n").encode())
            remote.stdin.close()
            for line in remote.stdout:
                print(line.decode(errors="replace").rstrip().replace(password, "[redacted]"), flush=True)
            return remote.wait()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path)
    raise SystemExit(deploy(parser.parse_args().package))
