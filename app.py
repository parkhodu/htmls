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
import archive
import mcp_upload
from storage import LIMIT, database, digest, ensure_folder, normalize, password_hash, safe_name, text, upload, write_note

ROOT = Path(__file__).resolve().parent
APP_ORIGIN = os.getenv("DOCS_ORIGIN", "http://localhost:8080").rstrip("/")
VIEWER_ORIGIN = os.getenv("DOCS_VIEWER_ORIGIN", "http://localhost:8081").rstrip("/")
PUBLIC_HTTPS = os.getenv("DOCS_PUBLIC_HTTPS", "0") == "1"
SECRET = secrets.token_bytes(48)
COOKIE = "docs_session"
STATIC = {"app.css", "base.css", "tokens.css", "app.js", "editor.js", "archive.css"}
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


def visible_folders(con, user):
    return con.execute("""SELECT f.*,p.name project FROM folders f JOIN projects p ON p.id=f.project_id
        WHERE f.id NOT IN (SELECT item FROM trash WHERE kind='folder') AND (? OR
        EXISTS(SELECT 1 FROM grants WHERE user_id=? AND project_id=p.id) OR
        EXISTS(SELECT 1 FROM folder_grants g JOIN folders root ON root.id=g.folder_id
            WHERE g.user_id=? AND root.project_id=p.id AND (root.id=f.id OR
            substr(f.path,1,length(root.path)+1)=root.path||'/')))
        ORDER BY p.name,f.path""", (user["admin"],user["id"],user["id"])).fetchall()


def document_allowed(con, user, doc):
    if not user["admin"] and not any(f["id"] == doc["folder_id"] for f in visible_folders(con,user)):
        raise WebError(404, "자료를 찾을 수 없습니다.")


def document(con, doc_id):
    return find(con, """SELECT d.*,f.project_id,f.path,p.name project FROM documents d
                        JOIN folders f ON f.id=d.folder_id JOIN projects p ON p.id=f.project_id WHERE d.id=? AND d.id NOT IN (SELECT item FROM trash WHERE kind='doc')""", (doc_id,))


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
            document(con, v["document_id"])
            summary += f'<p><a href="files/{quote(v["entry"])}">{esc(v["entry"])}</a> (버전 {v["n"]})</p><ul>'
            for row in con.execute("SELECT name,data FROM assets WHERE version_id=? ORDER BY name", (v["id"],)):
                output.writestr("files/" + row["name"], row["data"])
                if row["name"] != v["entry"]:
                    summary += f'<li><a href="files/{quote(row["name"])}">{esc(row["name"])}</a></li>'
            summary += "</ul>"
        output.writestr("이어하기.html", pages.offline_page("작업 재개", summary))
    return attachment(archive.getvalue(), "작업-재개.zip")


def list_documents(con, projects, project, folder, keyword, folders):
    ids = [p["id"] for p in projects]
    if not ids:
        return []
    criteria = ["d.id NOT IN (SELECT item FROM trash WHERE kind='doc')", f'f.project_id IN ({",".join("?" for _ in ids)})']
    params = list(ids)
    if project:
        criteria.append("f.project_id=?")
        params.append(project["id"])
    if folder:
        criteria.append("f.id=?")
        params.append(folder["id"])
    allowed = {f["id"] for f in folders}
    select_body = "v.body || ' ' || coalesce((SELECT content FROM screen_text WHERE version_id=v.id),'') AS body" if keyword else "'' body"
    rows = con.execute(f"""SELECT d.folder_id,d.id,d.title,p.name project,f.path,v.id version_id,v.n,v.created,v.filename,v.entry,sv.n AS indexed_n,st.updated AS indexed_at,coalesce((SELECT tags FROM labels WHERE doc=d.id),'') tags,{select_body} FROM documents d
        JOIN folders f ON f.id=d.folder_id JOIN projects p ON p.id=f.project_id
        JOIN versions v ON v.id=(SELECT id FROM versions WHERE document_id=d.id ORDER BY n DESC LIMIT 1)
        LEFT JOIN versions sv ON sv.id=(SELECT x.id FROM versions x JOIN screen_text t ON t.version_id=x.id
            WHERE x.document_id=d.id ORDER BY x.n DESC LIMIT 1)
        LEFT JOIN screen_times st ON st.version_id=sv.id
        WHERE {' AND '.join(criteria)} ORDER BY v.id DESC""", params)
    needle = normalize(keyword)
    matches = []
    for row in rows:
        if row["folder_id"] not in allowed:
            continue
        doc = dict(row)
        content = normalize(doc.pop("body"))
        index = content.find(needle) if needle else -1
        if needle and index < 0 and needle not in normalize(doc["title"] + " " + doc["tags"] + " " + doc["filename"] + " " + doc["project"] + " " + doc["path"]):
            continue
        if index >= 0:
            doc["excerpt"] = content[max(0, index - 40):index + len(needle) + 70].strip()
        matches.append(doc)
    return matches


