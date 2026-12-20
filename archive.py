import difflib
import hashlib
import io
import json
import secrets
import zipfile
from pathlib import PurePosixPath

from pages import h, hidden, index_status, layout, offline_page
from storage import LIMIT, SOURCE_TYPES, ensure_folder, safe_name, text, upload

STATES = ("준비", "작업 중", "검증 대기", "검증 완료", "완료", "보류", "오류 발생")
EXCLUDED = {".git", "build", "node_modules", "target", "dist", ".venv", "__pycache__"}


def pending_tasks(con, user):
    rows = con.execute("""SELECT t.id,t.title,t.status,p.name FROM tasks t JOIN projects p ON p.id=t.project_id
        WHERE t.status<>'완료' AND (? OR p.id IN (SELECT project_id FROM grants WHERE user_id=?))
        ORDER BY t.updated DESC,t.id DESC LIMIT 5""",(user["admin"],user["id"]))
    items = "".join(f'<li><a href="/archive/tasks?task={r["id"]}"><strong>{h(r["title"])}</strong><small>{h(r["name"])} · {r["status"]}</small></a></li>' for r in rows)
    return (f'<button data-dialog="pending">진행 중인 작업</button><dialog id="pending"><div class="section-head">'
            f'<h2>진행 중인 작업</h2><button data-close aria-label="닫기">×</button></div><ul>{items}</ul></dialog>') if items else ""


def favorite(con, uid, doc, values):
    if values.get("remove"):
        con.execute("DELETE FROM favorites WHERE user=? AND doc=?", (uid, doc))
    else:
        con.execute("INSERT OR IGNORE INTO favorites VALUES(?,?)", (uid, doc))


def post(action, csrf, caption, **fields):
    inputs = "".join(hidden(key, value) for key, value in fields.items())
    return f'<form method="post" action="{action}">{hidden("csrf",csrf)}{inputs}<button>{h(caption)}</button></form>'


def document_actions(con, user, csrf, doc, ver):
    did = doc["id"]
    starred = con.execute("SELECT 1 FROM favorites WHERE user=? AND doc=?", (user["id"], did)).fetchone()
    star = post("/favorite", csrf, "즐겨찾기 해제" if starred else "즐겨찾기", document=did, remove="1" if starred else "")
    tags = con.execute("SELECT tags FROM labels WHERE doc=?", (did,)).fetchone()
    labels = tags[0] if tags else ""
    vid = ver["id"]
    binary = ver["entry"].lower().endswith(".pdf")
    action = star if binary else f'<a href="/archive/editor?version={vid}">소스 편집 및 비교</a>' + star
    if user["admin"]:
        action += f"""<details><summary>태그 편집</summary><form class="links" action="/archive/tags" method="post">
        {hidden("csrf",csrf)}{hidden("document",did)}<input name="tags" aria-label="태그" value="{h(labels)}" maxlength="300">
        <button>저장</button></form></details>"""
        action += f"""<details><summary>버전 메모</summary><form class="stack" method="post" action="/note">
        {hidden("csrf",csrf)}{hidden("project",doc["project_id"])}{hidden("version",vid)}
        <label>변경 내용<textarea name="done" required></textarea></label><label>다음 할 일<textarea name="next"></textarea></label>
        <button>메모 저장</button></form></details>"""
        action += post("/archive/trash", csrf, "휴지통으로", kind="doc", item=did)
        if ver["entry"].lower().endswith((".htm",".html")):
            snapshot = con.execute("""SELECT v.n,st.updated,t.content FROM versions v JOIN screen_text t ON t.version_id=v.id
                LEFT JOIN screen_times st ON st.version_id=t.version_id
                WHERE v.document_id=? AND v.n<=? ORDER BY v.n DESC LIMIT 1""", (did,ver["n"])).fetchone()
            status = index_status(ver["n"],snapshot["n"] if snapshot else None,snapshot["updated"] if snapshot else None)
            action += f"""<details><summary>실행 화면 통합검색</summary><p>{status}</p>
            <form class="stack" action="/archive/screen" method="post">{hidden("csrf",csrf)}{hidden("version",vid)}
            <button type="button" id="capture-text">현재 화면 글자 가져오기</button>
            <label>검색에 포함할 글자 (비우고 저장하면 삭제)<textarea rows="6" name="content" id="snapshot" maxlength="100000">{h(snapshot["content"] if snapshot and snapshot["n"] == ver["n"] else "")}</textarea></label>
            <button>검색 내용 저장</button></form></details>"""
    code = ""
    if not binary and not ver["entry"].lower().endswith((".html", ".htm")):
        source = con.execute("SELECT data FROM assets WHERE version_id=? AND name=?", (vid, ver["entry"])).fetchone()
        code = f'<pre class="source">{h(text(source[0]))}</pre>'
    return f'<div class="links">{action}</div><p>{h(labels)}</p>', code


def file_data(con, vid):
    row = con.execute("""SELECT a.data FROM assets a JOIN versions v ON v.id=a.version_id
                       WHERE v.id=? AND a.name=v.entry""", (vid,)).fetchone()
    return text(row[0]) if row else ""


