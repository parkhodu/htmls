"""Review task-scoped source updates without executing uploaded code."""
import base64
import difflib
import hashlib
import hmac
import io
import json
import re
import zipfile
from pathlib import PurePosixPath

from pages import h, hidden, layout
from storage import SOURCE_TYPES, ensure_folder, safe_name, text, upload

MAX = 4 * 1024 * 1024


def path_of(raw):
    name = safe_name(raw)
    if any(part.startswith(".") or part in {"node_modules","target","build","dist"} for part in name.split("/")):
        raise ValueError("숨김 파일과 빌드 경로는 사용할 수 없습니다.")
    return name


def patches(patch):
    lines = patch.replace("\r\n","\n").split("\n")
    if lines and not lines[-1]:
        lines.pop()
    i, result = 0, {}
    while i < len(lines):
        if lines[i].startswith(("diff --git ", "index ")):
            i += 1
            continue
        if not lines[i].startswith("--- ") or i+1 >= len(lines) or not lines[i+1].startswith("+++ "):
            raise ValueError("일반 unified diff 형식의 파일 헤더가 필요합니다.")
        left, right = [line[4:].split("\t")[0] for line in lines[i:i+2]]
        if left.startswith("a/") and right.startswith("b/"):
            left, right = left[2:], right[2:]
        name = path_of(left)
        if name != right or name in result:
            raise ValueError("기존 파일의 수정만 지원합니다. 추가·삭제·이름 변경·중복 경로를 확인하세요.")
        i += 2
        hunks = []
        while i < len(lines) and lines[i].startswith("@@ "):
            m = re.fullmatch(r"@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@.*",lines[i])
            if not m:
                raise ValueError("DIFF 줄 번호를 확인하세요.")
            start, old, target, new = [int(x if x is not None else 1) for x in m.groups()]
            i += 1
            before, after = [], []
            while len(before)<old or len(after)<new:
                if i>=len(lines) or not lines[i] or lines[i][0] not in " +-":
                    raise ValueError("DIFF 본문이 잘렸습니다.")
                op, value = lines[i][0], lines[i][1:]+"\n"
                i += 1
                if i < len(lines) and lines[i] == "\\ No newline at end of file":
                    value = value[:-1]
                    i += 1
                if op != "+":
                    before.append(value)
                if op != "-":
                    after.append(value)
            if len(before)!=old or len(after)!=new:
                raise ValueError("DIFF 줄 수가 일치하지 않습니다.")
            hunks.append((start-int(old>0), target-int(new>0), before, after))
        if not hunks:
            raise ValueError("적용할 DIFF 본문이 없습니다.")
        result[name] = hunks
    return result


def apply_patch(source, hunks):
    lines, output, cursor = source.splitlines(True), [], 0
    for pos, target, before, after in hunks:
        if pos<cursor or pos>len(lines) or lines[pos:pos+len(before)]!=before:
            raise ValueError(f"{pos+1}행의 원문이 다릅니다. 적용할 기준 파일을 확인하세요.")
        output.extend(lines[cursor:pos])
        if len(output)!=target:
            raise ValueError("DIFF 대상 줄 번호가 일치하지 않습니다.")
        output.extend(after)
        cursor = pos+len(before)
    return "".join(output+lines[cursor:])


def imported(raw, originals, tid):
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        items = z.infolist()
        if len(items)>1100 or sum(x.file_size for x in items)>MAX*4 or len(set(z.namelist()))!=len(items):
            raise ValueError("ZIP 크기 또는 중복 파일을 확인하세요.")
        manifest = json.loads(z.read("manifest.json"))
        if manifest["task"]!=tid:
            raise ValueError("다른 작업의 ZIP입니다.")
        changes = {}
        for row in manifest["files"]:
            name = path_of(row["path"])
            if name in changes or name not in originals or hashlib.sha256(originals[name]).hexdigest()!=row["sha256"]:
                raise ValueError("기준 파일이 변경됐거나 경로가 일치하지 않습니다.")
            value = z.read("source/"+name)
            if value != originals[name]:
                changes[name] = value
        if {x.filename[7:] for x in items if x.filename.startswith("source/") and not x.is_dir()} != set(originals):
            raise ValueError("반입 ZIP의 source 경로 구성을 유지하세요.")
        if len(manifest["files"])!=len(originals) or len({r["path"] for r in manifest["files"]})!=len(originals):
            raise ValueError("반입 목록과 파일이 일치하지 않습니다.")
        return changes