def api(env, con, path, method):
    if path == "/mcp" and env.get("HTTP_ORIGIN") not in (None, APP_ORIGIN):
        raise WebError(403, "MCP 요청 출처를 확인하세요.")
    authorization = env.get("HTTP_AUTHORIZATION", "")
    raw = authorization.removeprefix("Bearer ")
    key = digest(raw)
    token = con.execute("SELECT * FROM tokens WHERE hash=?", (key,)).fetchone()
    if raw == authorization or not token:
        raise WebError(401, "에이전트 인증이 필요합니다.")
    if path == "/mcp":
        return mcp_route(env, con, token, method)
    if path == "/api/folders" and method == "GET":
        return as_json(agent_folders(con, token))
    if path not in {"/api/upload", "/api/import", "/api/projects", "/api/folders"} or method != "POST":
        raise WebError(404, "요청을 찾을 수 없습니다.")
    if not env.get("CONTENT_TYPE", "").startswith("application/json"):
        raise WebError(415, "JSON 요청이 필요합니다.")
    payload = body(env)
    data = json.loads(payload)
    if not isinstance(data, dict):
        raise ValueError("업로드 정보가 필요합니다.")
    return as_json(*agent_write(con, token, path, data, payload))


def agent_folders(con, token):
    folders = con.execute("""SELECT f.id,f.path,p.name project,p.id project_id
        FROM folders f JOIN projects p ON p.id=f.project_id
        WHERE (p.id=? OR p.id IN (SELECT project_id FROM token_projects WHERE token_hash=?))
        AND f.id NOT IN (SELECT item FROM trash WHERE kind='folder') ORDER BY p.name,f.path""",
        (token["project_id"], token["hash"]))
    return [dict(f) for f in folders]


def mcp_route(env, con, token, method):
    if method != "POST":
        return response(status=405, headers=[("Allow", "POST")])
    if env.get("CONTENT_TYPE", "").split(";")[0].strip().lower() != "application/json":
        raise WebError(415, "JSON 요청이 필요합니다.")
    protocol = env.get("HTTP_MCP_PROTOCOL_VERSION")
    if protocol and protocol not in mcp_upload.PROTOCOL_VERSIONS:
        raise WebError(400, "지원하지 않는 MCP 버전입니다.")
    reply = {"jsonrpc": "2.0", "id": None}
    try:
        message = json.loads(body(env))
    except (ValueError, RecursionError):
        return as_json({**reply, "error": {"code": -32700, "message": "Parse error"}}, 400)
    if (not isinstance(message, dict) or message.get("jsonrpc") != "2.0"
            or not isinstance(message.get("method"), str) or not isinstance(message.get("params", {}), dict)
            or ("id" in message and type(message["id"]) not in (str, int))):
        return as_json({**reply, "error": {"code": -32600, "message": "Invalid Request"}}, 400)
    if "id" not in message:
        return response(status=202)
    reply["id"] = message["id"]

    def invoke(name, args):
        data = mcp_upload.http_arguments(name, args)
        if name == "get_authoring_guide":
            return {"guide": mcp_upload.AUTHORING_GUIDE + "\n원격 MCP에는 경로 대신 원문 또는 Base64 파일 내용을 전송하세요."}
        if name == "list_folders":
            return agent_folders(con, token)
        path = {"create_project": "/api/projects", "create_folder": "/api/folders",
                "upload_source_folder": "/api/import"}.get(name, "/api/upload")
        payload = json.dumps(data, sort_keys=True, ensure_ascii=False).encode()
        if len(payload) > LIMIT * 4 // 3 + 256 * 1024:
            raise ValueError("파일 합계는 24MB까지 지원합니다.")
        try:
            with con:
                result, _ = agent_write(con, token, path, data, payload)
                return result
        except WebError as error:
            raise ValueError(error.message) from error
        except sqlite3.IntegrityError as error:
            raise ValueError("이미 사용 중인 이름입니다.") from error

    try:
        reply["result"] = mcp_upload.dispatch(message, tools=mcp_upload.HTTP_TOOLS, invoke=invoke)
    except LookupError:
        reply["error"] = {"code": -32601, "message": "Method not found"}
    return as_json(reply)