def editor(con, user, csrf, params, folders):
    from app import document, version, document_allowed, number
    ver = version(con, number(params.get("version")))
    doc = document(con, ver["document_id"])
    document_allowed(con, user, doc)
    if ver["entry"].lower().endswith(".pdf"):
        from app import WebError
        raise WebError(400, "PDF 및 Office 문서는 새 파일을 올려 수정하세요.")
    history = con.execute("SELECT id,n FROM versions WHERE document_id=? ORDER BY n DESC", (doc["id"],)).fetchall()
    prior = next((row["id"] for row in history if row["n"] < ver["n"]), ver["id"])
    base = number(params.get("base", prior))
    if base not in {row["id"] for row in history}:
        raise ValueError("같은 문서의 버전을 선택하세요.")
    versions = "".join(f'<option value="{row["id"]}" {"selected" if row["id"] == base else ""}>버전 {row["n"]}</option>' for row in history)
    vid = ver["id"]
    header = f"""<a id="edit-back" href="/documents/{doc["id"]}?version={vid}">← 문서</a>
      <strong class="filename" title="{h(ver["entry"])}">{h(ver["entry"])}</strong><span class="edit-version">v{ver["n"]}</span>"""
    controls = photos = ""
    if user["admin"]:
        header += '<button class="primary" data-dialog="save-options">저장</button>'
        restore = ('<button name="restore" value="1" form="edit-source">이 버전 그대로 복원</button>'
                   if vid != history[0]["id"] else "")
        controls = f"""<dialog id="save-options" aria-label="저장 옵션">
        <div class="section-head"><h2>새 버전 저장</h2><button type="button" data-close aria-label="닫기">×</button></div>
        <label class="stack">수정 사유 (선택)<input name="done" maxlength="500" form="edit-source"></label>
        <div class="links"><button class="primary" form="edit-source">새 버전 저장</button>{restore}</div></dialog>"""
        from workbench import photo_panel
        photos = photo_panel(con,vid,csrf)
    before = file_data(con,base)
    after = file_data(con,vid)
    changes = ""
    if before != after:
        lines = difflib.unified_diff(before.splitlines(),after.splitlines(), "기준 버전", "선택한 버전",lineterm="")
        changes = "".join(f'<span class="{"added" if line.startswith("+") else "removed" if line.startswith("-") else "context"}">{h(line)}</span>\\n' for line in lines)
        changes = f'<details open><summary>변경 내역</summary><pre class="source">{changes}</pre></details>'
    preview = ""
    if ver["entry"].lower().endswith((".html", ".htm")):
        from app import VIEWER_ORIGIN
        preview = f'<details id="live"><summary>HTML 실시간 미리보기</summary><iframe class="preview" sandbox="allow-scripts" title="편집 미리보기" src="{h(VIEWER_ORIGIN)}/draft"></iframe></details>'
    return layout("소스 편집", f"""<article class="document source-workspace">
    <div id="edit-tabs" hidden></div><output id="edit-status" role="status"></output>
    <form class="links toolbar" id="compare-version" method="get">{hidden("version",vid)}
    <label>비교 기준 <select name="base">{versions}</select></label><button>비교</button>
    <span>선택한 버전 {ver["n"]}</span></form>
    {photos}<form method="post" action="/archive/save" class="stack" id="edit-source">
    {hidden("csrf",csrf)}{hidden("version",vid)}{hidden("head",history[0]["id"])}
    <div id="monaco" hidden></div>
    <div class="split" id="fallback"><label>기준 파일<textarea readonly id="base">{h(before)}</textarea></label>
    <label><span>선택한 파일</span><textarea aria-label="선택한 파일" id="source" name="content" data-name="{h(ver["entry"])}"
    {"" if user["admin"] else "readonly"}>{h(after)}</textarea></label></div>
    </form>{controls}{preview}<div id="comparison">{changes or "저장된 두 버전이 같습니다."}</div>
    <script defer src="/static/editor.js"></script></article>""", user, csrf, folders=folders, active=doc["folder_id"], doc=doc, editor_header=header)


def save(con, fields, user):
    from app import document, find, number, version
    ver = version(con, number(fields.get("version")))
    doc = document(con, ver["document_id"])
    head = find(con, "SELECT id FROM versions WHERE document_id=? ORDER BY n DESC LIMIT 1", (doc["id"],))
    if number(fields.get("head")) != head["id"]:
        raise ValueError("편집 중 최신 버전이 변경됐습니다. 원본을 다시 확인하세요.")
    assets = dict(con.execute("SELECT name,data FROM assets WHERE version_id=?", (ver["id"],)))
    original = find(con, "SELECT original FROM versions WHERE id=?", (ver["id"],))[0]
    if fields.get("restore"):
        fields["done"] = f'버전 {ver["n"]} 복원'
    else:
        if ver["entry"].lower().endswith(".pdf"):
            raise ValueError("PDF 및 Office 문서는 새 파일을 올려 수정하세요.")
        content = fields["content"].replace("\r\n", "\n")
        old = text(assets[ver["entry"]])
        if "\r\n" in old:
            content = content.replace("\n", "\r\n")
        assets[ver["entry"]] = content.encode("utf-8")
        original = assets[ver["entry"]]
        if ver["filename"].lower().endswith(".zip"):
            buffer = io.BytesIO()
            with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as out:
                for name, data in assets.items():
                    if not name.startswith("attachments/"):
                        out.writestr(name, data)
            original = buffer.getvalue()
    extras = [(name.split("/",1)[1], raw) for name, raw in assets.items() if name.startswith("attachments/")]
    folder = find(con, "SELECT * FROM folders WHERE id=?", (doc["folder_id"],))
    upload(con, folder, ver["filename"], original, extras, fields, user["name"], doc["id"])
    return f'/documents/{doc["id"]}'


