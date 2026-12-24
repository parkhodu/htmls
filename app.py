import base64
import binascii
import gzip
import hashlib
import hmac
import io
import json
import mimetypes
import os
import re
import secrets
import sqlite3
import tempfile
import time
import zipfile
from email import policy
from email.parser import BytesParser
from http import HTTPStatus
from http.cookies import SimpleCookie
from pathlib import Path, PurePosixPath
from urllib.parse import parse_qs, quote, urlsplit

import pages
import trending
import trend_pages
import worklog
import archive
import mcp_upload
from storage import SEARCH_BODY, ZIP_LIMIT, db_path, ARCHIVE_ENTRY, ZIP_CHUNK, ZipStream, append_zip, resume_zip, staged_zip, BINARY_ENTRIES, IMAGE_TYPES, LIMIT, MAX_FILES, database, digest, ensure_folder, folder_zip, normalize, password_hash, safe_name, text, upload, write_note

ROOT = Path(__file__).resolve().parent
APP_ORIGIN = os.getenv("DOCS_ORIGIN", "http://localhost:8080").rstrip("/")
VIEWER_ORIGIN = os.getenv("DOCS_VIEWER_ORIGIN", "http://localhost:8081").rstrip("/")
PUBLIC_HTTPS = os.getenv("DOCS_PUBLIC_HTTPS", "0") == "1"
SECRET = secrets.token_bytes(48)
COOKIE = "docs_session"
STATIC = {"favicon.svg", "app.css", "base.css", "tokens.css", "app.js", "zip-native.min.js", "editor.js", "archive.css", "trending.css"}
SESSION_TTL = 12 * 3600
REMEMBER_TTL = 30 * 24 * 3600
REMEMBER_LIMIT = 180 * 24 * 3600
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
    if size < 0 or size > LIMIT * 4 // 3 + MAX_FILES * 2048:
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
    user = con.execute("""SELECT u.*,s.expires,r.valid_until FROM users u JOIN sessions s ON s.user_id=u.id
                          LEFT JOIN remembered_sessions r ON r.token=s.token
                          WHERE s.token=? AND s.expires>?""", (digest(raw), int(time.time()))).fetchone()
    return raw, user


def signed(value):
    return hmac.new(SECRET, value.encode(), hashlib.sha256).hexdigest()


def csrf_token(raw):
    # Open forms should remain valid across restarts, only for the same session.
    return hmac.new(raw.encode(), b"devarchive:csrf", hashlib.sha256).hexdigest()


def cookie(raw, age):
    secure = "; Secure" if APP_ORIGIN.startswith("https:") else ""
    return ("Set-Cookie", f"{COOKIE}={raw}; Path=/; HttpOnly; SameSite=Strict; Max-Age={age}{secure}")


def project_allowed(con, user, project_id):
    find(con, "SELECT id FROM library_projects WHERE id=?", (project_id,))
    if not user["admin"] and not con.execute("SELECT 1 FROM grants WHERE user_id=? AND project_id=?",
                                             (user["id"], project_id)).fetchone():
        raise WebError(404, "자료를 찾을 수 없습니다.")


def visible_folders(con, user):
    return con.execute("""SELECT f.*,p.name project,coalesce(counts.total,0) file_count
        FROM folders f JOIN library_projects p ON p.id=f.project_id
        LEFT JOIN (SELECT folder_id,count(*) total FROM documents
            WHERE id NOT IN (SELECT item FROM trash WHERE kind='doc') GROUP BY folder_id) counts ON counts.folder_id=f.id
        WHERE f.id NOT IN (SELECT item FROM trash WHERE kind='folder') AND (? OR
        EXISTS(SELECT 1 FROM grants WHERE user_id=? AND project_id=p.id) OR
        EXISTS(SELECT 1 FROM folder_grants g JOIN folders root ON root.id=g.folder_id
            WHERE g.user_id=? AND root.project_id=p.id AND (root.id=f.id OR
            substr(f.path,1,length(root.path)+1)=root.path||'/')))
        ORDER BY p.position NULLS LAST,p.name,f.path""", (user["admin"],user["id"],user["id"])).fetchall()


def document_allowed(con, user, doc):
    if not user["admin"] and not any(f["id"] == doc["folder_id"] for f in visible_folders(con,user)):
        raise WebError(404, "자료를 찾을 수 없습니다.")


def document(con, doc_id):
    return find(con, """SELECT d.*,f.project_id,f.path,p.name project FROM documents d
                        JOIN folders f ON f.id=d.folder_id JOIN active_projects p ON p.id=f.project_id WHERE d.id=? AND d.id NOT IN (SELECT item FROM trash WHERE kind='doc')""", (doc_id,))


def version(con, version_id):
    return find(con, "SELECT id,document_id,n,filename,entry,author,created FROM versions WHERE id=?", (version_id,))


def attachment(data, name, mime=None):
    extension = PurePosixPath(name).suffix.lower()
    fallback = re.sub(r"[^a-zA-Z0-9._-]+", "_", name)
    kind = mime or {".zip":"application/zip", ".pdf":"application/pdf", ".doc":"application/msword",
            ".xls":"application/vnd.ms-excel",
            ".docx":"application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            ".xlsx":"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}.get(extension, "application/octet-stream")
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
            if con.execute("SELECT 1 FROM zip_versions WHERE version=?", (v["id"],)).fetchone():
                link = f'{APP_ORIGIN}/versions/{v["id"]}/original'
                summary += f'<p><a href="{esc(link)}">대용량 ZIP 원본 다운로드 (온라인) · {esc(v["filename"])}</a></p><ul>'
            else:
                entry = v["filename"] if v["entry"] == ARCHIVE_ENTRY else v["entry"]
                summary += f'<p><a href="files/{quote(entry)}">{esc(entry)}</a> (버전 {v["n"]})</p><ul>'
            for row in con.execute("SELECT name,data FROM assets WHERE version_id=? ORDER BY name", (v["id"],)):
                output.writestr("files/" + row["name"], row["data"])
                if row["name"] not in (v["entry"],v["filename"]):
                    summary += f'<li><a href="files/{quote(row["name"])}">{esc(row["name"])}</a></li>'
            summary += "</ul>"
        output.writestr("이어하기.html", pages.offline_page("작업 재개", summary))
    return attachment(archive.getvalue(), "작업-재개.zip")


def zip_roots(con, folders):
    visible = {f["id"] for f in folders}
    rows = con.execute("""SELECT f.*,z.version_id,d.folder_id source FROM zip_folders z
        JOIN folders f ON f.id=z.folder_id JOIN versions v ON v.id=z.version_id
        JOIN documents d ON d.id=v.document_id WHERE d.id NOT IN (SELECT item FROM trash WHERE kind='doc')""")
    return [r for r in rows if r["id"] in visible and r["source"] in visible]


