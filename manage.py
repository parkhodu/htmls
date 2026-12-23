import argparse
import contextlib
import getpass
import os
import secrets
import sqlite3
import threading
from pathlib import Path
from socketserver import ThreadingMixIn
from urllib.parse import urlsplit
from wsgiref.simple_server import WSGIRequestHandler, WSGIServer, make_server

from app import APP_ORIGIN, PUBLIC_HTTPS, VIEWER_ORIGIN, wsgi
from storage import database, digest, initialize, password_hash


class Server(ThreadingMixIn, WSGIServer):
    daemon_threads = True


class PrivateLogs(WSGIRequestHandler):
    def log_request(self, code="-", size="-"):
        return


def serve():
    if APP_ORIGIN == VIEWER_ORIGIN:
        raise SystemExit("문서함과 뷰어는 서로 다른 웹 출처가 필요합니다.")
    if PUBLIC_HTTPS:
        app, viewer = map(urlsplit, (APP_ORIGIN, VIEWER_ORIGIN))
        if (app.scheme != "https" or viewer.scheme != "https" or not app.hostname
                or app.hostname != viewer.hostname or (app.port or 443) == (viewer.port or 443)
                or any(a.path or a.query or a.fragment or a.username for a in (app, viewer))):
            raise SystemExit("외부 HTTPS 모드에서는 같은 호스트 이름에 서로 다른 HTTPS 포트를 지정하세요.")
    host = os.getenv("DOCS_BIND", "127.0.0.1")
    app_port = int(os.getenv("DOCS_PORT", "8080"))
    viewer_port = int(os.getenv("DOCS_VIEWER_PORT", "8081"))
    with make_server(host, app_port, wsgi, Server, PrivateLogs) as main, make_server(
        host, viewer_port, lambda env, start: wsgi(env, start, viewer=True), Server, PrivateLogs
    ) as viewer:
        print(f"문서함 {APP_ORIGIN} / 뷰어 {VIEWER_ORIGIN}", flush=True)
        thread = threading.Thread(target=viewer.serve_forever, daemon=True)
        thread.start()
        import trending
        from storage import index_documents
        threading.Thread(target=index_documents, daemon=True).start()
        threading.Thread(target=trending.scheduler, daemon=True).start()
        try:
            main.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            viewer.shutdown()


def backup(target):
    path = Path(target).resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        raise SystemExit("이미 존재하는 백업 파일입니다.")
    temporary = path.with_suffix(path.suffix + ".partial")
    try:
        with database() as source, contextlib.closing(sqlite3.connect(temporary)) as destination:
            source.backup(destination)
            if destination.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise SystemExit("백업 무결성 검사에 실패했습니다.")
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description="작업 문서함 관리")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("serve")
    user = commands.add_parser("user")
    user.add_argument("name")
    user.add_argument("--admin", action="store_true")
    grant = commands.add_parser("grant")
    grant.add_argument("user")
    grant.add_argument("project")
    grant.add_argument("--revoke", action="store_true")
    token = commands.add_parser("token")
    token.add_argument("name")
    token.add_argument("project", nargs="?")
    token.add_argument("--revoke", action="store_true")
    copy = commands.add_parser("backup")
    copy.add_argument("path")
    args = parser.parse_args()
    initialize()
    if args.command == "serve":
        return serve()
    if args.command == "backup":
        return backup(args.path)
    with database() as con:
        if args.command == "user":
            password = getpass.getpass("비밀번호: ")
            confirmation = getpass.getpass("비밀번호 확인: ")
            if password != confirmation or not 12 <= len(password) <= 512:
                raise SystemExit("같은 비밀번호를 입력하세요. 길이는 12~512자입니다.")
            con.execute("INSERT INTO users(name,password,admin) VALUES(?,?,?)",
                        (args.name, password_hash(password), int(args.admin)))
        elif args.command == "token" and args.revoke:
            con.execute("DELETE FROM tokens WHERE name=?", (args.name,))
        else:
            project = con.execute("SELECT id FROM library_projects WHERE name=?", (args.project,)).fetchone()
            if not project:
                raise SystemExit("프로젝트를 찾을 수 없습니다.")
            if args.command == "token":
                raw = secrets.token_urlsafe(36)
                con.execute("INSERT INTO tokens VALUES(?,?,?)", (digest(raw), args.name, project["id"]))
                print(raw)
            else:
                user = con.execute("SELECT id FROM users WHERE name=?", (args.user,)).fetchone()
                if not user:
                    raise SystemExit("계정을 찾을 수 없습니다.")
                if args.revoke:
                    con.execute("DELETE FROM grants WHERE user_id=? AND project_id=?", (user["id"], project["id"]))
                else:
                    con.execute("INSERT OR IGNORE INTO grants VALUES(?,?)", (user["id"], project["id"]))


if __name__ == "__main__":
    main()