def file_info(name, data, extras=()):
    return {"name": name, "size": len(data), "hash": hashlib.sha256(data).hexdigest(),
            "extras": {key: hashlib.sha256(raw).hexdigest() for key,raw in extras}}


def check_upload(con, folder, item, doc_id=None):
    if (not isinstance(item, dict) or not isinstance(item.get("name"), str)
            or type(item.get("size")) is not int or not 0 <= item["size"] <= LIMIT
            or not isinstance(item.get("hash"), str) or len(item["hash"]) != 64
            or not isinstance(item.get("extras"), dict)):
        raise ValueError("파일 정보를 확인하세요.")
    path = PurePosixPath(safe_name(item["name"]))
    target = "/".join(filter(None, [folder["path"], *path.parts[:-1]]))
    rows = con.execute("""SELECT d.id doc,d.title,v.n,v.id,v.filename,length(v.original) size FROM folders f
        JOIN documents d ON d.folder_id=f.id JOIN versions v ON v.id=(
            SELECT id FROM versions WHERE document_id=d.id ORDER BY n DESC LIMIT 1)
        WHERE f.project_id=? AND f.path=? AND f.id NOT IN (SELECT item FROM trash WHERE kind='folder')
        AND d.id NOT IN (SELECT item FROM trash WHERE kind='doc')
        AND (d.id=? OR v.filename=? OR length(v.original)=?)""",
        (folder["project_id"], target, doc_id, path.name, item["size"])).fetchall()
    matches = [r for r in rows if r["doc"] == doc_id] if doc_id else [r for r in rows if r["filename"] == path.name]
    if doc_id and not matches:
        raise ValueError("대상 문서를 열고 새 버전 올리기를 선택하세요.")

    def identical(vid):
        original, filename = con.execute("SELECT original,filename FROM versions WHERE id=?", (vid,)).fetchone()
        if hashlib.sha256(original).hexdigest() != item["hash"]:
            return False
        # ZIP members are already covered by the original hash.
        embedded = set()
        if filename.lower().endswith(".zip"):
            with zipfile.ZipFile(io.BytesIO(original)) as z:
                embedded = {safe_name(f.filename) for f in z.infolist() if not f.is_dir()}
        extras = con.execute("SELECT name,data FROM assets WHERE version_id=? AND name LIKE 'attachments/%'", (vid,))
        return item["extras"] == {name[12:]: hashlib.sha256(data).hexdigest() for name,data in extras if name not in embedded}

    if len(matches) > 1:
        for row in matches:
            if row["size"] == item["size"] and identical(row["id"]):
                return dict(same=True, head=row["id"], doc=row["doc"])
        choices = [dict(doc=r["doc"], head=r["id"], title=r["title"], version=r["n"]) for r in matches]
        return dict(same=False, head=None, doc=None, choices=choices)
    match = matches[0] if matches else None
    head = match["id"] if match else 0
    same = bool(match and match["size"] == item["size"] and identical(head))
    other = old = None
    if match and not same:
        prior = con.execute("SELECT id,n FROM versions WHERE document_id=? AND id<>? AND length(original)=? ORDER BY n DESC",
                            (match["doc"],head,item["size"]))
        old = next((r["n"] for r in prior if identical(r["id"])), None)
    elif not match and len(path.parts) == 1:
        other = next((r["filename"] for r in rows if identical(r["id"])), None)
    return dict(head=head, doc=match["doc"] if match else None, same=same, other=other, old=old)


