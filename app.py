import base64
import binascii
import hashlib
import hmac
import io
import json
import mimetypes
import os
import re
import secrets
import sqlite3
import time
import zipfile
from email import policy
from email.parser import BytesParser
from http import HTTPStatus
from http.cookies import SimpleCookie
from pathlib import Path, PurePosixPath
from urllib.parse import parse_qs, quote, urlsplit

import pages
from storage import LIMIT, database, digest, ensure_folder, normalize, password_hash, safe_name, text, upload, write_note

ROOT = Path(__file__).resolve().parent
APP_ORIGIN = os.getenv("DOCS_ORIGIN", "http://localhost:8080").rstrip("/")
VIEWER_ORIGIN = os.getenv("DOCS_VIEWER_ORIGIN", "http://localhost:8081").rstrip("/")
PUBLIC_HTTPS = os.getenv("DOCS_PUBLIC_HTTPS", "0") == "1"
SECRET = secrets.token_bytes(48)
COOKIE = "docs_session"
STATIC = {"app.css", "base.css", "tokens.css", "app.js"}
SESSION_TTL = 12 * 3600
NEXT_TRIES = {}
NOTES_SQL = "SELECT n.*,v.document_id FROM notes n LEFT JOIN versions v ON v.id=n.version_id"


class WebError(Exception):
    def __init__(self, status, message):
        self.status = status
        self.message = message


def response(body="", status=200, kind="text/html; charset=utf-8", headers=()):
    content = body.encode() if isinstance(body, str) else body
    return status, content, [("Content-Type", kind), *headers]


def go(path, headers=()):
    return response(status=303, headers=[("Location", path), *headers])


def as_json(value, status=200):
    return response(json.dumps(value, ensure_ascii=False), status, "application/json")


def number(value):
    try:
        return int(value)
    except (ValueError, TypeError):
        raise WebError(400, "번호를 확인하세요.") from None


def find(con, sql, params=()):
    row = con.execute(sql, params).fetchone()
    if not row:
        raise WebError(404, "자료를 찾을 수 없습니다.")
    return row


def query(env):
    return {key: values[-1] for key, values in parse_qs(env.get("QUERY_STRING", "")).items()}


def body(env):
    size = number(env.get("CONTENT_LENGTH") or 0)
    if size < 0 or size > LIMIT * 4 // 3 + 256 * 1024:
        raise WebError(413, "파일이 너무 큽니다.")
    return env["wsgi.input"].read(size)


def form(env):
    kind = env.get("CONTENT_TYPE", "")
    data = body(env)
    if not kind.startswith("multipart/form-data"):
        return {key: values[-1] for key, values in parse_qs(data.decode(), keep_blank_values=True).items()}, {}
    parts = BytesParser(policy=policy.default).parsebytes(
        b"Content-Type: " + kind.encode("ascii") + b"\r\n\r\n" + data)
    values, files = {}, {}
    for part in parts.iter_parts():
        name = part.get_param("name", header="content-disposition")
        filename = part.get_filename()
        content = part.get_payload(decode=True) or b""
        if filename:
            files.setdefault(name, []).append((filename, content))
        elif name:
            values[name] = text(content)
    return values, files


def session(env, con):
    cookie = SimpleCookie(env.get("HTTP_COOKIE", ""))
    raw = cookie[COOKIE].value if COOKIE in cookie else ""
    user = con.execute("""SELECT u.* FROM users u JOIN sessions s ON s.user_id=u.id
                          WHERE s.token=? AND s.expires>?""", (digest(raw), int(time.time()))).fetchone()
    return raw, user


def signed(value):
    return hmac.new(SECRET, value.encode(), hashlib.sha256).hexdigest()


def cookie(raw, age):
    secure = "; Secure" if APP_ORIGIN.startswith("https:") else ""
    return ("Set-Cookie", f"{COOKIE}={raw}; Path=/; HttpOnly; SameSite=Strict; Max-Age={age}{secure}")