def agent_write(con, token, path, data, payload):
    key = token["hash"]
    receipt = data.get("request_id", "")
    if not isinstance(receipt, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{8,100}", receipt):
        raise ValueError("요청 ID가 필요합니다.")
    content_hash = hashlib.sha256(payload).hexdigest()
    con.execute("BEGIN IMMEDIATE")
    allowed_projects = """(project_id=? OR project_id IN
        (SELECT project_id FROM token_projects WHERE token_hash=?))"""
    if path in {"/api/projects", "/api/folders"}:
        prior = con.execute("SELECT * FROM creation_receipts WHERE token_hash=? AND request_id=?",
                            (key, receipt)).fetchone()
        creation_digest = path + ":" + content_hash
        if prior:
            if prior["digest"] != creation_digest:
                raise WebError(409, "이미 다른 요청에 사용한 ID입니다.")
            return json.loads(prior["result"]), 200
        if path == "/api/projects":
            if token["project_id"] is not None:
                raise WebError(403, "프로젝트 생성용 토큰이 필요합니다.")
            name = data.get("name")
            if not isinstance(name, str) or not 0 < len(name.strip()) <= 120:
                raise ValueError("프로젝트 이름을 1~120자로 입력하세요.")
            pid, fid = create_project(con, name.strip())
            con.execute("INSERT INTO token_projects VALUES(?,?)", (key, pid))
        else:
            pid = number(data.get("project"))
            find(con, f"SELECT project_id FROM (SELECT id AS project_id FROM projects) WHERE project_id=? AND {allowed_projects}",
                 (pid, token["project_id"], key))
            name = data.get("path")
            if not isinstance(name, str) or not name.strip():
                raise ValueError("폴더 경로를 입력하세요.")
            fid = create_folder(con, pid, safe_name(name.strip()))
        result = {"project": pid, "folder": fid, "url": f"{APP_ORIGIN}/?project={pid}&folder={fid}"}
        con.execute("INSERT INTO creation_receipts VALUES(?,?,?,?)",
                    (key, receipt, creation_digest, json.dumps(result)))
        return result, 201
    if path == "/api/import":
        prior = con.execute("SELECT * FROM imports WHERE token_hash=? AND request_id=?", (key, receipt)).fetchone()
        if prior:
            if prior["digest"] != content_hash:
                raise WebError(409, "이미 다른 요청에서 사용한 ID입니다.")
            tid = prior["task_id"]
        else:
            folder = find(con, f"""SELECT * FROM folders WHERE id=? AND {allowed_projects}
                AND id NOT IN (SELECT item FROM trash WHERE kind='folder')""",
                (number(data.get("folder")), token["project_id"], key))
            items = data.get("sources")
            if not isinstance(items, list) or not items:
                raise ValueError("폴더에 등록할 소스가 없습니다.")
            link = archive.import_files(con,folder,[decode_file(item) for item in items],token)
            tid = int(link.rsplit("=",1)[1])
            con.execute("INSERT INTO imports VALUES(?,?,?,?)",(key,receipt,content_hash,tid))
        return {"task": tid, "url": f"{APP_ORIGIN}/archive/tasks?task={tid}"}, 200 if prior else 201
    prior = con.execute("SELECT * FROM receipts WHERE token_hash=? AND request_id=?", (key, receipt)).fetchone()
    if prior and prior["digest"] != content_hash:
        raise WebError(409, "이 요청 ID로 다른 파일을 이미 올렸습니다.")
    if prior:
        doc_id, ver_id = prior["document_id"], prior["version_id"]
    else:
        folder = find(con, f"SELECT * FROM folders WHERE id=? AND {allowed_projects}",
                      (number(data.get("folder")), token["project_id"], key))
        raw_file = decode_file(data)
        extras = data.get("attachments", [])
        if not isinstance(extras, list):
            raise ValueError("첨부 목록을 확인하세요.")
        attachments = [decode_file(item) for item in extras]
        values = {k: v for k, v in data.items() if isinstance(v, str)}
        existing = number(data["document"]) if data.get("document") else None
        doc_id, ver_id = upload(con, folder, *raw_file, attachments, values, token["name"], existing)
        con.execute("INSERT INTO receipts VALUES(?,?,?,?,?)", (key, receipt, content_hash, doc_id, ver_id))
    return {"document": doc_id, "version": version(con, ver_id)["n"],
            "url": f"{APP_ORIGIN}/documents/{doc_id}?version={ver_id}"}, 200 if prior else 201


def create_project(con, name):
    pid = con.execute("INSERT INTO projects(name) VALUES(?)", (name,)).lastrowid
    return pid, ensure_folder(con, pid, "")


def create_folder(con, pid, path):
    parts = path.split("/")
    for end in range(1, len(parts) + 1):
        if con.execute("""SELECT 1 FROM folders f JOIN trash t ON t.item=f.id AND t.kind='folder'
                          WHERE f.project_id=? AND f.path=?""",
                       (pid, "/".join(parts[:end]))).fetchone():
            raise ValueError("같은 이름의 폴더를 휴지통에서 복원하세요.")
    return ensure_folder(con, pid, path)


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
    if path.startswith("/api/") or path == "/mcp":
        return api(env, con, path, method)
    if path == "/android/DevArchive.apk" and method in {"GET", "HEAD"}:
        return response((ROOT / "android/DevArchive.apk").read_bytes(),
                        kind="application/vnd.android.package-archive",
                        headers=[("Content-Disposition", 'attachment; filename="DevArchive.apk"')])
    if path.startswith("/static/") and path[8:] in STATIC and method == "GET":
        file = ROOT / path[8:]
        kind = "text/css" if file.suffix == ".css" else "text/javascript"
        return response(file.read_bytes(), kind=kind)
    if path.startswith("/static/vs/") and method == "GET":
        file = (ROOT / path[8:]).resolve()
        if not file.is_relative_to((ROOT / "vs").resolve()) or not file.is_file():
            raise WebError(404, "편집기 파일이 없습니다.")
        return response(file.read_bytes(), kind="text/javascript" if file.suffix == ".js" else mimetypes.guess_type(file.name)[0] or "application/octet-stream")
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
    folders = visible_folders(con,user)
    full = {p["id"] for p in projects}
    visible = {f["project_id"] for f in folders}
    library = list(projects) + [dict(id=pid, name=next(f["project"] for f in folders if f["project_id"] == pid))
                                for pid in sorted(visible - full)]
    if method == "GET" and path == "/folder-files":
        fid = number(params.get("folder"))
        if not any(f["id"] == fid for f in folders):
            raise WebError(404, "폴더를 찾을 수 없습니다.")
        rows = con.execute("""SELECT d.id,d.title,v.filename FROM documents d JOIN versions v ON v.id=(
            SELECT id FROM versions WHERE document_id=d.id ORDER BY n DESC LIMIT 1)
            WHERE d.folder_id=? AND d.id NOT IN (SELECT item FROM trash WHERE kind='doc') ORDER BY v.filename""", (fid,))
        return as_json([dict(row) for row in rows])
    if method == "POST":
        values, files = form(env)
        if not hmac.compare_digest(values.get("csrf", "").encode(), csrf.encode()):
            raise WebError(403, "화면을 새로 열고 다시 시도하세요.")
        if path == "/logout":
            con.execute("DELETE FROM sessions WHERE token=?", (digest(raw),))
            return go("/login", [cookie("", 0)])
        if path == "/favorite":
            doc = document(con, number(values.get("document")))
            document_allowed(con, user, doc)
            archive.favorite(con, user["id"], doc["id"], values)
            if values.get("inline"):
                return as_json({"starred":not values.get("remove")})
            return go(f"/documents/{doc['id']}")
        if not user["admin"]:
            raise WebError(403, "읽기 전용 계정입니다.")
        if path == "/upload/check":
            folder = next((f for f in folders if f["id"] == number(values.get("folder"))), None)
            if not folder:
                raise ValueError("대상 폴더를 확인하세요.")
            items = json.loads(values.get("items", "[]"))
            if not isinstance(items, list) or not 1 <= len(items) <= 500:
                raise ValueError("확인할 파일을 선택하세요.")
            doc_id = number(values["document"]) if values.get("document") else None
            if doc_id and len(items) != 1:
                raise ValueError("새 버전은 한 파일만 선택하세요.")
            return as_json([archive.check_upload(con, folder, entry, doc_id) for entry in items])
        if path == "/archive/capture":
            from workbench import capture
            return capture(con,values,files)
        if path == "/archive/review":
            from workbench import review
            return review(con,values,files,user,csrf,folders)
        if path.startswith("/archive/"):
            return go(archive.change(con, path, values, files, user, folders))
        if path in {"/project", "/folder"}:
            if path == "/project":
                name = values.get("name", "").strip()[:120]
                if not name:
                    raise ValueError("프로젝트 이름을 입력하세요.")
                pid, _ = create_project(con, name)
                if values.get("settings"):
                    return go(f"/settings?project={pid}")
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
            folder_id = create_folder(con, pid, folder_path)
            if values.get("settings"):
                return go(f"/settings?project={pid}&folder={folder_id}")
            return go(f"/?project={pid}&folder={folder_id}")
        if path == "/settings/token":
            name = values.get("name", "").strip()
            if not name or len(name)>100:
                raise ValueError("에이전트 이름을 확인하세요.")
            if values.get("revoke"):
                con.execute("DELETE FROM tokens WHERE name=?", (name,))
                return go("/settings?tab=tokens")
            pid = None if values.get("project") == "create" else number(values.get("project"))
            if pid is not None:
                find(con,"SELECT id FROM projects WHERE id=?", (pid,))
            token = secrets.token_urlsafe(36)
            con.execute("INSERT INTO tokens VALUES(?,?,?)", (digest(token),name,pid))
            return response(pages.layout("토큰 발급", f'<article class="document token-result"><h1>토큰 발급</h1><p>이 화면에서 한 번만 표시됩니다. 에이전트의 DOCS_AGENT_TOKEN에 저장하세요.</p><pre class="source">{token}</pre><a href="/settings?tab=tokens">MCP 토큰 목록으로</a></article>', user, csrf, folders=folders))
        if path == "/settings/users":
            name = values.get("name", "").strip()
            password = values.get("password", "")
            if not name or len(name) > 120 or not 12 <= len(password) <= 512:
                raise ValueError("계정 이름과 12자 이상의 비밀번호를 입력하세요.")
            uid = con.execute("INSERT INTO users(name,password,admin) VALUES(?,?,0)", (name, password_hash(password))).lastrowid
            return go(f"/settings?tab=accounts&reader={uid}#reader-{uid}")
        if path == "/settings/folder-access":
            uid, fid = number(values.get("user")), number(values.get("folder"))
            find(con,"SELECT id FROM users WHERE id=? AND admin=0",(uid,))
            if values.get("action") == "grant":
                if not any(f["id"]==fid and f["path"] for f in folders):
                    raise ValueError("하위 폴더를 선택하세요.")
                con.execute("INSERT OR IGNORE INTO folder_grants VALUES(?,?)", (uid,fid))
            elif values.get("action") == "revoke":
                con.execute("DELETE FROM folder_grants WHERE user_id=? AND folder_id=?", (uid,fid))
            else:
                raise ValueError("권한 변경 요청을 확인하세요.")
            return go(f"/settings?tab=accounts&reader={uid}#reader-{uid}")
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
            return go(f"/settings?tab=accounts&reader={uid}#reader-{uid}")
        if path == "/note":
            pid = number(values.get("project"))
            project_allowed(con, user, pid)
            find(con, "SELECT id FROM projects WHERE id=?", (pid,))
            if not any(values.get(k, "").strip() for k in ("done", "verification", "next")):
                raise ValueError("작업 기록을 입력하세요.")
            related = number(values["version"]) if values.get("version") else None
            if related is not None:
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
            name, data = files["file"][0]
            extras = files.get("attachments", [])
            if "expected" in values:
                match = archive.check_upload(con, folder, archive.file_info(name, data, extras), existing)
                if match["head"] != number(values["expected"]) or match["same"]:
                    raise ValueError("최신 버전이 바뀌었거나 같은 파일입니다. 다시 확인하세요.")
                if not values.get("separate"):
                    existing = match["doc"]
            doc_id, _ = upload(con, folder, *files["file"][0], files.get("attachments", []), values, user["name"], existing)
            return go(f"/documents/{doc_id}", [("Set-Cookie", f"last_folder={folder['id']}; Path=/; SameSite=Strict")])
        if matched := re.fullmatch(r"/documents/(\d+)/edit", path):
            doc = document(con, int(matched[1]))
            document_allowed(con, user, doc)
            folder = find(con, "SELECT * FROM folders WHERE id=? AND project_id=?",
                          (number(values.get("folder")), doc["project_id"]))
            title = values.get("title", "").strip()[:160]
            if not title:
                raise ValueError("문서 제목을 입력하세요.")
            if not any(f["id"] == folder["id"] for f in folders):
                raise ValueError("휴지통에 있는 폴더입니다.")
            con.execute("UPDATE documents SET title=?,folder_id=? WHERE id=?", (title, folder["id"], doc["id"]))
            return go(f"/documents/{doc['id']}")
    if method != "GET":
        raise WebError(404, "화면을 찾을 수 없습니다.")
    if path == "/archive/photo" and user["admin"]:
        photo = find(con,"SELECT * FROM captures WHERE id=?",(number(params.get("id")),))
        document(con,version(con,photo["version_id"])["document_id"])
        return response(photo["image"],kind="image/png")
    if path == "/archive/trash" and user["admin"]:
        from storage import purge_trash
        purge_trash(con)
    if path.startswith("/archive/"):
        return archive.screen(con, path, params, user, csrf, projects, folders)
    if path == "/settings" and user["admin"]:
        readers = con.execute("SELECT id,name FROM users WHERE admin=0 ORDER BY name").fetchall()
        grants = con.execute("""SELECT g.user_id,g.project_id,u.name user,p.name project FROM grants g
                               JOIN users u ON u.id=g.user_id JOIN projects p ON p.id=g.project_id
                               ORDER BY u.name,p.name""").fetchall()
        tokens = con.execute("SELECT t.name,coalesce(p.name,'프로젝트 생성') project FROM tokens t LEFT JOIN projects p ON p.id=t.project_id ORDER BY t.name").fetchall()
        scoped = con.execute("""SELECT g.*,u.name user,p.name project,f.path FROM folder_grants g
            JOIN users u ON g.user_id=u.id JOIN folders f ON g.folder_id=f.id JOIN projects p ON f.project_id=p.id""")
        return response(pages.settings(user, csrf, projects, readers, grants, tokens, folders, scoped, params, APP_ORIGIN))
    if path == "/":
        project = find(con, "SELECT * FROM projects WHERE id=?", (number(params["project"]),)) if "project" in params else None
        folder = find(con, "SELECT * FROM folders WHERE id=?", (number(params["folder"]),)) if "folder" in params else None
        if folder and (not project or folder["project_id"] != project["id"] or folder["id"] not in {f["id"] for f in folders}):
            raise WebError(404, "폴더를 찾을 수 없습니다.")
        if project and project["id"] not in visible:
            project_allowed(con, user, project["id"])
        keyword = params.get("q", "").strip()[:160]
        docs = list_documents(con, library, project, folder, keyword, folders)
        starred = {row[0] for row in con.execute("SELECT doc FROM favorites WHERE user=?", (user["id"],))}
        for doc in docs:
            doc["starred"] = doc["id"] in starred
        if params.get("favorites"):
            docs = [doc for doc in docs if doc["id"] in starred]
        elif params.get("recent"):
            opened = {row["doc"]:row["opened"] for row in con.execute("SELECT doc,opened FROM views WHERE user=?", (user["id"],))}
            docs = sorted((d for d in docs if d["id"] in opened), key=lambda d:opened[d["id"]], reverse=True)
        notes = con.execute(NOTES_SQL + " WHERE n.project_id=? ORDER BY n.id DESC LIMIT 100",
                            (project["id"],)).fetchall() if project and project["id"] in full else []
        last = SimpleCookie(env.get("HTTP_COOKIE", "")).get("last_folder")
        active = next((f["id"] for f in folders if last and str(f["id"]) == last.value), None)
        related_versions = []
        if user["admin"] and project and not keyword and (not folder or not folder["path"]):
            related_versions = con.execute("""SELECT v.id,v.n,d.title FROM versions v
                JOIN documents d ON d.id=v.document_id JOIN folders f ON f.id=d.folder_id
                WHERE f.project_id=? AND d.id NOT IN (SELECT item FROM trash WHERE kind='doc') ORDER BY v.id DESC LIMIT 100""", (project["id"],)).fetchall()
        return response(pages.home(user, csrf, folders, project, folder, notes, docs, keyword,
                                   last_folder=active, related_versions=related_versions,
                                   view="즐겨찾기" if params.get("favorites") else "최근 열람" if params.get("recent") else "",
                                   pending=archive.pending_tasks(con,user) if not project and not params else ""))
    if matched := re.fullmatch(r"/documents/(\d+)", path):
        doc = document(con, int(matched[1]))
        document_allowed(con, user, doc)
        versions = con.execute("SELECT id,document_id,n,filename,entry,author,created FROM versions WHERE document_id=? ORDER BY n DESC",
                               (doc["id"],)).fetchall()
        selected = number(params["version"]) if "version" in params else versions[0]["id"]
        ver = next((v for v in versions if v["id"] == selected), None)
        if not ver:
            raise WebError(404, "버전을 찾을 수 없습니다.")
        con.execute("INSERT OR REPLACE INTO views(user,doc,opened) VALUES(?,?,strftime('%Y-%m-%d %H:%M:%f','now'))",
                    (user["id"],doc["id"]))
        files = con.execute("SELECT name,length(data) AS size FROM assets WHERE version_id=? ORDER BY name", (selected,)).fetchall()
        expires = int(time.time()) + 30 * 60
        scope = f"{selected}.{expires}.{digest(raw)}"
        capability = f"{scope}.{signed(scope)}"
        preview = f"{VIEWER_ORIGIN}/view/{capability}/{quote(ver['entry'])}"
        notes = con.execute(NOTES_SQL + " WHERE n.version_id=? ORDER BY n.id DESC", (selected,)).fetchall()
        return response(pages.document(user, csrf, doc, ver, versions, files, preview, VIEWER_ORIGIN, folders, notes,
                                       archive.document_actions(con, user, csrf, doc, ver), pane=params.get("pane")=="1"))
    if matched := re.fullmatch(r"/versions/(\d+)/(original|source|file)", path):
        ver = version(con, int(matched[1]))
        doc = document(con, ver["document_id"])
        document_allowed(con, user, doc)
        if matched[2] == "original" or (matched[2] == "source" and ver["entry"].lower().endswith(".pdf")):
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


BRIDGE = r"""<script>
(() => {
const tabStyle = document.createElement("style");
const strip = '[data-devarchive-strip]';
const rule = strip + ' {display:flex!important;flex-flow:row nowrap!important;overflow-x:auto!important;'+
  'max-width:100%!important;min-width:0!important;box-sizing:border-box!important;gap:3px!important;'+
  'justify-content:flex-start!important;scrollbar-width:thin;padding-block:0!important;height:auto!important;min-height:0!important}'+
  strip + ' > * {flex:0 0 auto!important;white-space:nowrap!important;width:auto!important;margin-block:0!important;'+
  'padding:5px 10px!important;font-size:13px!important;line-height:22px!important;min-height:34px!important;box-sizing:border-box!important}';
let stripNode;
function fileTabs() {
  const marked = document.querySelector("[data-file-tabs]");
  if (marked) return marked;
  const counts = new Map();
  for (const item of document.querySelectorAll('button,a,[role=tab],.tab,[data-tab],[class*="file-tab"]')) {
    const group = item.parentElement;
    if (!group || group === document.body || item.childElementCount>8 ||
        !/\.[a-z0-9]{1,12}(?=$|[\s+\-−(])/i.test(item.textContent.trim())) continue;
    const count = (counts.get(group)||0)+1;
    counts.set(group,count);
    if (count<2 || group.querySelector("pre,article,table,textarea")) continue;
    if (group.matches('[role=tablist],[class*="tabs" i],[id*="tabs" i],.tab-bar,.tabbar,.tab-list') ||
        ["sticky","fixed"].includes(getComputedStyle(group).position)) return group;
  }
}
function setFileTabs(mode) {
  if (mode !== "original" && !stripNode?.isConnected) stripNode = fileTabs();
  if (!stripNode || mode === "original") {
    tabStyle.remove();
    stripNode?.removeAttribute("data-devarchive-strip");
    return;
  }
  stripNode.setAttribute("data-devarchive-strip","");
  tabStyle.media = mode === "single" ? "all" : "(max-width:1000px), (max-height:700px)";
  tabStyle.textContent = rule;
  if (!tabStyle.isConnected) document.head.append(tabStyle);
}
window.addEventListener("message", (event) => {
  if (event.source !== window.parent || event.origin !== APP_ORIGIN) return;
  if (event.data?.command === "file-tabs-mode") {
    setFileTabs(event.data.mode);
    window.parent.postMessage({command:"file-tabs-result",found:!!stripNode},APP_ORIGIN);
    return;
  }
  if (event.data?.command === "snapshot") {
    window.parent.postMessage({command:"screen-text",value:(document.body?.innerText || "").slice(0,100000)},APP_ORIGIN);
    return;
  }
  if (event.data?.command === "measure") {
    for (const root of [document.documentElement, document.body]) {
      if (!root) continue;
      for (const axis of ["X", "Y"]) {
        const clipped = axis === "Y" ? root.scrollHeight > window.innerHeight : root.scrollWidth > window.innerWidth;
        if (clipped && ["hidden","clip"].includes(getComputedStyle(root)["overflow"+axis]))
          root.style.setProperty("overflow-"+axis.toLowerCase(), "auto", "important");
      }
    }
    const width = Math.max(document.documentElement.scrollWidth, document.body?.scrollWidth || 0);
    window.parent.postMessage({command: "width", width}, APP_ORIGIN);
    return;
  }
  if (event.data?.command !== "find") return;
  const value = event.data.value;
  if (typeof value !== "string" || !value || value.length > 120) return;
  const found = window.find(value, false, false, true, false, false, false);
  window.parent.postMessage({command: "find-result", found}, APP_ORIGIN);
});
})();
</script>"""


def viewer_route(env, con):
    if env["REQUEST_METHOD"] != "GET":
        raise WebError(404, "자료를 찾을 수 없습니다.")
    if env["PATH_INFO"] == "/health":
        return as_json({"status": "ok"})
    if env["PATH_INFO"] == "/draft":
        script = """<!doctype html><meta charset="utf-8"><style>body{margin:0}iframe{display:block;width:100%;height:100vh;border:0}</style>
        <iframe sandbox="allow-scripts" title="HTML"></iframe><script>
        addEventListener('message', event => {
          if (event.origin === ORIGIN && event.source === parent && typeof event.data === "string")
            document.querySelector('iframe').srcdoc = event.data;
        });
        </script>"""
        return response(script.replace("ORIGIN",json.dumps(APP_ORIGIN)), headers=[
            ("Content-Security-Policy", f"sandbox allow-scripts; default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:; frame-src 'self'; frame-ancestors {APP_ORIGIN}; base-uri 'none'; form-action 'none'")])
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
    document_allowed(con, user, doc)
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
    if suffix == ".pdf":
        if not data.startswith(b"%PDF-"):
            raise WebError(404, "PDF 미리보기를 찾을 수 없습니다.")
        return response(data, kind="application/pdf", headers=[
            ("Content-Security-Policy", f"frame-ancestors {APP_ORIGIN}"),
            ("Content-Disposition", "inline")])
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
        if env["PATH_INFO"].startswith("/api/") or env["PATH_INFO"] == "/mcp":
            status, data, headers = as_json({"error": message}, status)
            if status == 401 and env["PATH_INFO"] == "/mcp":
                headers.append(("WWW-Authenticate", 'Bearer realm="DevArchive"'))
        else:
            status, data, headers = response(pages.layout("요청 확인",
                f'<section class="login"><h1>요청 확인</h1><p>{pages.h(message)}</p><a href="/">문서함으로</a></section>'), status)
    except sqlite3.IntegrityError:
        if env["PATH_INFO"].startswith("/api/"):
            status, data, headers = as_json({"error": "이미 사용 중인 이름입니다."}, 409)
        else:
            status, data, headers = response(pages.layout("이름 확인",
            '<section class="login"><h1>이미 사용 중인 이름입니다</h1><a href="/">문서함으로</a></section>'), 409)
    if not viewer:
        headers.append(("Content-Security-Policy",
            f"default-src 'self'; style-src 'self' 'unsafe-inline'; worker-src 'self' blob:; frame-src {VIEWER_ORIGIN}; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"))
    elif not any(name == "Content-Security-Policy" for name, _ in headers):
        headers.append(("Content-Security-Policy", "sandbox; default-src 'none'"))
    headers.extend([("X-Content-Type-Options", "nosniff"),
                    ("Referrer-Policy", "no-referrer" if viewer else "same-origin"),
                    ("Cache-Control", "no-store"), ("Content-Length", str(len(data)))])
    start_response(f"{status} {HTTPStatus(status).phrase}", headers)
    return [b"" if env["REQUEST_METHOD"] == "HEAD" else data]