def document_zip(con, root, folders):
    prefix = root["path"] + "/"
    visible = {f["id"] for f in folders if f["project_id"] == root["project_id"]
               and (f["id"] == root["id"] or f["path"].startswith(prefix))}
    rows = con.execute("""SELECT d.folder_id,f.path,v.filename,v.original FROM folders f
        JOIN documents d ON d.folder_id=f.id
        JOIN versions v ON v.id=(SELECT id FROM versions WHERE document_id=d.id ORDER BY n DESC LIMIT 1)
        WHERE f.project_id=? AND (f.id=? OR substr(f.path,1,length(?))=?)
        AND d.id NOT IN (SELECT item FROM trash WHERE kind='doc')""",
        (root["project_id"], root["id"], prefix, prefix))
    tmp = tempfile.TemporaryFile(dir=db_path().parent)
    try:
        total, names = 0, set()
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as package:
            for fid, path, filename, data in rows:
                if fid not in visible:
                    continue
                name = safe_name(str(PurePosixPath(path).relative_to(root["path"]) / filename))
                if normalize(name) in names:
                    raise WebError(409, "폴더에 같은 파일명이 있어 ZIP으로 묶을 수 없습니다.")
                if data is None or total + len(data) > ZIP_LIMIT:
                    raise WebError(413, "대용량 ZIP은 원본으로 받아 주세요. 문서 묶음은 최대 2GB입니다.")
                names.add(normalize(name))
                total += len(data)
                package.writestr(name, data)
        size = tmp.tell()
        tmp.seek(0)
    except BaseException:
        tmp.close()
        raise

    def chunks():
        with tmp:
            yield from iter(lambda: tmp.read(256 * 1024), b"")

    status, data, headers = attachment(chunks(), PurePosixPath(root["path"]).name + "-문서.zip")
    return status, data, [*headers, ("Content-Length", str(size))]


def search_candidates(con, needle):
    # Trigrams narrow the search. Verify the literal substring before showing a hit.
    if len(needle) < 3 or "\0" in needle:
        rows = con.execute("SELECT rowid FROM search_text WHERE instr(body,?)", (needle,))
    else:
        terms = dict.fromkeys(needle[i:i+3] for i in range(min(10,len(needle)-2)))
        query = " AND ".join('"' + term.replace('"','""') + '"' for term in terms)
        rows = con.execute("SELECT rowid FROM search_text WHERE search_text MATCH ?", (query,))
    return {r[0] for r in rows}


def list_documents(con, projects, project, folder, keyword, folders, grouped=(), collection=None, user_id=None):
    ids = [p["id"] for p in projects]
    if not ids:
        return []
    criteria = ["d.id NOT IN (SELECT item FROM trash WHERE kind='doc')", f'f.project_id IN ({",".join("?" for _ in ids)})']
    params = list(ids)
    for root in grouped:
        criteria.append("NOT (f.project_id=? AND (f.id=? OR substr(f.path,1,length(?))=?))")
        prefix = root["path"] + "/"
        params.extend((root["project_id"], root["id"], prefix, prefix))
    if project:
        criteria.append("f.project_id=?")
        params.append(project["id"])
    if folder:
        criteria.append("f.id=?")
        params.append(folder["id"])
    allowed = {f["id"] for f in folders}
    if collection:
        table = {"recent":"views", "favorites":"favorites"}[collection]
        criteria.append(f"d.id IN (SELECT doc FROM {table} WHERE user=?)")
        params.append(user_id)
    needle = normalize(keyword)
    if needle:
        if not con.in_transaction:
            con.execute("BEGIN")
        indexed = {r[0] for r in con.execute("SELECT rowid FROM search_text")}
        candidates = search_candidates(con, needle)
    rows = con.execute(f"""SELECT f.project_id,d.folder_id,d.id,d.title,p.name project,f.path,v.id version_id,v.n,v.created,v.filename,v.entry,sv.n AS indexed_n,st.updated AS indexed_at,coalesce((SELECT tags FROM labels WHERE doc=d.id),'') tags FROM documents d
        JOIN folders f ON f.id=d.folder_id JOIN active_projects p ON p.id=f.project_id
        JOIN versions v ON v.document_id=d.id AND v.n=(SELECT max(n) FROM versions WHERE document_id=d.id)
        LEFT JOIN versions sv ON sv.id=(SELECT x.id FROM versions x JOIN screen_text t ON t.version_id=x.id
            WHERE x.document_id=d.id ORDER BY x.n DESC LIMIT 1)
        LEFT JOIN screen_times st ON st.version_id=sv.id
        WHERE {' AND '.join(criteria)}""", params)
    matches = []
    for row in rows:
        if row["folder_id"] not in allowed:
            continue
        doc = dict(row)
        if needle:
            vid = doc["version_id"]
            content = ""
            if vid not in indexed:
                content = normalize(con.execute(SEARCH_BODY,(vid,)).fetchone()[0])
            elif vid in candidates:
                content = con.execute("SELECT body FROM search_text WHERE rowid=?", (vid,)).fetchone()[0]
            index = content.find(needle)
            if index >= 0:
                doc["excerpt"] = content[max(0, index - 40):index + len(needle) + 70].strip()
            elif needle not in normalize(" ".join(doc[k] for k in ("title","tags","filename","project","path"))):
                continue
        matches.append(doc)
    matches.sort(key=lambda item: item["version_id"], reverse=True)
    return matches


TOKEN_SQL = "SELECT t.*, a.hash IS NOT NULL AS admin FROM tokens t LEFT JOIN admin_tokens a ON a.hash=t.hash"


def agent_token(con, key):
    token = con.execute(TOKEN_SQL + " WHERE t.hash=?", (key,)).fetchone()
    if not token:
        raise WebError(401, "에이전트 인증이 필요합니다.")
    return token


def token_access(token):
    # A project-scoped token must not inherit access from its earlier creator role.
    pid = token["project_id"]
    return token["admin"], pid, token["hash"] if pid is None else None


def token_revision(token):
    return signed(f"token:{token['hash']}:{token['admin']}:{token['project_id']}:{token['name']}")


def zip_chunk(env, con, owner):
    params = query(env)
    if not 0 < number(env.get("CONTENT_LENGTH") or 0) <= ZIP_CHUNK:
        raise WebError(413, "ZIP 조각 크기를 확인하세요.")
    key = append_zip(con, owner, params.get("upload"), number(params.get("pos")), body(env))
    return as_json({"upload": key})