def project_allowed(con, user, project_id):
    if not user["admin"] and not con.execute("SELECT 1 FROM grants WHERE user_id=? AND project_id=?",
                                             (user["id"], project_id)).fetchone():
        raise WebError(404, "자료를 찾을 수 없습니다.")


def document(con, doc_id):
    return find(con, """SELECT d.*,f.project_id,f.path,p.name project FROM documents d
                        JOIN folders f ON f.id=d.folder_id JOIN projects p ON p.id=f.project_id WHERE d.id=?""", (doc_id,))


def version(con, version_id):
    return find(con, "SELECT id,document_id,n,filename,entry,author,created FROM versions WHERE id=?", (version_id,))


def attachment(data, name):
    extension = PurePosixPath(name).suffix.lower()
    fallback = re.sub(r"[^a-zA-Z0-9._-]+", "_", name)
    kind = "application/zip" if extension == ".zip" else "application/octet-stream"
    return response(data, kind=kind, headers=[
        ("Content-Disposition", f'attachment; filename="{fallback}"; filename*=UTF-8\'\'{quote(name, safe="")}')
    ])


def bundle(con, project_id):
    latest = find(con, NOTES_SQL + " WHERE n.project_id=? ORDER BY n.id DESC LIMIT 1", (project_id,))
    linked = latest if latest["version_id"] else con.execute(
        NOTES_SQL + " WHERE n.project_id=? AND n.version_id IS NOT NULL ORDER BY n.id DESC LIMIT 1", (project_id,)).fetchone()
    if not linked:
        linked = con.execute("""SELECT v.id version_id FROM versions v JOIN documents d ON d.id=v.document_id
            JOIN folders f ON f.id=d.folder_id WHERE f.project_id=? ORDER BY v.id DESC LIMIT 1""", (project_id,)).fetchone()
    archive = io.BytesIO()
    esc = pages.h
    summary = f"<p>{esc(latest['created'])} UTC</p><dl>" + "".join(
        f"<dt>{label}</dt><dd><pre>{esc(latest[key])}</pre></dd>" for key, label in
        (("done", "변경 내용"), ("verification", "검증 결과"), ("next", "다음 할 일")) if latest[key]) + "</dl>"
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as output:
        if linked:
            v = version(con, linked["version_id"])
            summary += f'<p><a href="files/{quote(v["entry"])}">{esc(v["entry"])}</a> (버전 {v["n"]})</p><ul>'
            for row in con.execute("SELECT name,data FROM assets WHERE version_id=? ORDER BY name", (v["id"],)):
                output.writestr("files/" + row["name"], row["data"])
                if row["name"] != v["entry"]:
                    summary += f'<li><a href="files/{quote(row["name"])}">{esc(row["name"])}</a></li>'
            summary += "</ul>"
        output.writestr("이어하기.html", '<!doctype html><html lang="ko"><meta charset="utf-8"><title>작업 재개</title><h1>작업 재개</h1>' + summary)
    return attachment(archive.getvalue(), "작업-재개.zip")


def list_documents(con, projects, project, folder, keyword):
    ids = [p["id"] for p in projects]
    if not ids:
        return []
    criteria = [f'f.project_id IN ({",".join("?" for _ in ids)})']
    params = list(ids)
    if project:
        criteria.append("f.project_id=?")
        params.append(project["id"])
    if folder:
        criteria.append("f.id=?")
        params.append(folder["id"])
    select_body = "v.body" if keyword else "'' body"
    rows = con.execute(f"""SELECT d.id,d.title,p.name project,f.path,v.n,v.created,v.filename,{select_body} FROM documents d
        JOIN folders f ON f.id=d.folder_id JOIN projects p ON p.id=f.project_id
        JOIN versions v ON v.id=(SELECT id FROM versions WHERE document_id=d.id ORDER BY n DESC LIMIT 1)
        WHERE {' AND '.join(criteria)} ORDER BY v.id DESC""", params)
    needle = normalize(keyword)
    matches = []
    for row in rows:
        doc = dict(row)
        content = normalize(doc.pop("body"))
        index = content.find(needle) if needle else -1
        if needle and index < 0 and needle not in normalize(doc["title"]):
            continue
        if index >= 0:
            doc["excerpt"] = content[max(0, index - 40):index + len(needle) + 70].strip()
        matches.append(doc)
    return matches