def decode_source(data):
    codec = "utf-16" if data.startswith((b"\xff\xfe",b"\xfe\xff")) else "utf-8-sig" if data.startswith(b"\xef\xbb\xbf") else "utf-8"
    try:
        source = data.decode(codec)
    except UnicodeDecodeError:
        source, codec = data.decode("cp949"), "cp949"
    if "\x00" in source:
        raise ValueError("텍스트 파일만 변경할 수 있습니다.")
    return source, codec


def transform(con, task, fields, raw):
    from archive import task_files
    rows = task_files(con, task["id"])
    if not rows or len(rows)!=con.execute("SELECT count(*) FROM task_versions WHERE task=?", (task["id"],)).fetchone()[0]:
        raise ValueError("작업에 파일을 연결하고 휴지통 항목을 먼저 복원하세요.")
    old, new, package, replacement = [fields.get(k,"").strip() for k in ("old","new","package","replacement")]
    if bool(old)!=bool(new) or bool(package)!=bool(replacement):
        raise ValueError("기존 값과 변경 값을 함께 입력하세요.")
    if package and not all(re.fullmatch(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*",v) for v in (package,replacement)):
        raise ValueError("패키지 이름을 확인하세요.")
    if old:
        old, new = path_of(old), path_of(new)
    originals, sources = {}, {}
    size = 0
    for row in rows:
        name = path_of("/".join(filter(None,[row["path"],row["filename"]])))
        if name in originals or PurePosixPath(name).suffix.lower() not in SOURCE_TYPES:
            raise ValueError("중복 경로 또는 압축 문서가 있습니다. 단일 소스 파일로 구성한 작업을 사용하세요.")
        size += con.execute("SELECT length(original) FROM versions WHERE id=?", (row["id"],)).fetchone()[0]
        if size>MAX:
            raise ValueError("일괄 검토는 작업당 원문 4MB 이내로 나눠 주세요.")
        originals[name] = con.execute("SELECT original FROM versions WHERE id=?", (row["id"],)).fetchone()[0]
        sources[name] = row
    incoming, hunks = {}, {}
    if raw.startswith(b"PK"):
        try:
            incoming = imported(raw, originals, task["id"])
        except (zipfile.BadZipFile, KeyError, TypeError, AttributeError, RuntimeError, OSError, NotImplementedError) as exc:
            raise ValueError("원래 manifest.json과 source 폴더가 포함된 ZIP인지 확인하세요.") from exc
    elif raw:
        for path, edits in patches(text(raw)).items():
            candidates = [path] if path in sources else [n for n in sources if n.endswith("/"+path)]
            if len(candidates)!=1 or candidates[0] in hunks:
                raise ValueError(f"작업 안에서 경로를 하나로 특정할 수 없습니다. {path}")
            hunks[candidates[0]] = edits
    results, seen, total = [], set(), 0
    for name, row in sources.items():
        before, codec = decode_source(originals[name])
        after = before.replace("\r\n","\n")
        if name in incoming:
            after, codec = decode_source(incoming[name])
            if after.replace("\r\n","\n")==before.replace("\r\n","\n") and not old and not package:
                raise ValueError("줄바꿈 또는 인코딩만 다른 파일은 새 버전 올리기를 사용하세요.")
        if name in hunks:
            try:
                after = apply_patch(after,hunks[name])
            except ValueError as error:
                raise ValueError(f"{name} · {error}") from error
        if name not in incoming and "\r\n" in before:
            after = after.replace("\n","\r\n")
        target = name
        if old:
            if name.startswith(old+"/"):
                target = new + name[len(old):]
            if after.count(old)*len(new)>MAX:
                raise ValueError("치환 결과가 너무 큽니다.")
            after = after.replace(old,new)
        if package:
            if after.count(package)*len(replacement)>MAX:
                raise ValueError("치환 결과가 너무 큽니다.")
            after = re.sub(r"(?<![\w.])"+re.escape(package)+r"(?!\w)", lambda _: replacement,after)
        target = path_of(target)
        if target.casefold() in seen:
            raise ValueError("변경한 파일 경로가 중복됩니다.")
        seen.add(target.casefold())
        data = originals[name] if after == before and name not in incoming else after.encode(codec)
        total += len(data)
        if total>MAX:
            raise ValueError("변경 결과 합계가 4MB를 초과합니다.")
        if after!=before or target!=name or name in incoming:
            results.append((row,name,target,before,after,data))
    if not results:
        raise ValueError("변경할 내용이 없습니다.")
    return results


def panel(tid,csrf):
    return f"""<details class="batch"><summary>DIFF 적용 · 일괄 변경 · 수정본 가져오기</summary>
    <form class="stack" method="post" action="/archive/review" enctype="multipart/form-data">
    {hidden("csrf",csrf)}{hidden("task",tid)}
    <p>연결한 소스 버전을 기준으로 비교합니다. 파일과 경로 변경을 함께 지정할 수 있습니다.</p>
    <label>패치 또는 수정한 반입 ZIP (선택)<input name="bundle" type="file" accept=".diff,.patch,.zip"></label>
    <div class="split"><label>기존 경로<input name="old" maxlength="300" placeholder="src/main"></label>
    <label>변경 경로<input name="new" maxlength="300" placeholder="app/src"></label></div>
    <div class="split"><label>기존 패키지<input name="package" maxlength="160" placeholder="com.example"></label>
    <label>변경 패키지<input name="replacement" maxlength="160" placeholder="org.example"></label></div>
    <p>경로는 폴더 접두어와 본문에서, 패키지는 본문 전체에서 치환합니다. 경로가 달라진 파일은 원본을 유지하고 새 문서로 만듭니다.</p>
    <button>변경 미리보기</button></form></details>"""


def review_diff(base, change, name, label):
    lines = difflib.unified_diff(base.splitlines(True),change.splitlines(True),name,label,n=3)
    diff = "".join(f'<span class="{"added" if line.startswith("+") else "removed" if line.startswith("-") else "context"}">{h(line.rstrip(chr(10)))}</span>\n' for line in lines)
    return f'<pre class="source">{diff or "본문 차이 없음"}</pre>'


def review_head(con, row):
    return con.execute("""SELECT id,n,filename,length(original) size FROM versions
        WHERE document_id=? ORDER BY n DESC LIMIT 1""", (row["document_id"],)).fetchone()


def resolution_token(signature, base, head):
    from app import signed
    return signed(f"resolve:{signature}:{base}:{head}")


def review(con, fields, files, user, csrf, folders):
    from app import find, go, number, response, signed
    tid = number(fields.get("task"))
    commit = "signature" in fields
    if commit:
        con.execute("BEGIN IMMEDIATE")
    else:
        con.execute("BEGIN")
    task = find(con,"SELECT * FROM tasks WHERE id=?",(tid,))
    args = {k:fields.get(k,"") for k in ("old","new","package","replacement")}
    raw = base64.b64decode(fields.get("payload",""),validate=True) if commit else files.get("bundle",[("",b"")])[0][1]
    if len(raw)>MAX or any(len(v)>300 for v in args.values()):
        raise ValueError("입력 파일은 최대 4MB입니다.")
    results = transform(con,task,args,raw)
    from archive import task_files
    pins = [(r["id"],r["path"]) for r in task_files(con,tid)]
    heads = [(r["id"],name,target,hashlib.sha256(data).hexdigest()) for r,name,target,_,_,data in results]
    signature = signed(json.dumps(["review",user["id"],tid,pins,heads]))
    if commit:
        if not hmac.compare_digest(signature.encode(),fields["signature"].encode()):
            raise ValueError("검토한 파일이 변경됐습니다. 다시 확인하세요.")
        return go(store_changes(con, task, results, fields, user))
    payload = base64.b64encode(raw).decode()
    inputs = "".join(hidden(k,v) for k,v in {**args,"task":tid,"csrf":csrf,"payload":payload,"signature":signature}.items())
    blocks = []
    conflicts = 0
    budget = MAX
    for r,name,target,before,after,data in results:
        head = review_head(con,r)
        base = r["id"]
        diff = review_diff(before,after,name,target)
        if head["id"] == base:
            blocks.append(f"""<section class="review-item"><label><input type="checkbox" name="pick_{base}" value="1">
            {h(name)} · v{r['n']}</label><p>→ {h(target)}</p>{diff}</section>""")
            continue
        conflicts += 1
        server = f"서버 최신본 v{head['n']}"
        resolution = "파일명이나 형식이 변경됐거나 비교 용량을 초과했습니다. 최신본을 다시 연결해 검토하세요."
        if head["filename"] == r["filename"] and head["size"] <= budget:
            raw_head = con.execute("SELECT original FROM versions WHERE id=?", (head["id"],)).fetchone()[0]
            budget -= len(raw_head)
            try:
                current, _ = decode_source(raw_head)
            except ValueError:
                current = None
            if current is not None:
                proof = resolution_token(signature, base, head["id"])
                identical = raw_head == data and target == name
                option = "" if identical else '<option value="incoming">수정본을 새 버전으로 저장</option>'
                if target != name:
                    option = '<option value="incoming">수정본을 변경 경로에 복사</option>'
                resolution = f"""{hidden(f"reviewed_{base}",proof)}
                <label>이 파일 처리<select name="pick_{base}">
                <option value="">건너뛰기 · 기준본 유지</option>
                <option value="server">{server} 연결{" · 수정본과 동일" if identical else ""}</option>{option}
                </select></label>
                <details><summary>기준본 v{r['n']} 보기</summary><pre class="source">{h(before)}</pre></details>
                <details open><summary>기준본 → {server}</summary>{review_diff(before,current,name,server)}</details>"""
        blocks.append(f"""<section class="review-item conflict"><h2>{h(name)}</h2>
        <p>충돌 · 기준본 v{r['n']} / {server} · {h(head['filename'])}</p>{resolution}
        <details open><summary>기준본 → 수정본 · {h(target)}</summary>{diff}</details></section>""")
    warning = f'<p role="status">충돌 {conflicts}건 · 전체 선택에서 제외됩니다. 파일별로 처리 방법을 선택하세요.</p>' if conflicts else ""
    toggle = '<button type="button" id="toggle-picks" hidden>전체 선택</button>' if conflicts < len(results) else ""
    body = f"""<article class="document"><a href="/archive/tasks?task={tid}">작업으로 돌아가기</a>
    <h1>변경 검토 · {len(results)}개 파일</h1><form method="post" action="/archive/review" class="stack">
    {inputs}{warning}{toggle}{''.join(blocks)}
    <label>작업 메모<input name="done" maxlength="500"></label><button class="primary">선택한 파일로 후속 작업 만들기</button></form></article>"""
    return response(layout("변경 검토",body,user,csrf,folders=folders))


def store_changes(con, task, results, fields, user):
    from archive import task_files
    from app import document
    pid = task["project_id"]
    chosen = {}
    for row,name,target,before,after,data in results:
        base = row["id"]
        choice = fields.get(f"pick_{base}")
        if not choice:
            continue
        doc = document(con,row["document_id"])
        head = review_head(con,row)
        if doc["project_id"] != pid:
            raise ValueError("프로젝트가 변경됐습니다.")
        if head["id"] != base:
            proof = resolution_token(fields["signature"], base, head["id"])
            if choice not in ("server","incoming") or not hmac.compare_digest(
                    proof.encode(), fields.get(f"reviewed_{base}","").encode()):
                raise ValueError(f"{name}의 최신 버전이 변경됐습니다. 다시 검토하세요.")
            if choice == "server" or (name == target and con.execute(
                    "SELECT original=? FROM versions WHERE id=?", (data, head["id"])).fetchone()[0]):
                chosen[base] = head["id"]
                continue
        elif choice != "1":
            raise ValueError("검토한 파일을 다시 확인하세요.")
        dest = PurePosixPath(target)
        fid = doc["folder_id"]
        if name!=target:
            directory = dest.parent.as_posix() if len(dest.parts)>1 else ""
            fid = ensure_folder(con,pid,directory) if directory else con.execute(
                "SELECT id FROM folders WHERE project_id=? AND path=''", (pid,)).fetchone()[0]
            if con.execute("""SELECT 1 FROM documents d JOIN versions v ON v.document_id=d.id
                WHERE d.folder_id=? AND lower(v.filename)=lower(?)""",(fid,dest.name)).fetchone():
                raise ValueError(f"대상 파일이 이미 있습니다. {target}")
        folder = con.execute("SELECT * FROM folders WHERE id=?", (fid,)).fetchone()
        extras = [(a[0][12:],a[1]) for a in con.execute(
            "SELECT name,data FROM assets WHERE version_id=? AND name LIKE 'attachments/%'",(row["id"],))]
        _, vid = upload(con,folder,dest.name,data,extras,{"done":fields.get("done","") or "일괄 변경"},
                        user["name"],doc["id"] if name==target else None)
        chosen[row["id"]] = vid
    if not chosen:
        raise ValueError("저장할 파일을 하나 이상 선택하세요.")
    new = con.execute("INSERT INTO tasks(project_id,title,status,instructions,checklist) VALUES(?,?,?,?,?)",
        (pid,task["title"][:145]+" 수정본","준비",task["instructions"],task["checklist"])).lastrowid
    con.executemany("INSERT INTO task_versions VALUES(?,?)",
                    [(new,chosen.get(r["id"],r["id"])) for r in task_files(con,task["id"])])
    con.execute("INSERT INTO task_log(task,author,status,done,next) VALUES(?,?,?,?,?)",
        (new,user["name"],"준비",f"작업 {task['id']}에서 {len(chosen)}개 변경 · "+fields.get("done","")[:500],"변경 파일 검증"))
    return f"/archive/tasks?task={new}"


def photo_panel(con,vid,csrf):
    images = con.execute("SELECT id,sha256,created FROM captures WHERE version_id=? ORDER BY id DESC", (vid,))
    links = "".join(f"""<details><summary>{h(r['created'])} UTC · {r['sha256'][:12]}</summary>
        <img loading="lazy" src="/archive/photo?id={r['id']}" alt="저장한 작업 캡처">
        <p>SHA-256 {r['sha256']}</p>
        <button type="button" data-read="{r['id']}">다시 인식</button>
        <button type="button" data-remove="{r['id']}">사진 삭제</button></details>""" for r in images)
    return f"""<details class="batch"><summary>사진 · 캡처에서 소스 읽기</summary>
        <form id="photo-form" class="stack" method="post" action="/archive/capture">
        {hidden("csrf",csrf)}{hidden("version",vid)}
        <p>공유가 허용된 자료만 선택하세요. 인식은 NAS에서 처리하며 사진 저장은 별도입니다.</p>
        <label>사진 선택<input type="file" accept="image/png,image/jpeg,image/webp" id="photo-file"></label>
        <label>카메라 촬영<input type="file" accept="image/*" capture="environment" id="photo-camera"></label>
        <canvas id="photo-preview" hidden></canvas>
        <div class="links"><button type="button" data-op="recognize">글자 인식</button>
        <button type="button" data-op="save">이 버전에 사진 저장</button></div>
        {links}<output aria-live="polite"></output>
        <label>인식 결과 · 검토 후 삽입<textarea id="transcript" rows="7" spellcheck="false"></textarea></label>
        <button type="button" id="insert-text">편집기 선택 영역에 삽입</button>
        </form></details>"""


def capture(con,fields,files):
    import struct
    import subprocess
    from app import as_json, document, find, number, version
    vid = number(fields.get("version"))
    document(con,version(con,vid)["document_id"])
    action = fields.get("op")
    if fields.get("photo"):
        row = find(con,"SELECT * FROM captures WHERE version_id=? AND id=?",(vid,number(fields["photo"])))
        if action=="remove":
            con.execute("DELETE FROM captures WHERE id=?", (row["id"],))
            return as_json({"message":"사진을 삭제했습니다."})
        image = row["image"]
    else:
        image = files.get("image",[("",b"")])[0][1]
    if len(image)<33 or len(image)>12*1024*1024 or not image.startswith(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"):
        return as_json({"message":"12MB 이하 PNG 이미지를 선택하세요."},400)
    width,height = struct.unpack(">II",image[16:24])
    if not (0<width<=3200 and 0<height<=3200):
        return as_json({"message":"사진 해상도를 확인하세요."},400)
    if action=="save":
        digest = hashlib.sha256(image).hexdigest()
        con.execute("INSERT OR IGNORE INTO captures(version_id,sha256,image) VALUES(?,?,?)",(vid,digest,image))
        return as_json({"message":"사진을 저장했습니다. 다시 열면 표시됩니다. SHA-256 "+digest})
    if action!="recognize":
        raise ValueError("사진 작업을 확인하세요.")
    try:
        result = subprocess.run(["tesseract","stdin","stdout","-l","eng+kor","--psm","6",
                                 "-c","preserve_interword_spaces=1"],input=image,capture_output=True,timeout=30)
    except (OSError,subprocess.TimeoutExpired):
        return as_json({"message":"인식 엔진을 사용할 수 없거나 시간이 초과됐습니다."},503)
    content = result.stdout.decode("utf8",errors="replace").strip()
    if result.returncode or not content:
        return as_json({"message":"인식된 글자가 없습니다. 선명한 사진을 선택하세요."},422)
    return as_json({"message":"기호와 들여쓰기를 확인하세요.","text":content})