def api(env, con, path, method):
    if path == "/mcp" and env.get("HTTP_ORIGIN") not in (None, APP_ORIGIN):
        raise WebError(403, "MCP 요청 출처를 확인하세요.")
    authorization = env.get("HTTP_AUTHORIZATION", "")
    raw = authorization.removeprefix("Bearer ")
    if raw == authorization:
        raise WebError(401, "에이전트 인증이 필요합니다.")
    token = agent_token(con, digest(raw))
    if path == "/api/zip-chunk" and method == "POST":
        return zip_chunk(env, con, token["hash"])
    if path == "/mcp":
        return mcp_route(env, con, token, method)
    if path == "/api/folders" and method == "GET":
        return as_json(agent_folders(con, token))
    if path not in {"/api/upload", "/api/import", "/api/projects", "/api/folders", "/api/manage"} or method != "POST":
        raise WebError(404, "요청을 찾을 수 없습니다.")
    if not env.get("CONTENT_TYPE", "").startswith("application/json"):
        raise WebError(415, "JSON 요청이 필요합니다.")
    payload = body(env)
    data = json.loads(payload)
    if not isinstance(data, dict):
        raise ValueError("업로드 정보가 필요합니다.")
    if path == "/api/manage":
        op = data.pop("operation", None)
        if not isinstance(op, str) or op not in mcp_upload.MANAGE_TOOLS:
            raise ValueError("관리 도구 이름을 확인하세요.")
        data = dict(operation=op, **mcp_upload.http_arguments(op, data))
    return as_json(*agent_write(con, token, path, data, payload))


def agent_folders(con, token):
    folders = con.execute("""SELECT f.id,f.path,p.name project,p.id project_id
        FROM folders f JOIN library_projects p ON p.id=f.project_id
        WHERE (? OR p.id=? OR p.id IN (SELECT project_id FROM token_projects WHERE token_hash=?))
        AND f.id NOT IN (SELECT item FROM trash WHERE kind='folder') ORDER BY p.position NULLS LAST,p.name,f.path""",
        token_access(token))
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
        if name in mcp_upload.GUIDES:
            guide = mcp_upload.GUIDES[name][1]
            if name == "get_authoring_guide":
                guide += "\n원격 MCP에는 경로 대신 원문 또는 Base64 파일 내용을 전송하세요."
            else:
                guide += f"\nDevArchive 서버 주소는 {APP_ORIGIN} 입니다."
            return {"guide": guide}
        if name == "list_folders":
            return agent_folders(con, token)
        path = {"create_project": "/api/projects", "create_folder": "/api/folders",
                "upload_source_folder": "/api/import"}.get(name, "/api/upload")
        if name in mcp_upload.MANAGE_TOOLS:
            path = "/api/manage"
            data["operation"] = name
        payload = json.dumps(data, sort_keys=True, ensure_ascii=False).encode()
        if len(payload) > LIMIT * 4 // 3 + MAX_FILES * 2048:
            raise ValueError("파일 합계는 100MB까지 지원합니다.")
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


def edit_document(con, doc, folder_id, title):
    find(con, """SELECT id FROM folders WHERE id=? AND project_id=?
        AND id NOT IN (SELECT item FROM trash WHERE kind='folder')""", (folder_id, doc["project_id"]))
    title = title.strip()[:160]
    if not title:
        raise ValueError("문서 제목을 입력하세요.")
    con.execute("UPDATE documents SET title=?,folder_id=? WHERE id=?", (title, folder_id, doc["id"]))


def manage_task(con, data, author):
    op = data["operation"]
    pid, tid = data.get("project"), data.get("task")
    page = data.get("page",1)
    if pid:
        find(con, "SELECT id FROM library_projects WHERE id=?", (pid,))
    if op == "list_tasks":
        if data.get("status",archive.STATES[0]) not in archive.STATES:
            raise ValueError("작업 상태를 확인하세요.")
        return [dict(row, url=f"{APP_ORIGIN}/archive/tasks?task={row['id']}") for row in archive.project_tasks(con,pid)
                if "status" not in data or row["status"] == data["status"]]
    if op == "get_task" and not tid:
        if not pid:
            raise ValueError("task 또는 project 번호를 입력하세요.")
        tid = find(con, "SELECT id FROM active_tasks WHERE project_id=? ORDER BY updated DESC,id DESC LIMIT 1", (pid,))["id"]
    if tid:
        task = find(con, "SELECT * FROM active_tasks WHERE id=? AND project_id IN (SELECT id FROM active_projects)", (tid,))
        if pid and task["project_id"] != pid:
            raise ValueError("작업의 프로젝트를 확인하세요.")
        pid = task["project_id"]
    if op == "get_task":
        files = archive.task_files(con,tid)
        meta = archive.handoff(con,task,files,APP_ORIGIN)
        start = (page-1)*100
        meta["files"] = [dict(document=r["document_id"],version_id=r["id"],version=r["n"],
            filename=r["filename"],path=r["path"],latest_version=r["latest"],locked=r["entry"].lower().endswith(".zip"),
            url=f"{APP_ORIGIN}/documents/{r['document_id']}?version={r['id']}") for r in files[start:start+100]]
        missing = con.execute("SELECT count(*) FROM task_versions WHERE task=?", (tid,)).fetchone()[0] - len(files)
        return dict(task, **meta, file_count=len(files),unavailable=missing,next_page=page+1 if start+100<len(files) else None)
    if op == "get_task_file":
        vid = data["version_id"]
        find(con, "SELECT 1 FROM task_versions WHERE task=? AND version=?", (tid,vid))
        ver = version(con,vid)
        doc = document(con,ver["document_id"])
        if doc["project_id"] != pid:
            raise WebError(404,"연결 파일을 찾을 수 없습니다.")
        result = dict(filename=ver["filename"], version_id=vid,version=ver["n"],
                      url=f"{APP_ORIGIN}/documents/{doc['id']}?version={vid}",locked=ver["entry"].lower().endswith(".zip"))
        if PurePosixPath(ver["entry"]).suffix.lower() in archive.SOURCE_TYPES:
            raw = archive.file_data(con,vid)
            result.update(content=raw[(page-1)*16000:page*16000],next_page=page+1 if len(raw)>page*16000 else None)
        return result
    if op == "complete_task":
        data["status"] = "완료"
    if op == "update_task" and not set(data).intersection(("title","instructions","checklist","done","status")):
        raise ValueError("변경 내용 또는 진행 기록을 입력하세요.")
    if op != "link_task_files":
        tid = archive.save_task(con,pid,data,tid)
    added = 0
    if op == "link_task_files" or data.get("documents") or data.get("folders"):
        added = archive.link_files(con,pid,tid,documents=data.get("documents",[]),folders=data.get("folders",[]))
    if "done" in data or "next" in data:
        archive.log_progress(con,tid,author,data)
    return dict(task=tid,project=pid,linked=added,url=f"{APP_ORIGIN}/archive/tasks?task={tid}",
                status=find(con,"SELECT status FROM active_tasks WHERE id=?", (tid,))["status"])


PROJECT_LIST = "SELECT id,name FROM library_projects ORDER BY position NULLS LAST,name"