def api(env, con, path, method):
    authorization = env.get("HTTP_AUTHORIZATION", "")
    raw = authorization.removeprefix("Bearer ")
    key = digest(raw)
    token = con.execute("SELECT * FROM tokens WHERE hash=?", (key,)).fetchone()
    if raw == authorization or not token:
        raise WebError(401, "에이전트 인증이 필요합니다.")
    if path == "/api/folders" and method == "GET":
        folders = con.execute("""SELECT f.id,f.path,p.name project FROM folders f JOIN projects p ON p.id=f.project_id
                                 WHERE p.id=? ORDER BY f.path""", (token["project_id"],))
        return as_json([dict(f) for f in folders])
    if path != "/api/upload" or method != "POST":
        raise WebError(404, "요청을 찾을 수 없습니다.")
    if not env.get("CONTENT_TYPE", "").startswith("application/json"):
        raise WebError(415, "JSON 요청이 필요합니다.")
    payload = body(env)
    data = json.loads(payload)
    if not isinstance(data, dict):
        raise ValueError("업로드 정보가 필요합니다.")
    receipt = data.get("request_id", "")
    if not isinstance(receipt, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{8,100}", receipt):
        raise ValueError("요청 ID가 필요합니다.")
    content_hash = hashlib.sha256(payload).hexdigest()
    con.execute("BEGIN IMMEDIATE")
    prior = con.execute("SELECT * FROM receipts WHERE token_hash=? AND request_id=?", (key, receipt)).fetchone()
    if prior and prior["digest"] != content_hash:
        raise WebError(409, "이 요청 ID로 다른 파일을 이미 올렸습니다.")
    if prior:
        doc_id, ver_id = prior["document_id"], prior["version_id"]
    else:
        folder = find(con, "SELECT * FROM folders WHERE id=? AND project_id=?", (number(data.get("folder")), token["project_id"]))
        raw_file = decode_file(data)
        extras = data.get("attachments", [])
        if not isinstance(extras, list):
            raise ValueError("첨부 목록을 확인하세요.")
        attachments = [decode_file(item) for item in extras]
        values = {k: v for k, v in data.items() if isinstance(v, str)}
        existing = number(data["document"]) if data.get("document") else None
        doc_id, ver_id = upload(con, folder, *raw_file, attachments, values, token["name"], existing)
        con.execute("INSERT INTO receipts VALUES(?,?,?,?,?)", (key, receipt, content_hash, doc_id, ver_id))
    return as_json({"document": doc_id, "version": version(con, ver_id)["n"],
                    "url": f"{APP_ORIGIN}/documents/{doc_id}?version={ver_id}"}, 200 if prior else 201)


def decode_file(item):
    if not isinstance(item, dict) or not isinstance(item.get("filename"), str) or not isinstance(item.get("base64"), str):
        raise ValueError("파일 데이터가 필요합니다.")
    return item["filename"], base64.b64decode(item["base64"], validate=True)


def app_route(env, con):
    path = env.get("PATH_INFO", "/")
    method = env["REQUEST_METHOD"]
    if path == "/health" and method == "GET":
        con.execute("SELECT 1 FROM users LIMIT 1")
        return as_json({"status": "ok"})
    if path.startswith("/api/"):
        return api(env, con, path, method)
    if path.startswith("/static/") and path[8:] in STATIC and method == "GET":
        file = ROOT / path[8:]
        kind = "text/css" if file.suffix == ".css" else "text/javascript"
        return response(file.read_bytes(), kind=kind)
    raw, user = session(env, con)
    csrf = signed(raw)
    if method == "POST" and env.get("HTTP_ORIGIN") not in (None, APP_ORIGIN):
        raise WebError(403, "요청 주소를 확인하세요.")
    if path == "/login":
        if method == "GET":
            return go("/") if user else response(pages.login())
        if method == "POST":
            now = int(time.time())
            addr = env.get("REMOTE_ADDR", "")
            if NEXT_TRIES.get(addr, 0) > now:
                return response(pages.login("잠시 후 다시 시도하세요."), 429)
            values, _ = form(env)
            account = con.execute("SELECT * FROM users WHERE name=?", (values.get("username", ""),)).fetchone()
            actual = account["password"] if account else "0" * 32 + ":" + "0" * 128
            attempt = password_hash(values.get("password", "")[:512], actual.split(":", 1)[0])
            if not account or not hmac.compare_digest(actual, attempt):
                NEXT_TRIES[addr] = now + 3
                return response(pages.login("계정 또는 비밀번호를 확인하세요."), 401)
            raw = secrets.token_urlsafe(36)
            con.execute("DELETE FROM sessions WHERE expires<=?", (now,))
            con.execute("INSERT INTO sessions VALUES(?,?,?)", (digest(raw), account["id"], now + SESSION_TTL))
            return go("/", [cookie(raw, SESSION_TTL)])
    if not user:
        return go("/login")
    params = query(env)
    projects = con.execute("""SELECT * FROM projects WHERE ? OR id IN
        (SELECT project_id FROM grants WHERE user_id=?) ORDER BY name""", (user["admin"], user["id"])).fetchall()
    folders = con.execute("""SELECT f.*,p.name project FROM folders f JOIN projects p ON p.id=f.project_id
        WHERE ? OR p.id IN (SELECT project_id FROM grants WHERE user_id=?) ORDER BY p.name,f.path""",
                          (user["admin"], user["id"])).fetchall()
    if method == "POST":
        values, files = form(env)
        if not hmac.compare_digest(values.get("csrf", "").encode(), csrf.encode()):
            raise WebError(403, "화면을 새로 열고 다시 시도하세요.")
        if path == "/logout":
            con.execute("DELETE FROM sessions WHERE token=?", (digest(raw),))
            return go("/login", [cookie("", 0)])
        if not user["admin"]:
            raise WebError(403, "읽기 전용 계정입니다.")
        if path in {"/project", "/folder"}:
            if path == "/project":
                name = values.get("name", "").strip()[:120]
                if not name:
                    raise ValueError("프로젝트 이름을 입력하세요.")
                pid = con.execute("INSERT INTO projects(name) VALUES(?)", (name,)).lastrowid
                con.execute("INSERT INTO folders(project_id,path) VALUES(?, '')", (pid,))
                return go(f"/?project={pid}")
            pid = number(values.get("project"))
            find(con, "SELECT id FROM projects WHERE id=?", (pid,))
            name = values.get("path", "").strip()
            if values.get("parent"):
                parent = find(con, "SELECT path FROM folders WHERE id=? AND project_id=?",
                              (number(values["parent"]), pid))
                if "/" in name or "\\" in name:
                    raise ValueError("하위 폴더 이름에는 경로 구분자를 넣을 수 없습니다.")
                name = safe_name(name)
                name = f'{parent["path"]}/{name}' if parent["path"] else name
            folder_path = safe_name(name)
            folder_id = ensure_folder(con, pid, folder_path)
            return go(f"/?project={pid}&folder={folder_id}")
        if path == "/settings/users":
            name = values.get("name", "").strip()
            password = values.get("password", "")
            if not name or len(name) > 120 or not 12 <= len(password) <= 512:
                raise ValueError("계정 이름과 12자 이상의 비밀번호를 입력하세요.")
            con.execute("INSERT INTO users(name,password,admin) VALUES(?,?,0)", (name, password_hash(password)))
            return go("/settings")
        if path == "/settings/access":
            uid = number(values.get("user"))
            pid = number(values.get("project"))
            find(con, "SELECT id FROM users WHERE id=? AND admin=0", (uid,))
            find(con, "SELECT id FROM projects WHERE id=?", (pid,))
            action = values.get("action")
            if action == "grant":
                con.execute("INSERT OR IGNORE INTO grants VALUES(?,?)", (uid, pid))
            elif action == "revoke":
                con.execute("DELETE FROM grants WHERE user_id=? AND project_id=?", (uid, pid))
            else:
                raise ValueError("권한 변경 요청을 확인하세요.")
            return go("/settings")
        if path == "/note":
            pid = number(values.get("project"))
            project_allowed(con, user, pid)
            find(con, "SELECT id FROM projects WHERE id=?", (pid,))
            if not any(values.get(k, "").strip() for k in ("done", "verification", "next")):
                raise ValueError("작업 기록을 입력하세요.")
            related = number(values["version"]) if values.get("version") else None
            if related:
                related_doc = document(con, version(con, related)["document_id"])
                if related_doc["project_id"] != pid:
                    raise WebError(404, "이 프로젝트에 속한 문서 버전을 선택하세요.")
            write_note(con, pid, values, user["name"], related)
            return go(f"/?project={pid}")
        if path == "/upload":
            folder = find(con, "SELECT * FROM folders WHERE id=?", (number(values.get("folder")),))
            project_allowed(con, user, folder["project_id"])
            if len(files.get("file", [])) != 1:
                raise ValueError("HTML 또는 ZIP 파일 하나를 선택하세요.")
            existing = number(values["document"]) if values.get("document") else None
            con.execute("BEGIN IMMEDIATE")
            doc_id, _ = upload(con, folder, *files["file"][0], files.get("attachments", []), values, user["name"], existing)
            return go(f"/documents/{doc_id}", [("Set-Cookie", f"last_folder={folder['id']}; Path=/; SameSite=Strict")])
        if matched := re.fullmatch(r"/documents/(\d+)/edit", path):
            doc = document(con, int(matched[1]))
            project_allowed(con, user, doc["project_id"])
            folder = find(con, "SELECT * FROM folders WHERE id=? AND project_id=?",
                          (number(values.get("folder")), doc["project_id"]))
            title = values.get("title", "").strip()[:160]
            if not title:
                raise ValueError("문서 제목을 입력하세요.")
            con.execute("UPDATE documents SET title=?,folder_id=? WHERE id=?", (title, folder["id"], doc["id"]))
            return go(f"/documents/{doc['id']}")
    if method != "GET":
        raise WebError(404, "화면을 찾을 수 없습니다.")
    if path == "/settings" and user["admin"]:
        readers = con.execute("SELECT id,name FROM users WHERE admin=0 ORDER BY name").fetchall()
        grants = con.execute("""SELECT g.user_id,g.project_id,u.name user,p.name project FROM grants g
                               JOIN users u ON u.id=g.user_id JOIN projects p ON p.id=g.project_id
                               ORDER BY u.name,p.name""").fetchall()
        return response(pages.settings(user, csrf, projects, readers, grants))
    if path == "/":
        project = find(con, "SELECT * FROM projects WHERE id=?", (number(params["project"]),)) if "project" in params else None
        folder = find(con, "SELECT * FROM folders WHERE id=?", (number(params["folder"]),)) if "folder" in params else None
        if folder and (not project or folder["project_id"] != project["id"]):
            raise WebError(404, "폴더를 찾을 수 없습니다.")
        if project:
            project_allowed(con, user, project["id"])
        keyword = params.get("q", "").strip()[:160]
        docs = list_documents(con, projects, project, folder, keyword)
        notes = con.execute(NOTES_SQL + " WHERE n.project_id=? ORDER BY n.id DESC LIMIT 100",
                            (project["id"],)).fetchall() if project else []
        last = SimpleCookie(env.get("HTTP_COOKIE", "")).get("last_folder")
        active = next((f["id"] for f in folders if last and str(f["id"]) == last.value), None)
        related_versions = []
        if user["admin"] and project and not keyword and (not folder or not folder["path"]):
            related_versions = con.execute("""SELECT v.id,v.n,d.title FROM versions v
                JOIN documents d ON d.id=v.document_id JOIN folders f ON f.id=d.folder_id
                WHERE f.project_id=? ORDER BY v.id DESC LIMIT 100""", (project["id"],)).fetchall()
        return response(pages.home(user, csrf, projects, folders, project, folder, notes, docs, keyword,
                                   last_folder=active, related_versions=related_versions))
    if matched := re.fullmatch(r"/documents/(\d+)", path):
        doc = document(con, int(matched[1]))
        project_allowed(con, user, doc["project_id"])
        versions = con.execute("SELECT id,document_id,n,filename,entry,author,created FROM versions WHERE document_id=? ORDER BY n DESC",
                               (doc["id"],)).fetchall()
        selected = number(params["version"]) if "version" in params else versions[0]["id"]
        ver = next((v for v in versions if v["id"] == selected), None)
        if not ver:
            raise WebError(404, "버전을 찾을 수 없습니다.")
        files = con.execute("SELECT name FROM assets WHERE version_id=? ORDER BY name", (selected,)).fetchall()
        expires = int(time.time()) + 30 * 60
        scope = f"{selected}.{expires}.{digest(raw)}"
        capability = f"{scope}.{signed(scope)}"
        preview = f"{VIEWER_ORIGIN}/view/{capability}/{quote(ver['entry'])}"
        notes = con.execute(NOTES_SQL + " WHERE n.version_id=? ORDER BY n.id DESC", (selected,)).fetchall()
        return response(pages.document(user, csrf, doc, ver, versions, files, preview, VIEWER_ORIGIN, folders, notes))
    if matched := re.fullmatch(r"/versions/(\d+)/(original|source|file)", path):
        ver = version(con, int(matched[1]))
        doc = document(con, ver["document_id"])
        project_allowed(con, user, doc["project_id"])
        if matched[2] == "original":
            data = find(con, "SELECT original FROM versions WHERE id=?", (ver["id"],))
            return attachment(data["original"], ver["filename"])
        name = params.get("name", "") if matched[2] == "file" else ver["entry"]
        data = find(con, "SELECT data FROM assets WHERE version_id=? AND name=?", (ver["id"], name))["data"]
        if matched[2] == "source":
            return response(text(data), kind="text/plain; charset=utf-8")
        return attachment(data, PurePosixPath(name).name)
    if matched := re.fullmatch(r"/projects/(\d+)/resume", path):
        pid = int(matched[1])
        project_allowed(con, user, pid)
        return bundle(con, pid)
    raise WebError(404, "화면을 찾을 수 없습니다.")


BRIDGE = """<script>
window.addEventListener("message", (event) => {
  if (event.source !== window.parent || event.origin !== APP_ORIGIN || event.data?.command !== "find") return;
  const value = event.data.value;
  if (typeof value !== "string" || !value || value.length > 120) return;
  const found = window.find(value, false, false, true, false, false, false);
  window.parent.postMessage({command: "find-result", found}, APP_ORIGIN);
});
</script>"""


def viewer_route(env, con):
    if env["REQUEST_METHOD"] != "GET":
        raise WebError(404, "자료를 찾을 수 없습니다.")
    if env["PATH_INFO"] == "/health":
        return as_json({"status": "ok"})
    path = env["PATH_INFO"].encode("latin-1").decode("utf-8")
    match = re.fullmatch(r"/view/(\d+)\.(\d+)\.([0-9a-f]{64})\.([0-9a-f]{64})/(.+)", path)
    if not match:
        raise WebError(404, "자료를 찾을 수 없습니다.")
    version_id, expires, session_hash, signature, name = match.groups()
    scope = f"{version_id}.{expires}.{session_hash}"
    if int(expires) < time.time() or not hmac.compare_digest(signed(scope), signature):
        raise WebError(403, "열람 시간이 끝났습니다. 문서 화면을 다시 열어주세요.")
    user = con.execute("SELECT u.* FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token=? AND s.expires>?",
                       (session_hash, int(time.time()))).fetchone()
    if not user:
        raise WebError(403, "문서함에 다시 로그인하세요.")
    doc = document(con, version(con, version_id)["document_id"])
    project_allowed(con, user, doc["project_id"])
    suffix = PurePosixPath(name).suffix.lower()
    kind = {".js": "text/javascript", ".mjs": "text/javascript", ".css": "text/css",
            ".html": "text/html", ".htm": "text/html"}.get(suffix) or mimetypes.guess_type(name)[0] or "application/octet-stream"
    if PUBLIC_HTTPS:
        if name.startswith("attachments/"):
            raise WebError(404, "첨부 파일은 문서함에서 열어주세요.")
        if kind == "text/html" or env.get("HTTP_SEC_FETCH_MODE") == "navigate":
            raw, _ = session(env, con)
            if not hmac.compare_digest(session_hash, digest(raw)):
                raise WebError(403, "로그인한 브라우저에서 문서를 다시 열어주세요.")
    asset = find(con, "SELECT data FROM assets WHERE version_id=? AND name=?", (version_id, name))
    data = asset["data"]
    origin_path = f"{VIEWER_ORIGIN}/view/{scope}.{signature}/"
    csp = ("sandbox allow-scripts; default-src 'none'; "
           f"script-src 'unsafe-inline' {origin_path}; style-src 'unsafe-inline' {origin_path}; "
           f"img-src {origin_path} data:; font-src {origin_path} data:; media-src {origin_path} blob:; "
           f"connect-src {origin_path}; base-uri 'none'; form-action 'none'; frame-ancestors {APP_ORIGIN}")
    headers = [("Content-Security-Policy", csp), ("Access-Control-Allow-Origin", "*")]
    if kind == "text/html":
        page = text(data)
        bridge = BRIDGE.replace("APP_ORIGIN", json.dumps(APP_ORIGIN))
        if re.search(r"</body\s*>", page, re.IGNORECASE):
            page = re.sub(r"</body\s*>", lambda match: bridge + match[0], page, count=1, flags=re.IGNORECASE)
        else:
            page += bridge
        data, kind = page, "text/html; charset=utf-8"
    return response(data, kind=kind, headers=headers)


def wsgi(env, start_response, viewer=False):
    try:
        with database() as con:
            status, data, headers = (viewer_route if viewer else app_route)(env, con)
    except (WebError, ValueError, binascii.Error) as error:
        status = error.status if isinstance(error, WebError) else 400
        message = error.message if isinstance(error, WebError) else str(error)
        if env["PATH_INFO"].startswith("/api/"):
            status, data, headers = as_json({"error": message}, status)
        else:
            status, data, headers = response(pages.layout("요청 확인",
                f'<section class="login"><h1>요청 확인</h1><p>{pages.h(message)}</p><a href="/">문서함으로</a></section>'), status)
    except sqlite3.IntegrityError:
        status, data, headers = response(pages.layout("이름 확인",
            '<section class="login"><h1>이미 사용 중인 이름입니다</h1><a href="/">문서함으로</a></section>'), 409)
    if not viewer:
        headers.append(("Content-Security-Policy",
            f"default-src 'self'; frame-src {VIEWER_ORIGIN}; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"))
    elif not any(name == "Content-Security-Policy" for name, _ in headers):
        headers.append(("Content-Security-Policy", "sandbox; default-src 'none'"))
    headers.extend([("X-Content-Type-Options", "nosniff"),
                    ("Referrer-Policy", "no-referrer" if viewer else "same-origin"),
                    ("Cache-Control", "no-store"), ("Content-Length", str(len(data)))])
    start_response(f"{status} {HTTPStatus(status).phrase}", headers)
    return [data]