def import_files(con, folder, sources, user, expected=None):
    count = 0
    if len(sources) > 500 or sum(len(data) for _, data in sources) > LIMIT:
        raise ValueError("폴더는 소스 500개, 24MB까지 등록할 수 있습니다.")
    imported = set()
    for name, raw in sources:
        path = PurePosixPath(safe_name(name))
        if any(part.lower() in EXCLUDED or part.lower().startswith(".env") for part in path.parts):
            continue
        if path.suffix.lower() not in SOURCE_TYPES:
            continue
        if str(path).casefold() in imported:
            raise ValueError("업로드한 폴더에 같은 경로가 중복됩니다.")
        imported.add(str(path).casefold())
        match = check_upload(con, folder, file_info(name, raw))
        if match.get("choices"):
            selected = expected.get(name) if isinstance(expected,dict) else None
            match = next((r for r in match["choices"] if r["head"] == selected), None)
            if not match:
                raise ValueError("같은 이름의 문서 중 수정할 대상을 선택하세요.")
        if expected is not None and (not isinstance(expected,dict) or expected.get(name) != match["head"] or match.get("same")):
            raise ValueError("최신 버전이 바뀌었거나 같은 파일입니다. 다시 확인하세요.")
        target = "/".join(filter(None, [folder["path"], *path.parts[:-1]]))
        fid = ensure_folder(con, folder["project_id"], target) if target else folder["id"]
        parent = con.execute("SELECT * FROM folders WHERE id=?", (fid,)).fetchone()
        if con.execute("SELECT 1 FROM trash WHERE kind='folder' AND item=?", (fid,)).fetchone():
            raise ValueError("같은 경로의 폴더를 휴지통에서 먼저 복원하세요.")
        _, vid = upload(con, parent, path.name, raw, [], {}, user["name"], match["doc"])
        if not count:
            tid = con.execute("INSERT INTO tasks(project_id,title,status,instructions,checklist) VALUES(?,?,?,'','')",
                              (folder["project_id"], f"폴더 업로드 {path.parts[0]}", STATES[0])).lastrowid
        con.execute("INSERT INTO task_versions VALUES(?,?)", (tid, vid))
        count += 1
    if not count:
        raise ValueError("지원하는 소스 파일이 없습니다.")
    return f"/archive/tasks?task={tid}"