def manage_archive(con, data, author):
    op = data["operation"]
    if op == "delete_worklog":
        worklog.delete(con, data)
        return {"deleted":data["entry"]}
    if op == "update_worklog":
        if not (data.keys() & (worklog.FIELDS.keys() | {"date","project","category"})):
            raise ValueError("수정할 항목을 입력하세요.")
        row = find(con, worklog.SELECT + " WHERE w.id=?", (data["entry"],))
        merged = {key:row[key] for key in (*worklog.FIELDS,"date")}
        if not ("project" in data or "category" in data):
            merged["group"] = row["project"] or row["category"]
        result = worklog.save(con, merged | data, author)
        result["url"] = APP_ORIGIN + result["url"]
        return result
    if op in mcp_upload.TASK_TOOLS:
        return manage_task(con,data,author)
    if op == "list_projects":
        return [dict(row) for row in con.execute(PROJECT_LIST)]
    if op == "list_trash":
        return [dict(row) for row in archive.trash_groups(con)]
    if op == "restore_item":
        archive.recover(con, data["batch"])
        return {"restored": data["batch"]}
    if op == "list_documents":
        return folder_files(con, data["folder"])
    if op == "get_document":
        doc = document(con, data["document"])
        ver = find(con, "SELECT id,filename,n,entry FROM versions WHERE document_id=? ORDER BY n DESC LIMIT 1",
                   (doc["id"],))
        result = dict(doc, version=ver["n"], filename=ver["filename"],
                      url=f"{APP_ORIGIN}/documents/{doc['id']}?version={ver['id']}",
                      download=f"{APP_ORIGIN}/versions/{ver['id']}/original")
        if PurePosixPath(ver["entry"]).suffix.lower() in archive.SOURCE_TYPES:
            result["content"] = archive.file_data(con, ver["id"])
        return result
    if op == "update_document":
        doc = document(con, data["document"])
        edit_document(con, doc, data["folder"], data["title"])
        return dict(document(con, doc["id"]))
    action, kind = op.split("_")
    item = data[kind]
    if action == "delete":
        batch = archive.trash_item(con, "doc" if kind == "document" else kind, item)
        return {kind: item, "batch": batch}
    archive.rename(con, kind, item, data["name"])
    return {kind: item, "name": data["name"].strip()}


def folder_files(con, fid):
    rows = con.execute("""SELECT d.id,d.title,v.filename,v.n version FROM documents d JOIN versions v ON v.id=(
        SELECT id FROM versions WHERE document_id=d.id ORDER BY n DESC LIMIT 1)
        WHERE d.folder_id=? AND d.id NOT IN (SELECT item FROM trash WHERE kind='doc') ORDER BY v.filename""", (fid,))
    return [dict(row) for row in rows]


