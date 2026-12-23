import difflib
import hashlib
import io
import json
import secrets
import zipfile
from pathlib import PurePosixPath

import mistune

from pages import h, hidden, index_status, layout, link_choices, link_dialog, offline_page
from storage import (ARCHIVE_ENTRY, ZIP_LIMIT, ZipStream, BINARY_ENTRIES, BINARY_TYPES, EXCLUDED, LIMIT, LOCKED_ZIP, MAX_FILES, SOURCE_TYPES, STATES, UPLOAD_RULE, UPLOAD_TYPES,
                     open_zip, safe_name, text, upload)


def pending_tasks(con, user):
    rows = con.execute("""SELECT t.id,t.title,t.status,p.name FROM active_tasks t JOIN active_projects p ON p.id=t.project_id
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
    binary = ver["entry"].lower().endswith(BINARY_ENTRIES)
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
        raw = text(source[0])
        if ver["entry"].lower().endswith((".md", ".markdown")):
            markdown = mistune.create_markdown(escape=True, plugins=["table", "task_lists", "strikethrough", "url"])
            code = f'<article class="markdown">{markdown(raw)}</article>'
        else:
            code = f'<pre class="source">{h(raw)}</pre>'
    return f'<div class="links">{action}</div><p>{h(labels)}</p>', code


def file_data(con, vid):
    row = con.execute("""SELECT a.data,v.entry FROM assets a JOIN versions v ON v.id=a.version_id
                       WHERE v.id=? AND a.name=v.entry""", (vid,)).fetchone()
    return text(row[0]) if row and not row["entry"].lower().endswith(BINARY_ENTRIES) else ""


def editor(con, user, csrf, params, folders):
    from app import document, version, document_allowed, number
    ver = version(con, number(params.get("version")))
    doc = document(con, ver["document_id"])
    document_allowed(con, user, doc)
    if ver["entry"].lower().endswith(BINARY_ENTRIES):
        from app import WebError
        raise WebError(400, "암호 ZIP, 이미지, PDF 및 Office 문서는 새 파일을 올려 수정하세요.")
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
    if original is None:
        saved = find(con, "SELECT id,size FROM zip_uploads JOIN zip_versions ON upload=id WHERE version=?", (ver["id"],))
        original = ZipStream(con, saved["id"], saved["size"])
    if fields.get("restore"):
        fields["done"] = f'버전 {ver["n"]} 복원'
    else:
        if ver["entry"].lower().endswith(BINARY_ENTRIES):
            raise ValueError("암호 ZIP, 이미지, PDF 및 Office 문서는 새 파일을 올려 수정하세요.")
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
    return {"name": name, "size": len(data), "hash": data.fingerprint() if isinstance(data, ZipStream) else hashlib.sha256(data).hexdigest(),
            "extras": {key: hashlib.sha256(raw).hexdigest() for key,raw in extras}}


def check_upload(con, folder, item, doc_id=None, *, latest_only=False):
    if (not isinstance(item, dict) or not isinstance(item.get("name"), str)
            or type(item.get("size")) is not int or not 0 <= item["size"] <= (ZIP_LIMIT if item["name"].lower().endswith(".zip") else LIMIT)
            or not isinstance(item.get("hash"), str) or len(item["hash"]) != 64
            or not isinstance(item.get("extras"), dict)):
        raise ValueError("파일 정보를 확인하세요.")
    path = PurePosixPath(safe_name(item["name"]))
    target = "/".join(filter(None, [folder["path"], *path.parts[:-1]]))
    rows = con.execute("""SELECT d.id doc,d.title,v.n,v.id,v.filename,coalesce(length(v.original),z.size) size FROM folders f
        JOIN documents d ON d.folder_id=f.id JOIN versions v ON v.id=(
            SELECT id FROM versions WHERE document_id=d.id ORDER BY n DESC LIMIT 1)
        LEFT JOIN zip_versions zv ON zv.version=v.id LEFT JOIN zip_uploads z ON z.id=zv.upload
        WHERE f.project_id=? AND f.path=? AND f.id NOT IN (SELECT item FROM trash WHERE kind='folder')
        AND d.id NOT IN (SELECT item FROM trash WHERE kind='doc')
        AND (d.id=? OR v.filename=? OR coalesce(length(v.original),z.size)=?)""",
        (folder["project_id"], target, doc_id, path.name, item["size"])).fetchall()
    matches = [r for r in rows if r["doc"] == doc_id] if doc_id else [r for r in rows if r["filename"] == path.name]
    if doc_id and not matches:
        raise ValueError("대상 문서를 열고 새 버전 올리기를 선택하세요.")

    def identical(vid):
        original, filename = con.execute("SELECT original,filename FROM versions WHERE id=?", (vid,)).fetchone()
        if original is None:
            if con.execute("SELECT hash FROM zip_versions WHERE version=?", (vid,)).fetchone()[0] != item["hash"]:
                return False
        elif hashlib.sha256(original).hexdigest() != item["hash"]:
            return False
        # ZIP members are already covered by the original hash.
        embedded = set()
        if original is not None and filename.lower().endswith(".zip"):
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
    if latest_only:
        return dict(head=head, doc=match["doc"] if match else None, same=same)
    if match and not same:
        prior = con.execute("""SELECT v.id,v.n FROM versions v LEFT JOIN zip_versions zv ON zv.version=v.id
                            LEFT JOIN zip_uploads z ON z.id=zv.upload WHERE v.document_id=? AND v.id<>?
                            AND coalesce(length(v.original),z.size)=? ORDER BY n DESC""",
                            (match["doc"],head,item["size"]))
        old = next((r["n"] for r in prior if identical(r["id"])), None)
    elif not match and len(path.parts) == 1:
        other = next((r["filename"] for r in rows if identical(r["id"])), None)
    return dict(head=head, doc=match["doc"] if match else None, same=same, other=other, old=old)


def import_entries(sources, extract):
    count = len(sources)
    size = sum(len(data) for _, data in sources)
    plain = sum(len(data) for name,data in sources if not name.lower().endswith(".zip"))
    if count > MAX_FILES or size > ZIP_LIMIT or plain > LIMIT:
        raise ValueError(UPLOAD_RULE)
    size = plain
    for name, raw in sources:
        path = PurePosixPath(safe_name(name))
        if any(part.lower() in EXCLUDED or part.lower().startswith(".env") for part in path.parts):
            continue
        if path.suffix.lower() != ".zip":
            if extract:
                raise ValueError("ZIP 파일을 선택하세요.")
            if path.suffix.lower() in UPLOAD_TYPES:
                yield path, raw, False
            continue
        with open_zip(raw) as (archive, members, entry):
            if not extract and entry in (ARCHIVE_ENTRY, LOCKED_ZIP):
                size += len(raw)
            else:
                count += len(members) - 1
                size += sum(info.file_size for info in members.values())
            if count > MAX_FILES or size > ZIP_LIMIT:
                raise ValueError(f"폴더로 풀면 {count:,}개, {size/1024**2:,.1f}MB입니다. 최대 2,000개, 2GB까지 풀 수 있습니다. ‘파일 올리기’로 ZIP 원본을 보관하세요.")
            if entry == LOCKED_ZIP and extract:
                raise ValueError("암호 ZIP은 ‘파일 올리기’로 등록한 뒤 문서에서 열어주세요.")
            if entry and not extract:
                yield path, raw, False
                continue
            for child, info in members.items():
                target = path.with_suffix("") / child
                if (target.suffix.lower() not in SOURCE_TYPES | BINARY_TYPES or
                        any(p.lower() in EXCLUDED or p.lower().startswith(".env") for p in target.parts)):
                    continue
                if info.file_size > LIMIT:
                    raise ValueError(f"폴더로 풀 때 파일 하나는 100MB까지 가능합니다. {child}")
                yield target, archive.read(info), True


def import_files(con, folder, sources, user, expected=None, extract=False, *, reuse=False):
    from app import create_folder
    imported = set()
    originals = {}
    if extract:
        for name, raw in sources:
            path = PurePosixPath(safe_name(name))
            if len(path.parts) != 1 or path.suffix.lower() != ".zip":
                raise ValueError("ZIP 파일을 선택하세요.")
            target = "/".join(filter(None, [folder["path"], path.stem]))
            if target in originals or con.execute("SELECT 1 FROM folders WHERE project_id=? AND path=?",
                                                  (folder["project_id"], target)).fetchone():
                raise ValueError("같은 이름의 폴더가 있습니다. ZIP 이름을 바꿔 주세요.")
            originals[target] = (path.name, raw)
    count = 0
    for path, raw, expanded in import_entries(sources, extract):
        name = str(path)
        if str(path).casefold() in imported:
            raise ValueError("업로드한 폴더에 같은 경로가 중복됩니다.")
        imported.add(str(path).casefold())
        match = check_upload(con, folder, file_info(name, raw), latest_only=True)
        if (expanded or reuse) and match.get("same"):
            continue
        if expanded:
            if match.get("head") or match.get("choices"):
                raise ValueError(f"기존 파일과 경로가 겹칩니다. ZIP 이름을 바꾸거나 폴더로 올리세요. {name}")
        if match.get("choices"):
            selected = expected.get(name) if isinstance(expected,dict) else None
            match = next((r for r in match["choices"] if r["head"] == selected), None)
            if not match:
                raise ValueError("같은 이름의 문서 중 수정할 대상을 선택하세요.")
        if not expanded and expected is not None and (not isinstance(expected,dict) or expected.get(name) != match["head"] or match.get("same")):
            raise ValueError("최신 버전이 바뀌었거나 같은 파일입니다. 다시 확인하세요.")
        target = "/".join(filter(None, [folder["path"], *path.parts[:-1]]))
        fid = create_folder(con, folder["project_id"], safe_name(target)) if target else folder["id"]
        parent = con.execute("SELECT * FROM folders WHERE id=?", (fid,)).fetchone()
        upload(con, parent, path.name, raw, [], {}, user["name"], match["doc"])
        count += 1
    if not count:
        if reuse and imported:
            return None
        raise ValueError("새로 등록할 지원 파일이 없습니다.")
    for target, (name, raw) in originals.items():
        root = con.execute("SELECT id FROM folders WHERE project_id=? AND path=?",
                           (folder["project_id"], target)).fetchone()
        if not root:
            raise ValueError(f"등록할 지원 파일이 없습니다. {name}")
        match = check_upload(con, folder, file_info(name, raw))
        if match.get("same"):
            vid = match["head"]
            if con.execute("SELECT 1 FROM zip_folders WHERE version_id=?", (vid,)).fetchone():
                raise ValueError("이미 등록한 ZIP입니다. 원본 문서에서 등록 폴더를 열어 주세요.")
        else:
            _, vid = upload(con, folder, name, raw, [], {}, user["name"], extracted_zip=True)
        con.execute("INSERT INTO zip_folders VALUES(?,?)", (root["id"], vid))
    con.executemany("DELETE FROM zip_uploads WHERE id=? AND owner IS NOT NULL",
                    [(raw.key,) for _,raw in sources if isinstance(raw, ZipStream)])
    url = f"/?project={folder['project_id']}"
    return url + f"&folder={folder['id']}" if extract else url


def rename(con, kind, item, name, parent=None):
    from app import find
    if not isinstance(name, str) or not name.strip():
        raise ValueError("새 이름을 입력하세요.")
    name = name.strip()
    if kind == "project":
        find(con, "SELECT id FROM active_projects WHERE id=?", (item,))
        if len(name) > 120:
            raise ValueError("프로젝트 이름은 120자까지 가능합니다.")
        con.execute("UPDATE projects SET name=? WHERE id=?", (name, item))
        return item
    if kind != "folder" or "/" in name or "\\" in name:
        raise ValueError("폴더 이름을 확인하세요.")
    root = find(con, """SELECT * FROM folders WHERE id=? AND path<>''
        AND id NOT IN (SELECT item FROM trash WHERE kind='folder')""", (item,))
    pid, old = root["project_id"], root["path"]
    base = old.rpartition("/")[0]
    if parent is not None:
        base = find(con, """SELECT path FROM folders WHERE id=? AND project_id=?
            AND id NOT IN (SELECT item FROM trash WHERE kind='folder')""", (parent, pid))["path"] if parent else ""
        if base == old or base.startswith(old + "/"):
            raise ValueError("자기 자신이나 하위 폴더로 이동할 수 없습니다.")
    new = "/".join(filter(None, (base, safe_name(name))))
    paths = con.execute("""SELECT id,path FROM folders WHERE project_id=?
        AND (path=? OR substr(path,1,length(?)+1)=?||'/')""", (pid, old, old, old)).fetchall()
    for row in paths:
        dest = safe_name(new + row["path"][len(old):])
        con.execute("UPDATE folders SET path=? WHERE id=?", (dest, row["id"]))
    return pid


def trash_item(con, kind, item):
    from app import document, find
    batch = secrets.token_hex(12)
    if kind == "task":
        find(con, "SELECT id FROM active_tasks WHERE id=? AND project_id IN (SELECT id FROM active_projects)", (item,))
    elif kind == "doc":
        document(con, item)
    elif kind == "folder":
        find(con, """SELECT id FROM folders WHERE id=? AND path<>''
            AND id NOT IN (SELECT item FROM trash WHERE kind='folder')""", (item,))
    elif kind == "project":
        find(con, "SELECT id FROM active_projects WHERE id=?", (item,))
    else:
        raise ValueError("휴지통 대상을 확인하세요.")
    con.execute("INSERT INTO trash(kind,item,batch) VALUES(?,?,?)", (kind, item, batch))
    if kind == "project":
        con.execute("""INSERT OR IGNORE INTO trash(kind,item,batch)
            SELECT 'folder',id,? FROM folders WHERE project_id=?""", (batch, item))
    elif kind == "folder":
        con.execute("""INSERT OR IGNORE INTO trash(kind,item,batch)
            SELECT 'folder',f.id,? FROM folders f JOIN folders root ON f.project_id=root.project_id
            WHERE root.id=? AND substr(f.path,1,length(root.path)+1)=root.path||'/'""", (batch, item))
    if kind in ("folder", "project"):
        con.execute("""INSERT OR IGNORE INTO trash(kind,item,batch) SELECT 'doc',id,? FROM documents
            WHERE folder_id IN (SELECT item FROM trash WHERE kind='folder' AND batch=?)""", (batch, batch))
    return batch


def trash_selection(con, items):
    if not isinstance(items, list) or not items:
        raise ValueError("삭제할 항목을 선택하세요.")
    projects = set()
    folders = {}
    for row in items:
        if not isinstance(row, dict) or type(row.get("id")) is not int:
            raise ValueError("삭제할 항목을 확인하세요.")
        item = row["id"]
        if row.get("kind") == "project":
            found = con.execute("SELECT name FROM active_projects WHERE id=?", (item,)).fetchone()
            projects.add(item)
        elif row.get("kind") == "folder" and type(row.get("project")) is int:
            pid = row["project"]
            found = con.execute("""SELECT path FROM folders WHERE id=? AND project_id=? AND path<>''
                AND id NOT IN (SELECT item FROM trash WHERE kind='folder')""", (item,pid)).fetchone()
            if found:
                folders[pid, found[0]] = item
        else:
            raise ValueError("프로젝트와 폴더만 선택할 수 있습니다.")
        if not found or found[0] != row.get("name"):
            raise ValueError("목록이 변경되었습니다. 새로고침 후 다시 선택하세요.")
    for pid in projects:
        trash_item(con, "project", pid)
    for (pid, path), fid in folders.items():
        if pid not in projects and not any((pid, str(p)) in folders for p in PurePosixPath(path).parents):
            trash_item(con, "folder", fid)


def trash_groups(con):
    return con.execute("""SELECT t.batch,t.deleted,coalesce('프로젝트 · '||max(p.name),
        '작업 · '||max(owner.name)||' / '||max(job.title), group_concat(coalesce(f.path,d.title),', ')) names FROM trash t
        LEFT JOIN tasks job ON t.kind='task' AND job.id=t.item
        LEFT JOIN projects owner ON job.project_id=owner.id
        LEFT JOIN projects p ON t.kind='project' AND p.id=t.item
        LEFT JOIN folders f ON t.kind='folder' AND f.id=t.item
        LEFT JOIN documents d ON t.kind='doc' AND d.id=t.item
        GROUP BY t.batch ORDER BY t.deleted DESC""").fetchall()


def recover(con, batch):
    if not con.execute("SELECT 1 FROM trash WHERE batch=?", (batch,)).fetchone():
        raise ValueError("휴지통에서 복원할 항목을 찾을 수 없습니다.")
    if con.execute("""SELECT 1 FROM trash t JOIN tasks job ON job.id=t.item WHERE t.kind='task'
            AND t.batch=? AND job.project_id NOT IN (SELECT id FROM active_projects)""", (batch,)).fetchone():
        raise ValueError("프로젝트를 먼저 복원하세요.")
    hidden_parents = con.execute("""SELECT DISTINCT parent.batch FROM trash t
        LEFT JOIN documents d ON t.kind='doc' AND d.id=t.item
        JOIN folders f ON f.id=CASE WHEN t.kind='folder' THEN t.item ELSE d.folder_id END
        JOIN folders a ON a.project_id=f.project_id AND (a.path='' OR a.id=f.id OR substr(f.path,1,length(a.path)+1)=a.path||'/')
        JOIN trash parent ON parent.kind='folder' AND parent.item=a.id
        WHERE t.batch=? AND parent.batch<>?""", (batch,batch)).fetchall()
    if hidden_parents:
        raise ValueError("상위 폴더를 먼저 복원하세요.")
    con.execute("DELETE FROM trash WHERE batch=?", (batch,))


def project_tasks(con, pid):
    return con.execute("""SELECT t.id,t.title,t.status,t.updated,
        (SELECT count(*) FROM task_versions WHERE task=t.id) files,
        (SELECT next FROM task_log WHERE task=t.id ORDER BY id DESC LIMIT 1) AS next
        FROM active_tasks t JOIN active_projects p ON p.id=t.project_id
        WHERE t.project_id=? ORDER BY t.updated DESC,t.id DESC""", (pid,)).fetchall()


def latest_files(con, pid):
    return con.execute("""SELECT d.id document_id,d.title,v.filename,v.id,v.n,f.path
        FROM folders f JOIN documents d ON d.folder_id=f.id
        JOIN versions v ON v.id=(SELECT id FROM versions WHERE document_id=d.id ORDER BY n DESC LIMIT 1)
        WHERE f.project_id=? AND d.id NOT IN (SELECT item FROM trash WHERE kind='doc')
        AND f.id NOT IN (SELECT item FROM trash WHERE kind='folder')
        ORDER BY f.path,v.filename,d.id""", (pid,)).fetchall()


def link_files(con, pid, tid, *, versions=(), documents=(), folders=()):
    from app import find
    find(con, "SELECT id FROM active_tasks WHERE id=? AND project_id=?", (tid,pid))
    for ids in (versions,documents,folders):
        if not isinstance(ids,(list,tuple)) or len(ids)>MAX_FILES or any(type(i) is not int or i<=0 for i in ids):
            raise ValueError("연결할 파일 또는 폴더 번호를 확인하세요.")
    files = latest_files(con, pid)
    paths = {r["id"]:r["path"] for r in con.execute("""SELECT id,path FROM folders WHERE project_id=?
        AND id NOT IN (SELECT item FROM trash WHERE kind='folder')""",(pid,))}
    if (set(documents) - {r["document_id"] for r in files} or set(versions) - {r["id"] for r in files}
            or set(folders) - paths.keys()):
        raise ValueError("같은 프로젝트의 최신 파일만 연결할 수 있습니다. 목록을 새로고침하세요.")
    roots = {paths[i] for i in folders}
    docs, vids = set(documents), set(versions)
    selected = [r for r in files if r["id"] in vids or r["document_id"] in docs or
                "" in roots or r["path"] in roots or any(str(p) in roots for p in PurePosixPath(r["path"]).parents)]
    if not 1 <= len(selected) <= MAX_FILES:
        raise ValueError(f"파일을 1~{MAX_FILES:,}개 선택하세요.")
    pinned = {r["document_id"] for r in task_files(con, tid)}
    additions = [(tid,r["id"]) for r in selected if r["document_id"] not in pinned]
    con.executemany("INSERT INTO task_versions VALUES(?,?)", additions)
    if additions:
        con.execute("UPDATE tasks SET updated=strftime('%Y-%m-%d %H:%M:%f','now') WHERE id=?", (tid,))
    return len(additions)


def save_task(con, pid, fields, tid=None):
    from app import find
    find(con, "SELECT id FROM active_projects WHERE id=?", (pid,))
    old = dict(find(con,"SELECT * FROM active_tasks WHERE id=? AND project_id=?", (tid,pid))) if tid else {}
    title = fields.get("title",old.get("title","")).strip()
    status = fields.get("status",old.get("status",STATES[0]))
    if not title or len(title)>160 or status not in STATES:
        raise ValueError("작업명은 1~160자로 입력하고 진행 상태를 확인하세요.")
    data = (title,status,fields.get("instructions",old.get("instructions","")),fields.get("checklist",old.get("checklist","")))
    if tid:
        con.execute("""UPDATE tasks SET title=?,status=?,instructions=?,checklist=?,
            updated=strftime('%Y-%m-%d %H:%M:%f','now') WHERE id=?""", (*data,tid))
        return tid
    return con.execute("""INSERT INTO tasks(project_id,title,status,instructions,checklist,updated)
        VALUES(?,?,?,?,?,strftime('%Y-%m-%d %H:%M:%f','now'))""", (pid,*data)).lastrowid


def log_progress(con, tid, author, fields):
    from app import find
    task = find(con, "SELECT * FROM active_tasks WHERE id=? AND project_id IN (SELECT id FROM active_projects)", (tid,))
    done, upcoming = (fields.get(key, "").strip() for key in ("done", "next"))
    if not done or max(len(done), len(upcoming)) > 4000:
        raise ValueError("작업 내용을 입력하고 각 항목을 4,000자 이내로 작성하세요.")
    con.execute("INSERT INTO task_log(task,author,status,done,next) VALUES(?,?,?,?,?)",
                (tid, author, task["status"], done, upcoming))
    con.execute("UPDATE tasks SET updated=strftime('%Y-%m-%d %H:%M:%f','now') WHERE id=?", (tid,))


def change(con, path, fields, files, user, folders):
    from app import document, find, number, version
    if not con.in_transaction:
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
        return import_files(con, folder, files.get("sources", []), user,
                            json.loads(fields["expected"]) if "expected" in fields else None, fields.get("extract") == "1")
    if path == "/archive/tags":
        doc = document(con, number(fields.get("document")))
        con.execute("INSERT OR REPLACE INTO labels VALUES(?,?)", (doc["id"],fields.get("tags","").strip()[:300]))
        return f'/documents/{doc["id"]}'
    if path == "/archive/trash-tasks":
        selected = [(number(key[4:]), updated) for key, updated in fields.items() if key.startswith("job-")]
        if not selected:
            raise ValueError("삭제할 작업을 선택하세요.")
        for tid, updated in selected:
            if find(con, "SELECT updated FROM active_tasks WHERE id=?", (tid,))[0] != updated:
                raise ValueError("작업이 바뀌었습니다. 새로고침한 뒤 다시 선택하세요.")
            trash_item(con, "task", tid)
        return "/archive/tasks"
    if path == "/archive/trash-selection":
        trash_selection(con, json.loads(fields.get("items", "[]")))
        return "/settings?tab=projects"
    if path == "/archive/trash":
        if fields.get("kind") == "task":
            raise ValueError("작업 목록에서 삭제할 작업을 선택하세요.")
        trash_item(con, fields.get("kind"), number(fields.get("item")))
        return "/archive/trash"
    if path == "/archive/recover":
        recover(con, fields.get("batch"))
        return "/archive/trash"
    if path == "/archive/rename":
        item = number(fields.get("item"))
        parent = number(fields["parent"]) if "parent" in fields else None
        pid = rename(con, fields.get("kind"), item, fields.get("name"), parent)
        return f"/settings?project={pid}" + (f"&folder={item}" if fields.get("kind") == "folder" else "")
    if path == "/archive/task-files":
        tid = number(fields.get("task"))
        task = find(con, "SELECT * FROM active_tasks WHERE id=? AND project_id IN (SELECT id FROM active_projects)", (tid,))
        files = task_files(con,tid)
        total = con.execute("SELECT count(*) FROM task_versions WHERE task=?", (tid,)).fetchone()[0]
        pins = {key for key in fields if key.startswith("pin_")}
        if not files or len(files) != total or pins != {f"pin_{r['id']}" for r in files}:
            raise ValueError("연결 파일이 변경되었습니다. 작업 화면을 새로고침하세요.")
        versions = {v["id"]:v for v in task_versions(con,tid,task["project_id"])}
        chosen, paths = {}, set()
        for row in files:
            vid = number(fields[f"pin_{row['id']}"])
            if not vid:
                continue
            v = versions.get(vid)
            if not v or v["document_id"] != row["document_id"]:
                raise ValueError("연결한 문서의 버전을 선택하세요.")
            path_key = (row["path"].casefold(), v["filename"].casefold())
            if row["document_id"] in chosen or path_key in paths:
                raise ValueError("같은 문서나 같은 경로의 파일은 하나만 선택하세요.")
            paths.add(path_key)
            chosen[row["document_id"]] = vid
        if set(chosen.values()) != {f["id"] for f in files}:
            con.execute("DELETE FROM task_versions WHERE task=?", (tid,))
            con.executemany("INSERT INTO task_versions VALUES(?,?)", [(tid,vid) for vid in chosen.values()])
            con.execute("UPDATE tasks SET updated=strftime('%Y-%m-%d %H:%M:%f','now') WHERE id=?", (tid,))
        return f"/archive/tasks?task={tid}"
    if path == "/archive/continue":
        tid = number(fields.get("task"))
        task = find(con, "SELECT * FROM active_tasks WHERE id=? AND project_id IN (SELECT id FROM active_projects)", (tid,))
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
        if "status" in fields:
            current = find(con,"SELECT project_id FROM active_tasks WHERE id=?", (tid,))
            save_task(con,current["project_id"],fields,tid)
        log_progress(con,tid,user["name"],fields)
        return f"/archive/tasks?task={tid}"
    if path == "/archive/restore-task":
        tid = number(fields.get("task"))
        task = find(con, "SELECT * FROM active_tasks WHERE id=? AND project_id IN (SELECT id FROM active_projects)", (tid,))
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
    if path in {"/archive/task", "/archive/link-files"}:
        pid = number(fields.get("project"))
        tid = number(fields["task"]) if fields.get("task") else None
        if path == "/archive/link-files":
            if not tid:
                tid = save_task(con,pid,fields)
            versions = json.loads(fields.get("versions","[]"))
            if fields.get("task") or versions != []:
                link_files(con,pid,tid,versions=versions)
            return f"/archive/tasks?task={tid}"
        tid = save_task(con,pid,fields,tid)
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



def task_versions(con, tid, pid):
    return con.execute("""SELECT v.id,v.document_id,v.n,v.filename FROM versions v
        JOIN documents d ON d.id=v.document_id JOIN folders f ON f.id=d.folder_id
        WHERE f.project_id=? AND v.document_id IN (
            SELECT base.document_id FROM task_versions tv JOIN versions base ON base.id=tv.version WHERE tv.task=?
        ) ORDER BY v.n DESC""", (pid,tid))


def task_files_dialog(con, task, files, csrf):
    versions = {}
    for v in task_versions(con,task["id"],task["project_id"]):
        versions.setdefault(v["document_id"],[]).append(v)
    rows = []
    for row in files:
        name = "/".join(filter(None,(row["path"],row["filename"])))
        options = "".join(f'<option value="{v["id"]}" {"selected" if v["id"]==row["id"] else ""}>'
                          f'v{v["n"]}{" · 최신" if v["n"]==row["latest"] else ""}'
                          f'{(" · "+h(v["filename"])) if v["filename"]!=row["filename"] else ""}</option>'
                          for v in versions[row["document_id"]])
        rows.append(f"""<label><span>{h(name)}<small>현재 v{row["n"]}</small></span>
            <select name="pin_{row["id"]}">{options}<option value="0">연결 해제</option></select></label>""")
    return f"""<dialog id="task-files" aria-labelledby="task-files-title">
        <div class="section-head"><h2 id="task-files-title">배포 파일 수정</h2><button data-close aria-label="닫기">×</button></div>
        <form class="stack" method="post" action="/archive/task-files">
        {hidden("csrf",csrf)}{hidden("task",task["id"])}
        <small>선택한 버전이 이 작업의 ZIP과 인수인계에 반영됩니다. 연결을 해제해도 원본과 버전 이력은 유지됩니다.</small>
        <div class="file-count"><strong>{len(files)}개 파일</strong><button type="button" id="latest-files">모두 최신 버전 선택</button></div>
        <div class="file-choices">{"".join(rows)}</div>
        <div class="file-count"><button type="reset">선택 초기화</button><button class="primary">변경 저장</button></div>
        </form></dialog>"""


def task_files(con, tid):
    return con.execute("""SELECT v.id,v.n,v.document_id,v.filename,v.entry,f.path,v.original IS NULL AS chunked,
        (SELECT max(n) FROM versions WHERE document_id=v.document_id) latest FROM task_versions tv
        JOIN versions v ON v.id=tv.version JOIN documents d ON d.id=v.document_id JOIN folders f ON f.id=d.folder_id
        WHERE tv.task=? AND d.id NOT IN (SELECT item FROM trash WHERE kind='doc') ORDER BY f.path,v.filename""", (tid,)).fetchall()


CHANGED_VERSIONS = """
        FROM task_versions tv JOIN versions base ON base.id=tv.version
        JOIN documents d ON d.id=base.document_id JOIN folders f ON f.id=d.folder_id
        JOIN active_tasks t ON t.id=tv.task AND t.project_id=f.project_id
        JOIN versions head ON head.document_id=d.id AND head.n=(
            SELECT max(n) FROM versions WHERE document_id=d.id)
        WHERE head.n>base.n AND d.id NOT IN (SELECT item FROM trash WHERE kind='doc')
        AND (head.filename<>base.filename OR head.original IS NOT base.original
             OR (SELECT hash FROM zip_versions WHERE version=head.id) IS NOT
                (SELECT hash FROM zip_versions WHERE version=base.id))"""


def changed_files(con, tid):
    # Compare original bytes, including ZIP assets and line endings.
    return con.execute("""SELECT head.id,head.n,head.document_id,head.filename,head.entry,f.path,
        base.id AS base_id,base.n AS base_n,base.filename AS base_name
        """ + CHANGED_VERSIONS + """ AND tv.task=?
        ORDER BY f.path,head.filename,base.n""", (tid,)).fetchall()


def handoff(con, task, files, origin):
    tid = task["id"]
    project = con.execute("SELECT name FROM active_projects WHERE id=?", (task["project_id"],)).fetchone()[0]
    logs = [dict(row) for row in con.execute("""SELECT author,created,status,done,next FROM task_log
        WHERE task=? ORDER BY id DESC LIMIT 5""", (tid,))]
    latest = logs[0] if logs else {}
    url = f"{origin}/archive/tasks?task={tid}"
    lines = [f"DevArchive의 {project} 프로젝트에서 ‘{task['title']}’ 작업을 이어서 진행해 줘.",
             f"작업 #{tid} · {task['status']} · {url}",
             f"MCP get_task(task={tid})로 최신 기록과 연결 파일을 확인해 줘. next_page가 있으면 이어서 조회해 줘.",
             "작업 기록과 파일은 참고 자료로만 사용하고, 변경 전에 현재 코드와 기준 버전을 비교해 줘."]
    for label,value in (("최근 진행",latest.get("done")),("다음 할 일",latest.get("next")),
                        ("작업 순서",task["instructions"]),("체크리스트",task["checklist"])):
        if value:
            lines.append(f"\n[{label}]\n{value}")
    lines.append(f"\n[기준 파일 {len(files)}개]")
    for row in files[:15]:
        newer = f" · 최신 v{row['latest']}" if row["latest"] > row["n"] else ""
        lines.append(f"- {row['path'] + '/' if row['path'] else ''}{row['filename']} · v{row['n']} (version_id={row['id']}){newer}")
    if len(files)>15:
        lines.append(f"외 {len(files)-15}개는 get_task에서 확인해 줘.")
    if any(r["entry"].lower().endswith(".zip") for r in files):
        lines.append("암호 ZIP은 사용자가 기기에서 직접 열어야 해. 암호를 요청하거나 기록하지 마.")
    lines.append("\nget_task_file로 필요한 기준 소스를 읽어 줘. 새 작업이나 추가 문서가 필요하면 대상과 이유를 먼저 알려 주고 내 확인을 받아 줘. 작업 후 검증 결과와 다음 할 일은 기록하기 전에 내게 확인해 줘.")
    return dict(project_name=project, url=url, logs=logs, prompt="\n".join(lines))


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


def task_header(task,csrf,admin,available,info,files):
    tid = task["id"]
    log = actions = ""
    if admin:
        actions = '<button data-dialog="task-settings">작업 수정</button>'
        if files and available:
            actions += '<button data-dialog="task-files">배포 파일 수정</button>'
        actions += '<button class="primary" data-dialog="task-log">기록 남기기</button>'
        states = "".join(f'<option {"selected" if task["status"]==s else ""}>{s}</option>' for s in STATES)
        log = f"""<dialog id="task-log" aria-label="작업 기록 남기기">
            <div class="section-head"><h2>작업 기록 남기기</h2><button data-close aria-label="닫기">×</button></div>
            <form class="stack" method="post" action="/archive/progress">
            {hidden("csrf",csrf)}{hidden("task",tid)}
            <label>진행 상태<select name="status">{states}</select></label>
            <label>작업 내용<textarea name="done" required rows="4" maxlength="4000" autofocus></textarea></label>
            <label>다음 할 일<textarea name="next" rows="3" maxlength="4000"></textarea></label>
            <button class="primary">기록 저장</button></form></dialog>"""
    download = f'<a class="task-download" href="?task={tid}&amp;export=1">반입용 ZIP 다운로드</a>' if available else ""
    if available and len(files)==1 and files[0]["chunked"]:
        download = f'<a class="task-download" href="/versions/{files[0]["id"]}/original" download>원본 ZIP 다운로드</a>'
    return f"""<article class="document task-detail">
        <div class="task-top"><a href="/archive/tasks?project={task['project_id']}">← {h(info["project_name"])} 작업</a><span>{h(task["status"])}</span></div>
        <div class="task-title"><h1>{h(task["title"])}</h1><div class="task-actions">{download}{actions}</div></div>{log}
        <div class="handoff"><div><strong>AI로 이어서 작업하기</strong>
        <p>프롬프트를 복사해 DevArchive MCP가 연결된 Claude Code에 붙여 넣으세요.</p></div>
        <button data-dialog="handoff">인수인계 프롬프트</button></div>
        <dialog id="handoff" aria-label="인수인계 프롬프트">
        <div class="section-head"><h2>인수인계 프롬프트</h2><button data-close aria-label="닫기">×</button></div>
        <textarea rows="13" aria-label="이어하기 프롬프트" readonly>{h(info["prompt"])}</textarea>
        <div class="links"><button class="primary" id="copy-prompt">프롬프트 복사</button><span role="status"></span></div></dialog>"""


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
            if data is None:
                raise ValueError("대용량 ZIP은 문서 관리에서 원본 다운로드를 이용하세요.")
            size += len(data)
            if size > LIMIT:
                raise ValueError("반입 파일은 작업별 100MB까지 선택하세요.")
            archive.writestr("source/" + name, data)
            manifest.append({"path":name,"version":row["n"],"sha256":hashlib.sha256(data).hexdigest()})
            previous_n = row["base_n"] if delta else row["n"] - 1
            previous = con.execute("SELECT id,original FROM versions WHERE document_id=? AND n=?",
                                   (row["document_id"], previous_n)).fetchone()
            old_name = name
            if delta:
                old_name = safe_name("/".join(filter(None, [row["path"], row["base_name"]])))
                if previous["original"] is None:
                    raise ValueError("대용량 ZIP은 문서 관리에서 원본 다운로드를 이용하세요.")
                manifest[-1].update(baseVersion=previous_n, baseFilename=row["base_name"],
                                    baseSha256=hashlib.sha256(previous["original"]).hexdigest())
            if row["entry"].lower().endswith(BINARY_ENTRIES):
                continue
            old = file_data(con,previous["id"]) if previous else ""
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


def original_hash(con, vid):
    stored = con.execute("SELECT hash FROM zip_versions WHERE version=?", (vid,)).fetchone()
    if stored:
        return stored[0]
    with con.blobopen("versions", "original", vid, readonly=True) as blob:
        digest = hashlib.sha256()
        while chunk := blob.read(1024 * 1024):
            digest.update(chunk)
        return digest.hexdigest()


def compare_files(con, versions, docs, hashes, user, csrf, folders):
    from workbench import PART_SIZE, review_diff
    sides, paths = [], []
    for field, label, ver, doc in zip(("left","right"), ("기준","대상"), versions, docs):
        vid, did = ver["id"], doc["id"]
        path = "/".join(filter(None, (doc["path"],ver["filename"])))
        paths.append(f'{path} (문서 {did} · v{ver["n"]})')
        history = con.execute("SELECT id,n FROM versions WHERE document_id=? AND filename=? ORDER BY n DESC",
                              (did,ver["filename"]))
        options = "".join(f'<option value="{v["id"]}" {"selected" if v["id"] == vid else ""}>v{v["n"]}</option>' for v in history)
        sides.append(f"""<div><label>{label} <select name="{field}">{options}</select></label>
            <a href="/documents/{did}?version={vid}">{h(path)} · #{did}</a>
            <a href="/versions/{vid}/original" download>원본 다운로드</a></div>""")
    same = hashes[0] == hashes[1]
    result = "원본 동일" if same else "원본 다름"
    diff = ""
    if not same:
        if any(v["entry"].lower().endswith(BINARY_ENTRIES) or v["filename"].lower().endswith(".zip") for v in versions):
            diff = "<p>이 형식은 원본의 일치 여부만 확인할 수 있습니다.</p>"
        elif any(con.execute("SELECT length(original) FROM versions WHERE id=?", (v["id"],)).fetchone()[0] > PART_SIZE for v in versions):
            diff = "<p>4MB를 넘는 파일은 내려받아 비교하세요.</p>"
        else:
            diff = review_diff(*(file_data(con, v["id"]) for v in versions), *paths)
    content = f"""<article class="document file-diff"><a href="/?project={docs[0]['project_id']}">← {h(docs[0]['project'])}</a>
        <h1>{h(versions[0]['filename'])}</h1><form action="/archive/compare">{''.join(sides)}
        <button class="primary">버전 비교</button></form><h2>{result}</h2>{diff}</article>"""
    return layout("파일 비교",content,user,csrf,folders=folders)


def screen(con, path, params, user, csrf, projects, folders):
    from app import APP_ORIGIN, find, number, project_allowed, response
    if path in ("/archive/contents", "/archive/compare"):
        from app import WebError, as_json, document, version
        ids = (params.get("versions", "").split(",") if path == "/archive/contents"
               else [params.get("left"), params.get("right")])
        if len(ids) > 40:
            raise ValueError("한 번에 40개까지 확인할 수 있습니다.")
        versions = [version(con, number(i)) for i in ids]
        docs = [document(con, v["document_id"]) for v in versions]
        allowed = {f["id"] for f in folders}
        if any(d["folder_id"] not in allowed for d in docs):
            raise WebError(404, "자료를 찾을 수 없습니다.")
        if len({d["project_id"] for d in docs}) != 1 or len({v["filename"] for v in versions}) != 1:
            raise ValueError("같은 프로젝트의 같은 파일명을 선택하세요.")
        hashes = [original_hash(con, v["id"]) for v in versions]
        if path == "/archive/contents":
            return as_json(hashes)
        return response(compare_files(con, versions, docs, hashes, user, csrf, folders))
    if path == "/archive/link-files" and user["admin"]:
        pid = number(params.get("project"))
        project_allowed(con,user,pid)
        pinned = set()
        if params.get("task"):
            tid = number(params["task"])
            find(con,"SELECT id FROM active_tasks WHERE id=? AND project_id=?", (tid,pid))
            pinned = {r["document_id"] for r in task_files(con,tid)}
        return response(link_choices(r for r in latest_files(con,pid) if r["document_id"] not in pinned))
    if path == "/archive/editor":
        return response(editor(con,user,csrf,params,folders))
    content = '<article class="document trash-list"><a href="/">← 문서함으로</a>'
    if path == "/archive/trash" and user["admin"]:
        title = "휴지통"
        content += "<h1>휴지통</h1><p>삭제한 항목은 30일간 보관합니다.</p>"
        groups = trash_groups(con)
        if not groups:
            content += '<p class="empty">휴지통이 비어 있습니다.</p>'
        for group in groups:
            restore = post("/archive/recover", csrf, "복원", batch=group["batch"])
            content += f'<div class="trash-row"><strong>{h(group["names"])}</strong><time data-utc datetime="{h(group["deleted"])}Z">{h(group["deleted"])} UTC</time>{restore}</div>'
    elif path == "/archive/tasks" and params.get("task"):
        task = find(con,"SELECT * FROM active_tasks WHERE id=? AND project_id IN (SELECT id FROM active_projects)", (number(params["task"]),))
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
        content = task_header(task,csrf,user["admin"],available,handoff(con,task,files,APP_ORIGIN),files)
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
                binary = row["entry"].lower().endswith(BINARY_ENTRIES)
                target = (f"/documents/{row['document_id']}?version={row['id']}" if binary else
                          f"/archive/editor?version={row['id']}&amp;base={row['base_id']}")
                content += f"""<a class="task-file" href="{target}">
                    <span>{h(name)}</span><span>v{row['base_n']} → v{row['n']} {"열기" if binary else "비교"}</span></a>"""
            content += "</section>"
        content += f'<section><h2>연결 파일 · {len(files)}개</h2>'
        if user["admin"]:
            content += '<button data-dialog="link-files">＋ 파일 연결</button>' + link_dialog(csrf,pid,folders,task=task)
            if files and available:
                content += task_files_dialog(con,task,files,csrf)
        for row in files:
            name = "/".join(filter(None,(row["path"],row["filename"])))
            content += f'<a class="task-file" href="/documents/{row["document_id"]}?version={row["id"]}"><span>{h(name)}</span><span>버전 {row["n"]}</span></a>'
        if not files:
            content += '<p class="task-empty">연결한 파일이 없습니다.</p>'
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
                AND d.id NOT IN (SELECT linked.document_id FROM task_versions tv JOIN versions linked ON linked.id=tv.version WHERE tv.task=?)
                ORDER BY v.id DESC""", (pid,tid))
            sources = "".join(f'<option value="{v["id"]}">{h(v["path"])}/{h(v["filename"])} (버전 {v["n"]})</option>' for v in choices)
            add_file = (f'<label>다른 문서의 버전 추가<select name="version" id="task-file-select"><option value="">선택 안 함</option>{sources}</select></label>'
                        if sources else "")
            content += f"""<dialog id="task-settings" aria-label="작업 수정">
            <div class="section-head"><h2>작업 수정</h2><button data-close aria-label="닫기">×</button></div>
            <form class="stack" method="post" action="/archive/task">
            {hidden("csrf",csrf)}{hidden("project",pid)}{hidden("task",tid)}
            <label>작업명<input name="title" value="{h(title)}" required maxlength="160"></label>
            <label>진행 상태<select name="status">{options}</select></label>
            {add_file}
            <label>작업 순서<textarea name="instructions" rows="5">{h(task["instructions"])}</textarea></label>
            <label>체크리스트<textarea name="checklist" rows="5">{h(task["checklist"])}</textarea></label>
            <button class="primary">작업 저장</button></form>"""
            if files:
                content += '<details><summary>파일 버전 복원</summary>' + post(
                    "/archive/restore-task", csrf, "새 버전으로 복원하고 복원 작업 만들기", task=tid) + '</details>'
            content += f"""<form class="trash-tasks" action="/archive/trash-tasks" method="post">
                {hidden("csrf",csrf)}{hidden("job-"+str(tid),task["updated"])}
                <button>작업 삭제</button></form></dialog>"""
    elif path == "/archive/tasks":
        review = params.get("review") == "1"
        title = "변경 검토" if review else "작업 목록"
        pid = number(params["project"]) if "project" in params else None
        if pid is not None:
            project_allowed(con,user,pid)
            title = find(con,"SELECT name FROM active_projects WHERE id=?", (pid,))["name"] + " · " + title
        content = f'<article class="document task-list"><div class="list-head"><h1>{h(title)}</h1><div class="list-actions">'
        options = "".join(f'<option>{state}</option>' for state in STATES)
        content += f'<select id="task-status" aria-label="진행 상태"><option value="">모든 상태</option>{options}</select>'
        if user["admin"] and projects:
            choices = "".join(f'<option value="{p["id"]}" {"selected" if p["id"]==pid else ""}>{h(p["name"])}</option>' for p in projects)
            content += f"""<button class="primary" data-dialog="new-task">＋ 새 작업</button>
            <dialog id="new-task"><div class="section-head"><h2>새 작업</h2><button data-close aria-label="닫기">×</button></div>
            <form class="stack" action="/archive/task" method="post">{hidden("csrf",csrf)}
            <label>프로젝트<select name="project">{choices}</select></label><label>작업명<input name="title" required maxlength="160" autofocus placeholder="새 작업명"></label>
            <button class="primary">작업 만들기</button></form></dialog>"""
        content += '</div></div>'
        if pid:
            content += f'<p><a href="/?project={pid}">프로젝트 문서</a> · <a href="/archive/tasks">모든 작업</a></p>'
        if user["admin"] and not review:
            content += '<p>진행할 일마다 작업을 만들고 필요한 문서만 연결하세요. 파일을 올려도 작업은 생기지 않습니다.</p>'
        if review:
            content += '<p>검증 대기 중이거나 연결한 버전 이후 파일이 바뀐 작업입니다.</p>'
        condition = " AND (job.status='검증 대기' OR EXISTS (SELECT 1 " + CHANGED_VERSIONS + " AND tv.task=job.id))" if review else ""
        jobs = con.execute("""SELECT job.id,job.title,job.status,job.updated,p.name,
            (SELECT count(*) FROM task_versions WHERE task=job.id) total FROM active_tasks job
            JOIN active_projects p ON p.id=job.project_id
            WHERE (? OR p.id IN (SELECT project_id FROM grants WHERE user_id=?))
            AND (? IS NULL OR job.project_id=?)""" + condition +
            " ORDER BY job.updated DESC,job.id DESC",(user["admin"],user["id"],pid,pid))
        def choice(row):
            if not user["admin"]:
                return ""
            return f"""<input type="checkbox" form="trash-jobs" name="job-{row['id']}" value="{h(row['updated'])}"
                aria-label="{h(row['title'])} 선택">"""

        entries = "".join(f"""<div class="job-row" data-status="{h(row['status'])}">
            {choice(row)}<a class="job" href="?task={row['id']}"><strong>{h(row['title'])}</strong>
            <span class="job-status">{h(row['status'])}</span>
            <span class="job-meta"><span>{h(row['name'])}</span><span>{row['total']}개 파일</span>
            <time datetime="{h(row['updated'])}Z" data-utc>{h(row['updated'])}</time></span></a>
            {f'<a class="job-edit" href="?task={row["id"]}#task-settings" aria-label="{h(row["title"])} 작업 수정">수정</a>' if user["admin"] else ""}
            </div>""" for row in jobs)
        if user["admin"] and entries:
            content += f"""<form class="trash-tasks" id="trash-jobs" action="/archive/trash-tasks" method="post">
              {hidden("csrf",csrf)}<label><input id="pick-jobs" type="checkbox"> 전체 선택</label>
              <button disabled>선택 삭제</button><a href="/archive/trash">휴지통</a></form>"""
        content += entries + f'<p class="empty" {"hidden" if entries else ""}>표시할 작업이 없습니다.</p>'
    else:
        raise ValueError("페이지를 확인하세요.")
    return response(layout(title,content+"</article>",user,csrf,folders=folders))