def change(con, path, fields, files, user, folders):
    from app import document, find, number, version
    con.execute("BEGIN IMMEDIATE")
    if path == "/archive/screen":
        vid = number(fields.get("version"))
        doc = document(con, version(con,vid)["document_id"])
        value = fields.get("content","").strip()[:100000]
        if value:
            con.execute("INSERT OR REPLACE INTO screen_text VALUES(?,?)", (vid,value))
        else:
            con.execute("DELETE FROM screen_text WHERE version_id=?", (vid,))
        return f'/documents/{doc["id"]}?version={vid}'
    if path == "/archive/save":
        return save(con, fields, user)
    if path == "/archive/import":
        folder = next((f for f in folders if f["id"] == number(fields.get("folder"))), None)
        if not folder:
            raise ValueError("대상 폴더를 확인하세요.")
        return import_files(con, folder, files.get("sources", []), user, json.loads(fields["expected"]) if "expected" in fields else None)
    if path == "/archive/tags":
        doc = document(con, number(fields.get("document")))
        con.execute("INSERT OR REPLACE INTO labels VALUES(?,?)", (doc["id"],fields.get("tags","").strip()[:300]))
        return f'/documents/{doc["id"]}'
    if path == "/archive/trash":
        kind, item = fields.get("kind"), number(fields.get("item"))
        batch = secrets.token_hex(12)
        if kind == "doc":
            document(con, item)
            con.execute("INSERT INTO trash(kind,item,batch) VALUES('doc',?,?)", (item,batch))
        elif kind == "folder":
            root = find(con, "SELECT * FROM folders WHERE id=? AND path<>''", (item,))
            for row in folders:
                if row["project_id"] == root["project_id"] and (row["id"] == item or row["path"].startswith(root["path"] + "/")):
                    con.execute("INSERT INTO trash(kind,item,batch) VALUES('folder',?,?)", (row["id"],batch))
                    con.execute("""INSERT OR IGNORE INTO trash(kind,item,batch) SELECT 'doc',id,?
                                   FROM documents WHERE folder_id=?""", (batch,row["id"]))
        else:
            raise ValueError("휴지통 대상을 확인하세요.")
        return "/archive/trash"
    if path == "/archive/recover":
        batch = fields.get("batch")
        hidden_parents = con.execute("""SELECT DISTINCT parent.batch FROM trash t
            LEFT JOIN documents d ON t.kind='doc' AND d.id=t.item
            JOIN folders f ON f.id=CASE WHEN t.kind='folder' THEN t.item ELSE d.folder_id END
            JOIN folders a ON a.project_id=f.project_id AND (a.id=f.id OR substr(f.path,1,length(a.path)+1)=a.path||'/')
            JOIN trash parent ON parent.kind='folder' AND parent.item=a.id
            WHERE t.batch=? AND parent.batch<>?""", (batch,batch)).fetchall()
        if hidden_parents:
            raise ValueError("상위 폴더를 먼저 복원하세요.")
        con.execute("DELETE FROM trash WHERE batch=?", (batch,))
        return "/archive/trash"
    if path == "/archive/continue":
        tid = number(fields.get("task"))
        task = find(con, "SELECT * FROM tasks WHERE id=?", (tid,))
        files = task_files(con, tid)
        changed = changed_files(con, tid)
        validate_delta(con, tid, files, changed, fields)
        new_id = con.execute("""INSERT INTO tasks(project_id,title,status,instructions,checklist)
            VALUES(?,?,?,?,?)""", (task["project_id"], task["title"][:145] + f" (작업 {tid} 후속)",
                                   STATES[0], task["instructions"], task["checklist"])).lastrowid
        updates = {f["base_id"]: f["id"] for f in changed}
        con.executemany("INSERT INTO task_versions VALUES(?,?)",
                        [(new_id, updates.get(f["id"], f["id"])) for f in files])
        last = con.execute("SELECT next FROM task_log WHERE task=? ORDER BY id DESC LIMIT 1", (tid,)).fetchone()
        con.execute("INSERT INTO task_log(task,author,status,done,next) VALUES(?,?,?,?,?)",
                    (new_id, user["name"], STATES[0], f"작업 {tid}에서 수정본 {len(changed)}개 반영", last[0] if last else ""))
        return f"/archive/tasks?task={new_id}"
    if path == "/archive/progress":
        tid = number(fields.get("task"))
        task = find(con, "SELECT * FROM tasks WHERE id=?", (tid,))
        done, upcoming = (fields.get(key, "").strip() for key in ("done", "next"))
        if not done or max(len(done), len(upcoming)) > 4000:
            raise ValueError("작업 내용을 입력하고 각 항목을 4,000자 이내로 작성하세요.")
        con.execute("INSERT INTO task_log(task,author,status,done,next) VALUES(?,?,?,?,?)",
                    (tid, user["name"], task["status"], done, upcoming))
        con.execute("UPDATE tasks SET updated=CURRENT_TIMESTAMP WHERE id=?", (tid,))
        return f"/archive/tasks?task={tid}"
    if path == "/archive/restore-task":
        tid = number(fields.get("task"))
        task = find(con, "SELECT * FROM tasks WHERE id=?", (tid,))
        files_to_restore = task_files(con, tid)
        total = con.execute("SELECT count(*) FROM task_versions WHERE task=?", (tid,)).fetchone()[0]
        if not files_to_restore or len(files_to_restore) != total:
            raise ValueError("휴지통에 있는 문서를 먼저 복원한 후 작업을 복원하세요.")
        if len({v["document_id"] for v in files_to_restore}) != total:
            raise ValueError("문서별로 복원할 버전을 하나씩 지정하세요.")
        new_task = con.execute("INSERT INTO tasks(project_id,title,status,instructions,checklist) VALUES(?,?,?,?,?)",
            (task["project_id"],task["title"]+" 복원",STATES[0],task["instructions"],task["checklist"])).lastrowid
        for row in files_to_restore:
            doc = document(con, row["document_id"])
            head = find(con,"SELECT id FROM versions WHERE document_id=? ORDER BY n DESC LIMIT 1",(doc["id"],))
            save(con, {"version":str(row["id"]), "head":str(head["id"]), "restore":"1"}, user)
            latest = find(con,"SELECT id FROM versions WHERE document_id=? ORDER BY n DESC LIMIT 1",(doc["id"],))
            con.execute("INSERT INTO task_versions VALUES(?,?)", (new_task,latest["id"]))
        return f"/archive/tasks?task={new_task}"
    if path == "/archive/task":
        pid = number(fields.get("project"))
        find(con, "SELECT id FROM projects WHERE id=?", (pid,))
        title = fields.get("title","").strip()[:160]
        status = fields.get("status", STATES[0])
        if not title or status not in STATES:
            raise ValueError("제목과 상태를 확인하세요.")
        data = (title,status,fields.get("instructions",""),fields.get("checklist",""))
        if fields.get("task"):
            tid = number(fields["task"])
            find(con, "SELECT id FROM tasks WHERE id=? AND project_id=?", (tid,pid))
            con.execute("UPDATE tasks SET title=?,status=?,instructions=?,checklist=?,updated=CURRENT_TIMESTAMP WHERE id=?", (*data,tid))
        else:
            tid = con.execute("INSERT INTO tasks(project_id,title,status,instructions,checklist) VALUES(?,?,?,?,?)", (pid,*data)).lastrowid
        if fields.get("version"):
            vid = number(fields["version"])
            doc = document(con, version(con, vid)["document_id"])
            if doc["project_id"] != pid:
                raise ValueError("작업과 같은 프로젝트에 있는 파일을 선택하세요.")
            con.execute("INSERT OR IGNORE INTO task_versions VALUES(?,?)", (tid,vid))
        if fields.get("unlink"):
            con.execute("DELETE FROM task_versions WHERE task=? AND version=?", (tid, number(fields["unlink"])))
        return f"/archive/tasks?task={tid}"
    raise ValueError("작업 경로를 확인하세요.")



def task_files(con, tid):
    return con.execute("""SELECT v.id,v.n,v.document_id,v.filename,f.path FROM task_versions tv
        JOIN versions v ON v.id=tv.version JOIN documents d ON d.id=v.document_id JOIN folders f ON f.id=d.folder_id
        WHERE tv.task=? AND d.id NOT IN (SELECT item FROM trash WHERE kind='doc') ORDER BY f.path,v.filename""", (tid,)).fetchall()


CHANGED_VERSIONS = """
        FROM task_versions tv JOIN versions base ON base.id=tv.version
        JOIN documents d ON d.id=base.document_id JOIN folders f ON f.id=d.folder_id
        JOIN tasks t ON t.id=tv.task AND t.project_id=f.project_id
        JOIN versions head ON head.document_id=d.id AND head.n=(
            SELECT max(n) FROM versions WHERE document_id=d.id)
        WHERE head.n>base.n AND d.id NOT IN (SELECT item FROM trash WHERE kind='doc')
        AND (head.filename<>base.filename OR head.original<>base.original)"""