def agent_write(con, token, path, data, payload):
    key = token["hash"]
    receipt = data.get("request_id", "")
    if not isinstance(receipt, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{8,100}", receipt):
        raise ValueError("요청 ID가 필요합니다.")
    staged = path == "/api/upload" and "upload" in data
    if staged:
        if not isinstance(data["upload"], str):
            raise ValueError("ZIP 업로드 정보를 확인하세요.")
        payload = json.dumps({k:v for k,v in data.items() if k != "upload"}, sort_keys=True).encode()
    content_hash = hashlib.sha256(payload).hexdigest()
    con.execute("BEGIN IMMEDIATE")
    token = agent_token(con, key)
    allowed_projects = """(? OR project_id=? OR project_id IN
        (SELECT project_id FROM token_projects WHERE token_hash=?))"""
    operation = data.get("operation") if path == "/api/manage" else None
    if operation == "list_worklog_projects":
        return [dict(row) for row in con.execute(f"""SELECT project_id, name AS project FROM
            (SELECT id AS project_id,name,position FROM library_projects)
            WHERE {allowed_projects} ORDER BY position NULLS LAST,name""", token_access(token))], 200
    if path == "/api/folders" or (operation in ("list_worklogs","export_worklogs","append_worklog") and "project" in data):
        pid = number(data.get("project"))
        find(con, f"SELECT project_id FROM (SELECT id AS project_id FROM library_projects) WHERE project_id=? AND {allowed_projects}",
             (pid, *token_access(token)))
    if operation in ("list_worklogs","export_worklogs"):
        return worklog.records(con, data, token), 200
    if operation in ("append_worklog","update_worklog","delete_worklog"):
        # Both MCP transports share retry receipts, regardless of JSON key order.
        content_hash = hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
    if path == "/api/manage" and operation != "append_worklog":
        if not token["admin"]:
            raise WebError(403, "전체 관리 토큰이 필요합니다.")
        if data["operation"].startswith(("list_", "get_")):
            return manage_archive(con, data, token["name"]), 200
    if path == "/api/projects" and token["project_id"] is not None:
        raise WebError(403, "프로젝트 생성용 토큰이 필요합니다.")
    if path in {"/api/projects", "/api/folders", "/api/manage"}:
        prior = con.execute("SELECT * FROM creation_receipts WHERE token_hash=? AND request_id=?",
                            (key, receipt)).fetchone()
        creation_digest = path + ":" + content_hash
        if prior:
            if prior["digest"] != creation_digest:
                raise WebError(409, "이미 다른 요청에 사용한 ID입니다.")
            return json.loads(prior["result"]), 200
        if operation == "append_worklog":
            if "project" not in data and "category" not in data:
                raise ValueError("get_worklog_guide를 읽고 작성 에이전트가 project ID 또는 category(common/other)를 지정하세요. 대상이 불명확하면 사용자에게 확인하세요.")
            result = worklog.save(con, data, token["name"], key)
            result["url"] = APP_ORIGIN + result["url"]
        elif path == "/api/manage":
            result = manage_archive(con, data, token["name"])
        elif path == "/api/projects":
            name = data.get("name")
            if not isinstance(name, str) or not 0 < len(name.strip()) <= 120:
                raise ValueError("프로젝트 이름을 1~120자로 입력하세요.")
            pid, fid = create_project(con, name.strip())
            con.execute("INSERT INTO token_projects VALUES(?,?)", (key, pid))
        else:
            name = data.get("path")
            if not isinstance(name, str) or not name.strip():
                raise ValueError("폴더 경로를 입력하세요.")
            fid = create_folder(con, pid, safe_name(name.strip()))
        if path != "/api/manage":
            result = {"project": pid, "folder": fid, "url": f"{APP_ORIGIN}/?project={pid}&folder={fid}"}
        con.execute("INSERT INTO creation_receipts VALUES(?,?,?,?)",
                    (key, receipt, creation_digest, json.dumps(result)))
        return result, 201
    folder = find(con, f"""SELECT * FROM folders WHERE id=? AND {allowed_projects}
        AND project_id NOT IN (SELECT project_id FROM trend_legacy)
        AND id NOT IN (SELECT item FROM trash WHERE kind='folder')""",
        (number(data.get("folder")), *token_access(token)))
    raw_file = None
    if path == "/api/upload" and not staged and not data.get("document") and str(data.get("filename")).lower().endswith(".zip"):
        raw_file = decode_file(data)
        if folder_zip(*raw_file):
            if any(data.get(k) for k in ("attachments","title","done","verification","next")):
                raise ValueError("폴더 ZIP은 개별 제목·첨부·작업 기록 없이 올리세요.")
            data = {"folder": data.get("folder"), "sources": [data]}
            path = "/api/import"
    if path == "/api/import":
        url = f"{APP_ORIGIN}/?project={folder['project_id']}"
        # Preserve retries from releases which created a task for each import.
        prior = con.execute("SELECT * FROM imports WHERE token_hash=? AND request_id=?", (key, receipt)).fetchone()
        if prior:
            if prior["digest"] != content_hash:
                raise WebError(409, "이미 다른 요청에서 사용한 ID입니다.")
            tid = prior["task_id"]
            if tid and con.execute("SELECT 1 FROM active_tasks WHERE id=?", (tid,)).fetchone():
                return {"task": tid, "url": f"{APP_ORIGIN}/archive/tasks?task={tid}"}, 200
            return {"task": None, "url": url}, 200
        prior = con.execute("SELECT * FROM creation_receipts WHERE token_hash=? AND request_id=?", (key, receipt)).fetchone()
        if prior:
            if prior["digest"] != path + ":" + content_hash:
                raise WebError(409, "이미 다른 요청에서 사용한 ID입니다.")
            return json.loads(prior["result"]), 200
        items = data.get("sources")
        if not isinstance(items, list) or not 1 <= len(items) <= MAX_FILES:
            raise ValueError(f"등록할 파일 1~{MAX_FILES}개를 선택하세요.")
        link = archive.import_files(con,folder,[raw_file] if raw_file else [decode_file(item) for item in items],token,reuse=True)
        result = {"task": None, "unchanged": link is None, "url": url}
        con.execute("INSERT INTO creation_receipts VALUES(?,?,?,?)",
                    (key, receipt, path + ":" + content_hash, json.dumps(result)))
        return result, 201 if link else 200
    prior = con.execute("SELECT * FROM receipts WHERE token_hash=? AND request_id=?", (key, receipt)).fetchone()
    if prior and prior["digest"] != content_hash:
        raise WebError(409, "이 요청 ID로 다른 파일을 이미 올렸습니다.")
    created = False
    if prior:
        doc_id, ver_id = prior["document_id"], prior["version_id"]
        if staged:
            con.execute("DELETE FROM zip_uploads WHERE id=? AND owner=?", (data["upload"],key))
    else:
        if staged:
            raw_file = staged_zip(con,key,data)
            if len(raw_file[1]) <= LIMIT:
                raise ValueError("100MB 이하의 ZIP은 일반 업로드를 이용하세요.")
        else:
            raw_file = raw_file or decode_file(data)
        extras = data.get("attachments", [])
        if not isinstance(extras, list) or len(extras) > 80:
            raise ValueError("첨부는 80개까지 지정할 수 있습니다.")
        attachments = [decode_file(item) for item in extras]
        values = {k: v for k, v in data.items() if isinstance(v, str)}
        existing = number(data["document"]) if data.get("document") else None
        filename = PurePosixPath(safe_name(raw_file[0])).name
        attachments = [(PurePosixPath(safe_name(name)).name, raw) for name,raw in attachments]
        item = archive.file_info(filename, raw_file[1], attachments)
        if len(item["extras"]) != len(attachments):
            raise ValueError("같은 이름의 첨부가 있습니다.")
        match = archive.check_upload(con, folder, item, existing, latest_only=True)
        if match["same"] and version(con, match["head"])["filename"] == filename:
            doc_id, ver_id = match["doc"], match["head"]
            write_note(con, folder["project_id"], values, token["name"], ver_id)
            if staged:
                con.execute("DELETE FROM zip_uploads WHERE id=? AND owner=?", (data["upload"],key))
        else:
            doc_id, ver_id = upload(con, folder, *raw_file, attachments, values, token["name"], existing)
            created = True
        con.execute("INSERT INTO receipts VALUES(?,?,?,?,?)", (key, receipt, content_hash, doc_id, ver_id))
    ver = version(con,ver_id)
    result = {"document":doc_id,"version":ver["n"],"url":f"{APP_ORIGIN}/documents/{doc_id}?version={ver_id}"}
    return result, 201 if created else 200


def create_project(con, name):
    pid = con.execute("INSERT INTO projects(name) VALUES(?)", (name,)).lastrowid
    con.execute("""INSERT INTO project_order SELECT ?,max(position)+1 FROM project_order HAVING count(*)>0""", (pid,))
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
    if path == "/favicon.ico" and method in {"GET", "HEAD"}:
        return response((ROOT / "favicon.ico").read_bytes(), kind="image/x-icon")
    if path.startswith("/static/") and path[8:] in STATIC and method == "GET":
        file = ROOT / path[8:]
        kind = {".css": "text/css", ".js": "text/javascript", ".svg": "image/svg+xml"}[file.suffix]
        headers = []
        if file.name in pages.STATIC_VERSION and query(env).get("v") == pages.STATIC_VERSION[file.name]:
            headers.append(("Cache-Control","public, max-age=31536000, immutable"))
        return response(file.read_bytes(), kind=kind, headers=headers)
    if path.startswith("/static/vs/") and method == "GET":
        file = (ROOT / path[8:]).resolve()
        if not file.is_relative_to((ROOT / "vs").resolve()) or not file.is_file():
            raise WebError(404, "편집기 파일이 없습니다.")
        return response(file.read_bytes(), kind="text/javascript" if file.suffix == ".js" else mimetypes.guess_type(file.name)[0] or "application/octet-stream")
    raw, user = session(env, con)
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
            remember = values.get("remember") == "1"
            account = con.execute("SELECT * FROM users WHERE name=?", (values.get("username", ""),)).fetchone()
            actual = account["password"] if account else "0" * 32 + ":" + "0" * 128
            attempt = password_hash(values.get("password", "")[:512], actual.split(":", 1)[0])
            if not account or not hmac.compare_digest(actual, attempt):
                NEXT_TRIES[addr] = now + 3
                return response(pages.login("계정 또는 비밀번호를 확인하세요.", remember), 401)
            expected = env.get("HTTP_X_DEVARCHIVE_USER")
            if expected is not None and expected != str(account["id"]):
                raise WebError(403, "편집을 시작한 계정으로 로그인하세요.")
            ttl = REMEMBER_TTL if remember else SESSION_TTL
            con.execute("DELETE FROM sessions WHERE expires<=? OR token=?", (now, digest(raw)))
            raw = secrets.token_urlsafe(36)
            token = digest(raw)
            con.execute("INSERT INTO sessions VALUES(?,?,?)", (token, account["id"], now + ttl))
            if remember:
                con.execute("INSERT INTO remembered_sessions VALUES(?,?)", (token, now + REMEMBER_LIMIT))
            if expected is not None:
                status, data, headers = as_json({"csrf":csrf_token(raw)})
                return status, data, [*headers, cookie(raw, ttl)]
            return go("/", [cookie(raw, ttl)])
    if not user:
        return go("/login")
    status, data, headers = authenticated_route(env, con, path, method, raw, user)
    if user["valid_until"] and status < 400 and path != "/logout":
        # Background polling and asset downloads shouldn't keep an idle device signed in.
        activity = method == "POST" or (method == "GET" and dict(headers).get("Content-Type","").startswith("text/html"))
        now = int(time.time())
        expires = min(now + REMEMBER_TTL, user["valid_until"])
        if activity and expires >= user["expires"] + 86400:
            updated = con.execute("UPDATE sessions SET expires=? WHERE token=? AND expires>? AND expires<?",
                                  (expires, digest(raw), now, expires))
            if updated.rowcount:
                headers.append(cookie(raw, expires - now))
    return status, data, headers


def authenticated_route(env, con, path, method, raw, user):
    csrf = csrf_token(raw)
    params = query(env)
    if path == "/worklog/export" and user["admin"] and method in ("GET","HEAD"):
        fmt = params.get("format","md")
        content = worklog.export(worklog.records(con, params), fmt)
        day, start, end = worklog.period(params)
        stamp = day or (f"{start or 'first'}_{end or 'last'}" if start or end else "all")
        mime = "text/csv" if fmt == "csv" else "text/markdown"
        return attachment(content.encode("utf-8-sig" if fmt=="csv" else "utf-8"),
                          f"worklog-{stamp}.{fmt}", mime+"; charset=utf-8")
    if method == "GET" and user["admin"] and path == "/trending/status":
        return as_json({"running": trending.running.locked(), "revision": trending.revision})
    if method == "GET" and user["admin"] and path == "/trending/guide":
        row = find(con, """SELECT r.repo,r.detail,g.info,g.image,NULL AS jpeg FROM trend_rows r
            LEFT JOIN trend_guides g ON g.day=r.day AND g.repo=r.repo
            WHERE r.day=? AND r.period=? AND r.repo=?""",
            (params.get("day"),params.get("period"),params.get("repo")))
        return response(trend_pages.guide_page(con,row))
    if method in ("GET","HEAD") and user["admin"] and (image := re.fullmatch(r"/trending/image/([0-9a-f]{64})",path)):
        photo = find(con,"SELECT jpeg FROM trend_images WHERE id=?", (image[1],))
        return response(photo["jpeg"],kind="image/jpeg")
    projects = con.execute("""SELECT id,name FROM library_projects WHERE ? OR id IN
        (SELECT project_id FROM grants WHERE user_id=?) ORDER BY position NULLS LAST,name""", (user["admin"], user["id"])).fetchall()
    folders = visible_folders(con,user)
    full = {p["id"] for p in projects}
    visible = {f["project_id"] for f in folders}
    library = list(projects) + [dict(id=pid, name=next(f["project"] for f in folders if f["project_id"] == pid))
                                for pid in sorted(visible - full)]
    if method == "GET" and user["admin"] and path == "/folder-options":
        return as_json([(f["id"], f["project_id"], f["project"], f["path"]) for f in folders])
    if method == "GET" and user["admin"] and path == "/settings/folders":
        pid = number(params.get("project"))
        return as_json(pages.folder_lines(pid, [f for f in folders if f["project_id"] == pid and f["path"]]))
    if method == "GET" and path == "/folder-files":
        fid = number(params.get("folder"))
        if not any(f["id"] == fid for f in folders):
            raise WebError(404, "폴더를 찾을 수 없습니다.")
        files = folder_files(con, fid)
        if params.get("children"):
            return as_json(dict(children=pages.tree(folders, None, fid), files=files))
        return as_json(files)
    if method == "POST":
        if path == "/upload/zip-chunk":
            if user["admin"] and not hmac.compare_digest(env.get("HTTP_X_CSRF","").encode(), csrf.encode()):
                return response("로그인을 확인하세요.",403,"text/plain; charset=utf-8",[("X-Session-Expired","1")])
            if not user["admin"]:
                raise WebError(403, "업로드 권한을 확인하고 화면을 새로고침하세요.")
            return zip_chunk(env, con, digest(raw))
        values, files = form(env)
        if not hmac.compare_digest(values.get("csrf", "").encode(), csrf.encode()):
            if path in ("/archive/save", "/upload", "/upload/check", "/archive/import"):
                return response("화면을 새로 열고 다시 시도하세요.",403,"text/plain; charset=utf-8",[("X-Session-Expired","1")])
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
        if path == "/worklog":
            result = worklog.save(con, values, user["name"])
            if values.get("view") == "calendar":
                return go(worklog.link(view="calendar",date=result["date"]))
            return go(result["url"])
        if path == "/worklog/delete":
            worklog.delete(con, values)
            return go("/worklog")
        if path == "/trending/refresh":
            trending.refresh(background=True)
            return go("/trending?update=1")
        if path == "/trending/watch":
            return go(trend_pages.watch(con, user["id"], values))
        if path in {"/upload", "/archive/import"} and "zips" in values:
            items = json.loads(values["zips"])
            if not isinstance(items, list) or not 1 <= len(items) <= MAX_FILES:
                raise ValueError("ZIP 목록을 확인하세요.")
            con.execute("BEGIN IMMEDIATE")
            field = "file" if path == "/upload" else "sources"
            files.setdefault(field, []).extend(staged_zip(con, digest(raw), item) for item in items)
        if path == "/upload/check":
            folder = next((f for f in folders if f["id"] == number(values.get("folder"))), None)
            if not folder:
                raise ValueError("대상 폴더를 확인하세요.")
            items = json.loads(values.get("items", "[]"))
            if not isinstance(items, list) or not 1 <= len(items) <= MAX_FILES:
                raise ValueError("확인할 파일을 선택하세요.")
            doc_id = number(values["document"]) if values.get("document") else None
            if doc_id and len(items) != 1:
                raise ValueError("새 버전은 한 파일만 선택하세요.")
            checks = [archive.check_upload(con, folder, entry, doc_id) for entry in items]
            claimed = set()
            for item, check in zip(items,checks):
                if not check["same"] and (resume := resume_zip(con, digest(raw), item)) and resume["upload"] not in claimed:
                    check["resume"] = resume
                    claimed.add(resume["upload"])
            return as_json(checks)
        if path == "/archive/capture":
            from workbench import capture
            return capture(con,values,files)
        if path == "/archive/review":
            from workbench import review
            return review(con,values,files,user,csrf,folders)
        if path.startswith("/archive/"):
            target = archive.change(con, path, values, files, user, folders)
            if path == "/archive/save" and env.get("HTTP_ACCEPT") == "application/json":
                return as_json({"saved": target})
            return go(target)
        if path == "/settings/project-order":
            con.execute("BEGIN IMMEDIATE")
            current = [str(p["id"]) for p in con.execute(PROJECT_LIST)]
            if values.get("before") != ",".join(current):
                raise ValueError("프로젝트 목록이 바뀌었습니다. 새로고침 후 다시 정렬하세요.")
            order = values.get("order", "").split(",")
            if sorted(order) != sorted(current):
                raise ValueError("모든 프로젝트를 한 번씩 포함해야 합니다.")
            con.executemany("INSERT OR REPLACE INTO project_order(position,project_id) VALUES(?,?)", enumerate(order))
            return as_json({"saved": True}) if values.get("inline") else go("/settings")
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
            find(con, "SELECT id FROM library_projects WHERE id=?", (pid,))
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
        if path in {"/settings/token", "/settings/token/edit"}:
            name = values.get("name", "").strip()
            if not name or len(name) > 100:
                raise ValueError("에이전트 이름을 확인하세요.")
            con.execute("BEGIN IMMEDIATE")
            editing = path == "/settings/token/edit"
            if editing or values.get("revoke"):
                original = values.get("original") if editing else name
                current = con.execute(TOKEN_SQL + " WHERE t.name=?", (original,)).fetchone()
                if not current or ((editing or "revision" in values) and values.get("revision") != token_revision(current)):
                    raise ValueError("토큰 정보가 변경되었습니다. 목록을 새로고침하세요.")
                key = current["hash"]
                if not editing:
                    con.execute("DELETE FROM tokens WHERE hash=?", (key,))
                    return go("/settings?tab=tokens")
            scope = values.get("project")
            pid = None if scope in {"create", "admin"} else number(scope)
            if pid is not None:
                find(con, "SELECT id FROM library_projects WHERE id=?", (pid,))
            if editing:
                con.execute("UPDATE tokens SET name=?,project_id=? WHERE hash=?", (name, pid, key))
                con.execute("DELETE FROM admin_tokens WHERE hash=?", (key,))
            else:
                token = secrets.token_urlsafe(36)
                key = digest(token)
                con.execute("INSERT INTO tokens VALUES(?,?,?)", (key, name, pid))
            if scope == "admin":
                con.execute("INSERT INTO admin_tokens VALUES(?)", (key,))
            if editing:
                return go("/settings?tab=tokens")
            if values.get("inline"):
                return as_json({"token": token, "name": name})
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
            find(con, "SELECT id FROM library_projects WHERE id=?", (pid,))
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
            find(con, "SELECT id FROM library_projects WHERE id=?", (pid,))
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
            selected = files.get("file", [])
            if not selected:
                raise ValueError("파일을 선택하세요.")
            existing = number(values["document"]) if values.get("document") else None
            if not con.in_transaction:
                con.execute("BEGIN IMMEDIATE")
            name, data = selected[0]
            extras = files.get("attachments", [])
            if len(selected) > 1 or (not existing and folder_zip(name, data)):
                if existing or extras or any(values.get(k, "").strip() for k in ("title","done","verification","next")):
                    raise ValueError("여러 파일이나 폴더 ZIP은 개별 제목·첨부·작업 기록 없이 올리세요.")
                return go(archive.import_files(con, folder, selected, user))
            if "expected" in values:
                match = archive.check_upload(con, folder, archive.file_info(name, data, extras), existing)
                if match["head"] != number(values["expected"]) or match["same"]:
                    raise ValueError("최신 버전이 바뀌었거나 같은 파일입니다. 다시 확인하세요.")
                if not values.get("separate"):
                    existing = match["doc"]
            doc_id, vid = upload(con, folder, name, data, extras, values, user["name"], existing)
            if isinstance(data, ZipStream):
                con.execute("DELETE FROM zip_uploads WHERE id=? AND owner IS NOT NULL", (data.key,))
            return go(f"/documents/{doc_id}", [("Set-Cookie", f"last_folder={folder['id']}; Path=/; SameSite=Strict")])
        if matched := re.fullmatch(r"/documents/(\d+)/edit", path):
            con.execute("BEGIN IMMEDIATE")
            doc = document(con, int(matched[1]))
            edit_document(con, doc, number(values.get("folder")), values.get("title", ""))
            return go(f"/documents/{doc['id']}")
    if method != "GET" and not (method == "HEAD" and re.fullmatch(r"/versions/\d+/original", path)):
        raise WebError(404, "화면을 찾을 수 없습니다.")
    if matched := re.fullmatch(r"/folders/(\d+)/documents\.zip", path):
        root = next((r for r in zip_roots(con, folders) if r["id"] == int(matched[1])), None)
        if not root:
            raise WebError(404, "등록 폴더를 찾을 수 없습니다.")
        return document_zip(con, root, folders)
    if path == "/worklog" and user["admin"]:
        return response(pages.layout("업무일지", worklog.page(con, csrf, params), user, csrf, folders=folders, library=True))
    if path.startswith("/trending") and user["admin"]:
        if path == "/trending/export":
            day = find(con, "SELECT * FROM trend_days WHERE day=?", (params.get("day"),))
            return attachment(trend_pages.export(con, day).encode(), f"github-trending-{day['day']}.html")
        if path == "/trending":
            return response(pages.layout("GitHub 트렌딩", trend_pages.page(con, user["id"], csrf, params),
                                         user, csrf, folders=folders, library=True))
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
                               JOIN users u ON u.id=g.user_id JOIN active_projects p ON p.id=g.project_id
                               ORDER BY u.name,p.name""").fetchall()
        tokens = []
        names = {p["id"]: p["name"] for p in projects}
        for t in con.execute(TOKEN_SQL + " ORDER BY t.name"):
            if t["project_id"] is not None:
                scope = t["project_id"]
                label = "프로젝트 · " + names.get(scope, "휴지통에 있는 프로젝트")
            else:
                scope, label = ("admin", "전체 관리") if t["admin"] else ("create", "프로젝트 생성")
            tokens.append(dict(name=t["name"], project=label, scope=scope, revision=token_revision(t)))
        scoped = con.execute("""SELECT g.*,u.name user,p.name project,f.path FROM folder_grants g
            JOIN users u ON g.user_id=u.id JOIN folders f ON g.folder_id=f.id JOIN active_projects p ON f.project_id=p.id""")
        return response(pages.settings(user, csrf, projects, readers, grants, tokens, folders, scoped, params, APP_ORIGIN))
    if path == "/":
        project = find(con, "SELECT * FROM active_projects WHERE id=?", (number(params["project"]),)) if "project" in params else None
        if project and user["admin"] and con.execute("SELECT 1 FROM trend_legacy WHERE project_id=?", (project["id"],)).fetchone():
            return go("/trending")
        folder = find(con, "SELECT * FROM folders WHERE id=?", (number(params["folder"]),)) if "folder" in params else None
        if folder and (not project or folder["project_id"] != project["id"] or folder["id"] not in {f["id"] for f in folders}):
            raise WebError(404, "폴더를 찾을 수 없습니다.")
        if project and project["id"] not in visible:
            project_allowed(con, user, project["id"])
        keyword = params.get("q", "").strip()[:160]
        roots = zip_roots(con, folders)
        overview = not (folder or keyword or params.get("favorites") or params.get("recent"))
        collection = "favorites" if params.get("favorites") else "recent" if params.get("recent") else None
        docs = list_documents(con, library, project, folder, keyword, folders, roots if overview else (), collection, user["id"])
        starred = {row[0] for row in con.execute("SELECT doc FROM favorites WHERE user=?", (user["id"],))}
        for doc in docs:
            doc["starred"] = doc["id"] in starred
        if collection == "recent":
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
                                   last_folder=active, related_versions=related_versions, roots=roots,
                                   view="즐겨찾기" if params.get("favorites") else "최근 열람" if params.get("recent") else "",
                                   pending=archive.pending_tasks(con,user) if not project and not params else "",
                                   tasks=archive.project_tasks(con,project["id"]) if project and project["id"] in full else None))
    if matched := re.fullmatch(r"/documents/(\d+)", path):
        doc = document(con, int(matched[1]))
        document_allowed(con, user, doc)
        versions = con.execute("SELECT id,document_id,n,filename,entry,author,created,original IS NULL AS chunked FROM versions WHERE document_id=? ORDER BY n DESC",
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
        tasks = con.execute("""SELECT t.id,t.title,v.n FROM active_tasks t JOIN task_versions tv ON t.id=tv.task
            JOIN versions v ON v.id=tv.version WHERE v.document_id=? AND t.project_id=?
            ORDER BY t.updated DESC,t.id DESC""",(doc["id"],doc["project_id"])).fetchall() if doc["project_id"] in full else ()
        return response(pages.document(user, csrf, doc, ver, versions, files, preview, VIEWER_ORIGIN, folders, notes,
                                       archive.document_actions(con, user, csrf, doc, ver), pane=params.get("pane")=="1",tasks=tasks,
                                       extracted=next((r for r in zip_roots(con, folders) if r["version_id"] == selected), None),
                                       standalone=params.get("standalone")=="1"))
    if matched := re.fullmatch(r"/versions/(\d+)/(original|source|file|image)", path):
        ver = version(con, int(matched[1]))
        doc = document(con, ver["document_id"])
        document_allowed(con, user, doc)
        if matched[2] == "original" or (matched[2] == "source" and ver["entry"].lower().endswith(BINARY_ENTRIES)):
            data = find(con, "SELECT original FROM versions WHERE id=?", (ver["id"],))
            if data["original"] is None:
                row = find(con, "SELECT id,size FROM zip_uploads JOIN zip_versions ON upload=id WHERE version=?", (ver["id"],))
                return zip_download(env, row, ver["filename"])
            return attachment(data["original"], ver["filename"])
        name = params.get("name", "") if matched[2] == "file" else ver["entry"]
        data = find(con, "SELECT data FROM assets WHERE version_id=? AND name=?", (ver["id"], name))["data"]
        if matched[2] == "image":
            if PurePosixPath(name).suffix.lower() not in IMAGE_TYPES:
                raise WebError(404, "이미지를 찾을 수 없습니다.")
            return response(data, kind=mimetypes.guess_type(name)[0] or "application/octet-stream",
                            headers=[("Content-Security-Policy", "sandbox; default-src 'none'")])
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


def zip_download(env, row, filename):
    size = row["size"]
    start, end = 0, size
    status, _, headers = attachment(b"", filename)
    headers.append(("Accept-Ranges","bytes"))
    if match := re.fullmatch(r"bytes=(\d*)-(\d*)", env.get("HTTP_RANGE","")):
        if match[1]:
            start = int(match[1])
            if match[2]:
                end = min(size,int(match[2])+1)
        else:
            start = max(0,size-int(match[2] or 0))
        if start >= end:
            return response(b"",416,headers=[("Content-Range",f"bytes */{size}")])
        status = 206
        headers.append(("Content-Range",f"bytes {start}-{end-1}/{size}"))

    def chunks():
        with database() as con:
            stream = ZipStream(con,row["id"],size)
            stream.seek(start)
            while stream.tell() < end:
                yield stream.read(min(ZIP_CHUNK, end-stream.tell()))

    headers.append(("Content-Length",str(end-start)))
    return status, chunks(), headers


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
    except sqlite3.OperationalError as error:
        if getattr(error,"sqlite_errorcode",None) != sqlite3.SQLITE_FULL:
            raise
        message = "서버의 저장 공간 또는 임시 공간이 부족합니다. 관리자에게 문의하세요."
        if env["PATH_INFO"].startswith("/api/"):
            status, data, headers = as_json({"error":message},507)
        else:
            status, data, headers = response(pages.layout("저장 공간 부족",
                f'<section class="login"><h1>저장 공간 부족</h1><p>{message}</p></section>'),507)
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
                    ("Referrer-Policy", "no-referrer" if viewer else "same-origin")])
    if not any(name == "Cache-Control" for name,_ in headers):
        headers.append(("Cache-Control", "no-store"))
    if (not viewer and status == 200 and env["REQUEST_METHOD"] == "GET"
            and env.get("HTTP_SEC_FETCH_SITE","none") in ("same-origin","none")
            and isinstance(data, bytes) and len(data) >= 1024
            and dict(headers).get("Content-Type","").split(";")[0] in
            {"text/html","text/css","text/javascript","application/json","image/svg+xml"}
            and "Content-Disposition" not in dict(headers)
            and not env["PATH_INFO"].startswith(("/api/", "/mcp", "/versions/"))):
        headers.append(("Vary","Accept-Encoding, Sec-Fetch-Site"))
        if re.search(r"(?:^|,)\s*gzip\s*(?:;\s*q=(?:1(?:\.0*)?|0\.\d*[1-9]\d*)\s*)?(?:,|$)",
                     env.get("HTTP_ACCEPT_ENCODING",""),re.I):
            data = gzip.compress(data,compresslevel=4,mtime=0)
            headers.append(("Content-Encoding","gzip"))
    if isinstance(data, bytes):
        headers.append(("Content-Length", str(len(data))))
    start_response(f"{status} {HTTPStatus(status).phrase}", headers)
    if env["REQUEST_METHOD"] == "HEAD":
        return [b""]
    return [data] if isinstance(data, bytes) else data