def changed_files(con, tid):
    # Compare original bytes, including ZIP assets and line endings.
    return con.execute("""SELECT head.id,head.n,head.document_id,head.filename,f.path,
        base.id AS base_id,base.n AS base_n,base.filename AS base_name
        """ + CHANGED_VERSIONS + """ AND tv.task=?
        ORDER BY f.path,head.filename,base.n""", (tid,)).fetchall()


def revision_key(files, changed):
    pins = [(f["id"], f["path"]) for f in files]
    updates = [(f["base_id"], f["id"]) for f in changed]
    return hashlib.sha256(json.dumps([pins, updates]).encode()).hexdigest()


def validate_delta(con, tid, files, changed, params):
    total = con.execute("SELECT count(*) FROM task_versions WHERE task=?", (tid,)).fetchone()[0]
    if len(files) != total:
        raise ValueError("휴지통에 있는 문서를 먼저 복원하세요.")
    if not changed or params.get("revision") != revision_key(files, changed):
        raise ValueError("변경 목록이 달라졌습니다. 작업 화면을 새로고침한 뒤 다시 확인하세요.")
    if len({f["document_id"] for f in files}) != total:
        raise ValueError("문서마다 기준 버전 하나만 연결하세요.")
    names = {f["base_id"]: f["filename"] for f in changed}
    paths = {(f["path"].casefold(), names.get(f["id"], f["filename"]).casefold()) for f in files}
    if len(paths) != total:
        raise ValueError("수정 후 같은 경로가 되는 파일이 있습니다. 이름을 확인하세요.")


def progress_panel(con, task, before=None):
    tid = task["id"]
    rows = con.execute("""SELECT * FROM task_log WHERE task=? AND (? IS NULL OR id<?)
                          ORDER BY id DESC LIMIT 21""", (tid, before, before)).fetchall()
    records = [f"""<div class="record"><div class="muted">
        <time data-utc datetime="{h(r['created'])}Z">{h(r['created'])} UTC</time>
        {h(r['author'])} · {h(r['status'])}</div><dl><div><dt>작업 내용</dt><dd>{h(r['done'])}</dd></div>
        <div><dt>다음 할 일</dt><dd>{h(r['next']) or '없음'}</dd></div></dl></div>""" for r in rows[:20]]
    body = records[0] if records else ""
    if len(records) > 1:
        body += ("" if before else "<details><summary>이전 기록</summary>") + "".join(records[1:]) + ("" if before else "</details>")
    if len(rows) > 20:
        body += f'<a class="toolbar" href="?task={tid}&amp;before={rows[19]["id"]}">더 오래된 기록</a>'
    if before:
        return f'<section class="task-progress"><h2>이전 작업 기록</h2><a href="?task={tid}">최신 기록으로</a>{body}</section>'
    return '<section class="task-progress"><h2>최근 작업 기록</h2>' + body + '</section>' if body else ""


def task_header(task,csrf,admin,available):
    tid = task["id"]
    log = actions = ""
    if admin:
        actions = """<button data-dialog="task-settings">작업 설정</button>
            <button class="primary" data-dialog="task-log">기록 남기기</button>"""
        log = f"""<dialog id="task-log" aria-label="작업 기록 남기기">
            <div class="section-head"><h2>작업 기록 남기기</h2><button data-close aria-label="닫기">×</button></div>
            <form class="stack" method="post" action="/archive/progress">
            {hidden("csrf",csrf)}{hidden("task",tid)}
            <label>작업 내용<textarea name="done" required rows="4" maxlength="4000" autofocus></textarea></label>
            <label>다음 할 일<textarea name="next" rows="3" maxlength="4000"></textarea></label>
            <button class="primary">기록 저장</button></form></dialog>"""
    download = f'<a class="task-download" href="?task={tid}&amp;export=1">반입용 ZIP 다운로드</a>' if available else ""
    return f"""<article class="document task-detail">
        <div class="task-top"><a href="/archive/tasks">← 작업 목록</a><span>{h(task["status"])}</span></div>
        <div class="task-title"><h1>{h(task["title"])}</h1><div class="task-actions">{download}{actions}</div></div>{log}"""


def export(con, task, files, *, delta=False):
    from app import attachment
    out = io.BytesIO()
    manifest = []
    changes = []
    used = set()
    size = 0
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for row in files:
            name = safe_name("/".join(filter(None, [row["path"],row["filename"]])))
            if name.casefold() in used:
                raise ValueError("같은 경로에 여러 버전이 있습니다. 반입할 버전 하나만 선택하세요.")
            used.add(name.casefold())
            data = con.execute("SELECT original FROM versions WHERE id=?", (row["id"],)).fetchone()[0]
            size += len(data)
            if size > LIMIT:
                raise ValueError("반입 파일은 작업별 24MB까지 선택하세요.")
            archive.writestr("source/" + name, data)
            manifest.append({"path":name,"version":row["n"],"sha256":hashlib.sha256(data).hexdigest()})
            previous_n = row["base_n"] if delta else row["n"] - 1
            previous = con.execute("SELECT id,original FROM versions WHERE document_id=? AND n=?",
                                   (row["document_id"], previous_n)).fetchone()
            old = file_data(con,previous["id"]) if previous else ""
            old_name = name
            if delta:
                old_name = safe_name("/".join(filter(None, [row["path"], row["base_name"]])))
                manifest[-1].update(baseVersion=previous_n, baseFilename=row["base_name"],
                                    baseSha256=hashlib.sha256(previous["original"]).hexdigest())
            current = file_data(con,row["id"])
            for line in difflib.unified_diff(old.replace("\r\n","\n").splitlines(True),
                    current.replace("\r\n","\n").splitlines(True), "a/"+old_name,"b/"+name):
                changes.append(line.rstrip("\n"))
                if not line.endswith("\n"):
                    changes.append("\\ No newline at end of file")
        latest = con.execute("SELECT * FROM task_log WHERE task=? ORDER BY id DESC LIMIT 1", (task["id"],)).fetchone()
        if latest:
            archive.writestr("resume.txt", f"{latest['created']} UTC · {latest['status']}\n작업 내용\n{latest['done']}\n\n다음 할 일\n{latest['next']}\n")
        archive.writestr("manifest.json", json.dumps({"task":task["id"],"files":manifest}, ensure_ascii=False,indent=2))
        archive.writestr("changes.diff", "\n".join(changes) + "\n")
        for target, key, label in (("guide","instructions","작업 순서"), ("checklist","checklist","체크리스트")):
            body = f'<pre>{h(task[key])}</pre>' if task[key] else '<p>등록된 내용이 없습니다.</p>'
            archive.writestr(target+".html", offline_page(f"{task['title']} · {label}", body))
    suffix = "-changes" if delta else ""
    return attachment(out.getvalue(), f'task-{task["id"]}{suffix}.zip')


def screen(con, path, params, user, csrf, projects, folders):
    from app import find, number, project_allowed, response
    if path == "/archive/editor":
        return response(editor(con,user,csrf,params,folders))
    content = '<article class="document trash-list"><a href="/">← 문서함으로</a>'
    if path == "/archive/trash" and user["admin"]:
        title = "휴지통"
        content += "<h1>휴지통</h1><p>삭제한 항목은 30일간 보관합니다.</p>"
        groups = con.execute("""SELECT t.batch,t.deleted,group_concat(coalesce(f.path,d.title),', ') names
            FROM trash t LEFT JOIN folders f ON t.kind='folder' AND f.id=t.item
            LEFT JOIN documents d ON t.kind='doc' AND d.id=t.item GROUP BY t.batch ORDER BY t.deleted DESC""").fetchall()
        if not groups:
            content += '<p class="empty">휴지통이 비어 있습니다.</p>'
        for group in groups:
            restore = post("/archive/recover", csrf, "복원", batch=group["batch"])
            content += f'<div class="trash-row"><strong>{h(group["names"])}</strong><time data-utc datetime="{h(group["deleted"])}Z">{h(group["deleted"])} UTC</time>{restore}</div>'
    elif path == "/archive/tasks" and params.get("task"):
        task = find(con,"SELECT * FROM tasks WHERE id=?", (number(params["task"]),))
        pid = task["project_id"]
        project_allowed(con,user,pid)
        tid = task["id"]
        title = task["title"]
        con.execute("BEGIN")
        files = task_files(con,tid)
        delta = params.get("export") == "changes"
        changed = changed_files(con, tid) if delta or not params.get("export") else []
        total = con.execute("SELECT count(*) FROM task_versions WHERE task=?", (tid,)).fetchone()[0]
        if params.get("export"):
            if len(files) != total:
                raise ValueError("휴지통에 있는 문서를 먼저 복원하세요.")
            if delta:
                validate_delta(con, tid, files, changed, params)
                return export(con, task, changed, delta=True)
            return export(con,task,files)
        available = total == len(files)
        content = task_header(task,csrf,user["admin"],available)
        if not available:
            restore = '<a href="/archive/trash">휴지통에서 연결 파일을 복원</a>하세요.' if user["admin"] else "관리자에게 연결 파일 복원을 요청하세요."
            content += f'<p>일괄 변경과 ZIP 다운로드를 사용하려면 {restore}</p>'
        content += progress_panel(con, task, number(params["before"]) if params.get("before") else None)
        if changed:
            content += f'<section><h2>연결 버전 이후 변경 · {len(changed)}건</h2><div class="task-actions">'
            if available:
                revision = revision_key(files, changed)
                content += f'<a class="toolbar" href="?task={tid}&amp;export=changes&amp;revision={revision}">수정본 ZIP 다운로드</a>'
                if user["admin"]:
                    content += post("/archive/continue", csrf, "수정본을 기준으로 후속 작업 만들기", task=tid, revision=revision)
            content += "</div>"
            for row in changed:
                name = "/".join(filter(None, (row["path"],row["filename"])))
                content += f"""<a class="task-file" href="/archive/editor?version={row['id']}&amp;base={row['base_id']}">
                    <span>{h(name)}</span><span>v{row['base_n']} → v{row['n']} 비교</span></a>"""
            content += "</section>"
        content += f'<section><h2>반입 기준 파일 · {len(files)}개</h2>'
        for row in files:
            name = "/".join(filter(None,(row["path"],row["filename"])))
            content += f'<a class="task-file" href="/documents/{row["document_id"]}?version={row["id"]}"><span>{h(name)}</span><span>버전 {row["n"]}</span></a>'
        if not files:
            content += '<p class="task-empty">연결한 파일이 없습니다.</p>'
        if user["admin"]:
            content += '<button class="connect-file" data-dialog="task-settings">＋ 파일 연결</button>'
        content += '</section>'
        for label,key in (("작업 순서","instructions"),("체크리스트","checklist")):
            if task[key]:
                content += f'<details><summary>{label}</summary><pre>{h(task[key])}</pre></details>'
        if user["admin"]:
            from workbench import panel
            if available:
                content += panel(tid,csrf,len(files))
            options = "".join(f'<option {"selected" if task["status"]==s else ""}>{s}</option>' for s in STATES)
            choices = con.execute("""SELECT v.id,v.n,v.filename,f.path FROM versions v JOIN documents d ON d.id=v.document_id
                JOIN folders f ON f.id=d.folder_id WHERE f.project_id=? AND d.id NOT IN (SELECT item FROM trash WHERE kind='doc')
                ORDER BY v.id DESC""", (pid,))
            sources = "".join(f'<option value="{v["id"]}">{h(v["path"])}/{h(v["filename"])} (버전 {v["n"]})</option>' for v in choices)
            removals = "".join(f'<option value="{v["id"]}">{h(v["path"])}/{h(v["filename"])} (버전 {v["n"]})</option>' for v in files)
            unlink = (f'<label>연결 해제<select name="unlink"><option value="">선택 안 함</option>{removals}</select></label>'
                      if removals else "")
            content += f"""<dialog id="task-settings" aria-label="작업 설정">
            <div class="section-head"><h2>작업 설정</h2><button data-close aria-label="닫기">×</button></div>
            <form class="stack" method="post" action="/archive/task">
            {hidden("csrf",csrf)}{hidden("project",pid)}{hidden("task",tid)}
            <label>작업명<input name="title" value="{h(title)}" required></label>
            <label>진행 상태<select name="status">{options}</select></label>
            <label>파일 추가<select name="version" id="task-file-select"><option value="">선택 안 함</option>{sources}</select></label>
            {unlink}
            <label>작업 순서<textarea name="instructions" rows="5">{h(task["instructions"])}</textarea></label>
            <label>체크리스트<textarea name="checklist" rows="5">{h(task["checklist"])}</textarea></label>
            <button class="primary">작업 저장</button></form>"""
            if files:
                content += '<details><summary>파일 버전 복원</summary>' + post(
                    "/archive/restore-task", csrf, "이 작업의 파일을 새 버전으로 복원", task=tid) + '</details>'
            content += '</dialog>'
    elif path == "/archive/tasks":
        review = params.get("review") == "1"
        title = "변경 검토" if review else "작업 목록"
        content = f'<article class="document task-list"><div class="list-head"><h1>{title}</h1><div class="list-actions">'
        options = "".join(f'<option>{state}</option>' for state in STATES)
        content += f'<select id="task-status" aria-label="진행 상태"><option value="">모든 상태</option>{options}</select>'
        if user["admin"] and projects:
            choices = "".join(f'<option value="{p["id"]}">{h(p["name"])}</option>' for p in projects)
            content += f"""<button class="primary" data-dialog="new-task">＋ 새 작업</button>
            <dialog id="new-task"><div class="section-head"><h2>새 작업</h2><button data-close aria-label="닫기">×</button></div>
            <form class="stack" action="/archive/task" method="post">{hidden("csrf",csrf)}
            <label>프로젝트<select name="project">{choices}</select></label><label>작업명<input name="title" required autofocus placeholder="새 작업명"></label>
            <button class="primary">작업 만들기</button></form></dialog>"""
        content += '</div></div>'
        if review:
            content += '<p>검증 대기 중이거나 연결한 버전 이후 파일이 바뀐 작업입니다.</p>'
        condition = " AND (job.status='검증 대기' OR EXISTS (SELECT 1 " + CHANGED_VERSIONS + " AND tv.task=job.id))" if review else ""
        jobs = con.execute("""SELECT job.id,job.title,job.status,job.updated,p.name,
            (SELECT count(*) FROM task_versions WHERE task=job.id) total FROM tasks job
            JOIN projects p ON p.id=job.project_id
            WHERE (? OR p.id IN (SELECT project_id FROM grants WHERE user_id=?))""" + condition +
            " ORDER BY job.updated DESC,job.id DESC",(user["admin"],user["id"]))
        entries = "".join(f"""<a class="job" data-status="{h(row['status'])}" href="?task={row['id']}"><strong>{h(row['title'])}</strong>
            <span>{h(row['name'])}</span><span>{row['total']}개 파일</span><span>{h(row['status'])}</span>
            <time datetime="{h(row['updated'])}Z" data-utc>{h(row['updated'])}</time></a>""" for row in jobs)
        content += entries + f'<p class="empty" {"hidden" if entries else ""}>표시할 작업이 없습니다.</p>'
    else:
        raise ValueError("페이지를 확인하세요.")
    return response(layout(title,content+"</article>",user,csrf,folders=folders))
