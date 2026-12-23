"""Review task-scoped source updates without executing uploaded code."""
import base64
import codecs
import difflib
import hashlib
import hmac
import io
import json
import re
import zipfile
from pathlib import PurePosixPath
from typing import NamedTuple

from pages import h, hidden, layout
from storage import SOURCE_TYPES, safe_name, text, upload

LIMIT = 24 * 1024 * 1024
PART_SIZE = 4 * 1024 * 1024


def path_of(raw):
    name = safe_name(raw)
    if any(part.startswith(".") or part in {"node_modules","target","build","dist"} for part in name.split("/")):
        raise ValueError("숨김 파일과 빌드 경로는 사용할 수 없습니다.")
    return name


def patch_path(value):
    if value.startswith('"') and value.endswith('"'):
        # Git quotes UTF-8 path bytes as octal escapes by default.
        return codecs.escape_decode(value[1:-1].encode())[0].decode()
    return value


class Patch(NamedTuple):
    source: str
    target: str
    hunks: list


def empty_patch(header, mode, index):
    # Git omits both file headers and hunks for empty blobs.
    match = re.fullmatch(r"index ([0-9a-f]{4,64})\.\.([0-9a-f]{4,64})",index)
    if not match:
        return None
    added = mode.startswith("new file mode ")
    zero, blob = match.groups() if added else match.groups()[::-1]
    if zero.strip("0") or not any(hashlib.new(algo,b"blob 0\x00").hexdigest().startswith(blob)
                              for algo in ("sha1","sha256")):
        return None
    paths = re.fullmatch(r'diff --git (a/.+) (b/.+)',header) or re.fullmatch(r'diff --git (".+") (".+")',header)
    if not paths:
        return None
    left,right = map(patch_path, paths.groups())
    if not left.startswith("a/") or right != "b/" + left[2:]:
        return None
    name = path_of(left[2:])
    return ("",name) if added else (name,"")


def patches(patch):
    if patch.count("\n") > 500000:
        raise ValueError("패치를 50만 행 이내로 나눠 주세요.")
    lines = patch.replace("\r\n","\n").split("\n")
    if lines and not lines[-1]:
        lines.pop()
    i, result = 0, {}
    while i < len(lines):
        rename = empty = None
        if lines[i].startswith("diff --git "):
            if i+2<len(lines) and lines[i+1].startswith(("new file mode 100","deleted file mode 100")):
                empty = empty_patch(*lines[i:i+3])
            i += 1
            while i < len(lines) and lines[i].startswith(("index ", "new file mode 100", "deleted file mode 100", "similarity index ")):
                i += 1
            if i+1 < len(lines) and lines[i].startswith("rename from ") and lines[i+1].startswith("rename to "):
                rename = (path_of(patch_path(lines[i][12:])), path_of(patch_path(lines[i+1][10:])))
                i += 2
                if i < len(lines) and lines[i].startswith("index "):
                    i += 1
        if i+1 < len(lines) and lines[i].startswith("--- ") and lines[i+1].startswith("+++ "):
            left, right = [patch_path(line[4:].split("\t")[0]) for line in lines[i:i+2]]
            if (left.startswith("a/") or left == "/dev/null") and (right.startswith("b/") or right == "/dev/null"):
                left, right = left.removeprefix("a/"), right.removeprefix("b/")
            left, right = ["" if path == "/dev/null" else path_of(path) for path in (left,right)]
            if rename and rename != (left,right):
                raise ValueError("이름 변경 경로가 DIFF와 다릅니다.")
            i += 2
        elif rename or empty:
            left, right = rename or empty
        else:
            raise ValueError("일반 unified diff 형식의 파일 헤더가 필요합니다.")
        name = left or right
        if not name or name in result:
            raise ValueError("DIFF 경로가 없거나 중복됩니다.")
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
        if not hunks and not (rename or empty):
            raise ValueError("적용할 DIFF 본문이 없습니다.")
        result[name] = Patch(left,right,hunks)
    return result


def apply_patch(source, patch):
    lines, output, cursor = source.splitlines(True), [], 0
    for pos, target, before, after in patch.hunks:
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
        if (len(items)>1100 or sum(x.file_size for x in items)>LIMIT*3 or len(set(z.namelist()))!=len(items)
                or sum(x.file_size for x in items if x.filename.startswith("source/"))>LIMIT):
            raise ValueError("ZIP 크기 또는 중복 파일을 확인하세요.")
        manifest = json.loads(z.read("manifest.json"))
        if manifest["task"]!=tid:
            raise ValueError("다른 작업의 ZIP입니다.")
        changes = {}
        if len(manifest["files"])!=len(originals) or len({r["path"] for r in manifest["files"]})!=len(originals):
            raise ValueError("반입 목록과 파일이 일치하지 않습니다.")
        for row in manifest["files"]:
            name = path_of(row["path"])
            if name in changes or name not in originals or hashlib.sha256(originals[name]).hexdigest()!=row["sha256"]:
                raise ValueError("기준 파일이 변경됐거나 경로가 일치하지 않습니다.")
            value = z.read("source/"+name)
            if value != originals[name]:
                changes[name] = value
        if {x.filename[7:] for x in items if x.filename.startswith("source/") and not x.is_dir()} != set(originals):
            raise ValueError("반입 ZIP의 source 경로 구성을 유지하세요.")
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


# Skip comments, strings, chars and text blocks before matching declarations.
JAVA_LITERAL = (r'//[^\r\n]*|/\*.*?(?:\*/|\Z)|"""(?:\\.|[^"\\]|"(?!""))*?(?:"""|\Z)|'
                r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'')


def java_packages(source, package, replacement):
    code = re.sub(JAVA_LITERAL,lambda m: " "*len(m[0]),source,flags=re.S)
    decl = r"(?<![\w$])(?:package|import(?:\s+static)?)\s+(" + re.escape(package) + r")(?=[.\s;])"
    chunks, start = [], 0
    for match in re.finditer(decl,code):
        chunks.extend((source[start:match.start(1)],replacement))
        start = match.end(1)
    chunks.append(source[start:])
    return "".join(chunks)


def transform(con, task, fields, raw):
    from archive import task_files
    rows = task_files(con, task["id"])
    if len(rows)!=con.execute("SELECT count(*) FROM task_versions WHERE task=?", (task["id"],)).fetchone()[0]:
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
        if size>LIMIT:
            raise ValueError("일괄 검토는 작업당 원문 24MB 이내로 나눠 주세요.")
        originals[name] = con.execute("SELECT original FROM versions WHERE id=?", (row["id"],)).fetchone()[0]
        sources[name] = row
    incoming, edits = {}, {}
    if raw.startswith(b"PK"):
        try:
            incoming = imported(raw, originals, task["id"])
        except (zipfile.BadZipFile, KeyError, TypeError, AttributeError, RuntimeError, OSError, NotImplementedError) as exc:
            raise ValueError("원래 manifest.json과 source 폴더가 포함된 ZIP인지 확인하세요.") from exc
    elif raw:
        added = 0
        for path, patch in patches(text(raw)).items():
            if not patch.source:
                if added >= 500:
                    raise ValueError("한 번에 500개까지 추가할 수 있습니다.")
                if path in sources:
                    raise ValueError(f"추가할 파일이 이미 있습니다. {path}")
                sources[path] = {"id":f"add_{added}", "n":0}
                originals[path] = b""
                added += 1
                name = path
            else:
                candidates = [path] if path in sources else [n for n in sources if n.endswith("/"+path)]
                if len(candidates)!=1 or candidates[0] in edits:
                    raise ValueError(f"작업 안에서 경로를 하나로 특정할 수 없습니다. {path}")
                name = candidates[0]
            edits[name] = patch
    java_only = fields.get("java_only") == "1"
    results, seen, total = [], set(), 0
    for name, row in sources.items():
        before, codec = decode_source(originals[name])
        after = before.replace("\r\n","\n")
        if name in incoming:
            after, codec = decode_source(incoming[name])
            if after.replace("\r\n","\n")==before.replace("\r\n","\n") and not old and not package:
                raise ValueError("줄바꿈 또는 인코딩만 다른 파일은 새 버전 올리기를 사용하세요.")
        patch = edits.get(name)
        target = name
        if patch:
            try:
                if patch.hunks:
                    after = apply_patch(after,patch)
                prefix = name.removesuffix(patch.source) if patch.source else ""
                target = prefix + patch.target if patch.target else ""
                if not target and after:
                    raise ValueError("삭제 패치가 원문 전체와 일치하지 않습니다.")
            except ValueError as error:
                raise ValueError(f"{name} · {error}") from error
        if name not in incoming:
            if not patch or not patch.hunks:
                after = before
            elif "\r\n" in before:
                after = after.replace("\n","\r\n")
        if old:
            if target.startswith(old+"/"):
                target = new + target[len(old):]
            if after.count(old)*len(new)>LIMIT:
                raise ValueError("치환 결과가 너무 큽니다.")
            after = after.replace(old,new)
        if package and (not java_only or target.lower().endswith(".java")):
            if after.count(package)*len(replacement)>LIMIT:
                raise ValueError("치환 결과가 너무 큽니다.")
            if java_only:
                after = java_packages(after,package,replacement)
            else:
                after = re.sub(r"(?<![\w.])"+re.escape(package)+r"(?!\w)", lambda _: replacement,after)
        if target:
            target = path_of(target)
            if target.casefold() in seen or PurePosixPath(target).suffix.lower() not in SOURCE_TYPES:
                raise ValueError("변경한 파일 경로가 중복되거나 지원하지 않는 형식입니다.")
            seen.add(target.casefold())
        data = originals[name] if after == before and name not in incoming else after.encode(codec)
        total += len(data)
        if total>LIMIT:
            raise ValueError("변경 결과 합계가 24MB를 초과합니다.")
        if patch and not patch.source:
            name = ""
        if after!=before or target!=name or name in incoming:
            results.append((row,name,target,before,after,data))
    if not results:
        raise ValueError("변경할 내용이 없습니다.")
    return results


def panel(tid, csrf, count):
    hint = (f"기준 파일 {count}개와 비교합니다. 파일을 선택하거나 아래 변경 규칙을 켜세요."
            if count else "기준 파일이 없어 새 파일을 추가하는 패치만 적용할 수 있습니다. 기존 파일을 수정하려면 위에서 파일을 연결하세요.")
    accept = 'accept=".diff,.patch,.zip"' if count else 'required accept=".diff,.patch"'
    return f"""<details class="batch"><summary>DIFF 적용 · 일괄 변경 · 수정본 가져오기</summary>
    <form class="stack" id="batch-edit" method="post" action="/archive/review" enctype="multipart/form-data">
    {hidden("csrf",csrf)}{hidden("task",tid)}
    <p>{hint}</p>
    <div class="bundle-field"><label>{"패치 또는 수정한 반입 ZIP" if count else "새 파일 추가 패치"} · 최대 {LIMIT//1024**2}MB
      <input type="file" name="bundle" {accept} data-limit="{LIMIT}"></label>
      <button type="button" id="clear-bundle" hidden>선택 해제</button></div>
    <div class="batch-rules">
      <label class="check-line"><input type="checkbox" aria-controls="path-rule">경로 일괄 변경</label>
      <fieldset id="path-rule" disabled hidden>
        <legend class="visually-hidden">경로 일괄 변경</legend>
        <div class="rule-pair"><label>기존 경로<input name="old" required maxlength="300" placeholder="src/main"></label>
        <label>변경 경로<input name="new" required maxlength="300" placeholder="app/src"></label></div>
        <p>본문의 경로와 해당 경로로 시작하는 폴더를 함께 바꿉니다.</p>
      </fieldset>
      <label class="check-line"><input type="checkbox" aria-controls="package-rule">패키지 일괄 변경</label>
      <fieldset id="package-rule" disabled hidden>
        <legend class="visually-hidden">패키지 일괄 변경</legend>
        <div class="rule-pair"><label>기존 패키지<input name="package" required maxlength="300" placeholder="com.example"></label>
        <label>변경 패키지<input name="replacement" required maxlength="300" placeholder="org.example"></label></div>
        <label class="check-line"><input type="checkbox" name="java_only" value="1">Java의 package·import 선언만 변경</label>
        <p>선택하지 않으면 모든 파일의 본문에서 바꿉니다.</p>
      </fieldset>
    </div>
    <div class="batch-submit"><p>새 경로는 프로젝트 기준입니다. 삭제와 이름 변경은 후속 작업에만 반영됩니다.</p>
    <button class="primary">변경 미리보기</button></div>
    </form></details>"""


def review_diff(base, change, name, label):
    if base == change:
        return '<p>본문 차이 없음</p>'
    if max(base.count("\n"),change.count("\n")) > 50000 or max(len(base),len(change)) > PART_SIZE:
        return "".join(f'<details><summary>{label} · {start+1}~{min(start+PART_SIZE,len(value))}자</summary>'
                       f'<pre class="source">{h(value[start:start+PART_SIZE])}</pre></details>'
                       for label,value in (("기준본",base),("변경본",change)) for start in range(0,len(value),PART_SIZE))
    lines = difflib.unified_diff(base.splitlines(True),change.splitlines(True),name,label,n=3)
    diff = "".join(f'<span class="{"added" if line.startswith("+") else "removed" if line.startswith("-") else "context"}">{h(line.rstrip(chr(10)))}</span>\n' for line in lines)
    return f'<pre class="source">{diff}</pre>'


def review_head(con, row):
    return con.execute("""SELECT id,n,filename,length(original) size FROM versions
        WHERE document_id=? ORDER BY n DESC LIMIT 1""", (row["document_id"],)).fetchone()


def resolution_token(signature, base, head):
    from app import signed
    return signed(f"resolve:{signature}:{base}:{head}")


def review(con, fields, files, user, csrf, folders):
    from app import find, go, number, response, signed
    tid = number(fields.get("task"))
    reviewed = "signature" in fields
    commit = reviewed and "part" not in fields
    con.execute("BEGIN IMMEDIATE" if commit else "BEGIN")
    task = find(con,"SELECT * FROM active_tasks WHERE id=? AND project_id IN (SELECT id FROM active_projects)",(tid,))
    args = {k:fields.get(k,"") for k in ("old","new","package","replacement","java_only")}
    raw = base64.b64decode(fields.get("payload",""),validate=True) if reviewed else files.get("bundle",[("",b"")])[0][1]
    if len(raw)>LIMIT or any(len(v)>300 for v in args.values()):
        raise ValueError("입력 파일은 최대 24MB입니다.")
    results = transform(con,task,args,raw)
    from archive import task_files
    pins = [(r["id"],r["path"]) for r in task_files(con,tid)]
    heads = [(r["id"],name,target,hashlib.sha256(data).hexdigest()) for r,name,target,_,_,data in results]
    signature = signed(json.dumps(["review",user["id"],tid,args,pins,heads]))
    if reviewed and not hmac.compare_digest(signature.encode(),fields["signature"].encode()):
        raise ValueError("검토한 파일이 변경됐습니다. 다시 확인하세요.")
    if commit:
        return go(store_changes(con, task, results, fields, user))
    parts, size = [[]], 0
    for item in results:
        _,_,_,before,_,data = item
        weight = max(len(before.encode()),len(data))
        if parts[-1] and (size + weight > PART_SIZE or len(parts[-1]) >= 50):
            parts.append([])
            size = 0
        parts[-1].append(item)
        size += weight
    part = number(fields.get("part",1))
    if not 1 <= part <= len(parts):
        raise ValueError("검토할 묶음을 확인하세요.")
    payload = base64.b64encode(raw).decode()
    inputs = "".join(hidden(k,v) for k,v in {**args,"task":tid,"csrf":csrf,"payload":payload,"signature":signature}.items())
    nav = ""
    other = 0
    if len(parts)>1:
        for group in parts:
            if group is parts[part-1]:
                continue
            for row,*_ in group:
                base = row["id"]
                if fields.get(f"pick_{base}"):
                    other += 1
                    for key in (f"pick_{base}",f"reviewed_{base}"):
                        if key in fields:
                            inputs += hidden(key,fields[key])
        nav = f'<p>묶음 {part} / {len(parts)} · 다른 묶음에서 {other}개 선택</p><div class="links">'
        if part>1:
            nav += f'<button name="part" value="{part-1}">이전 묶음</button>'
        if part<len(parts):
            nav += f'<button name="part" value="{part+1}">다음 묶음</button>'
        nav += "</div>"
    blocks = []
    conflicts = 0
    budget = PART_SIZE
    for r,name,target,before,after,data in parts[part-1]:
        head = review_head(con,r) if name else None
        base = r["id"]
        choice = fields.get(f"pick_{base}","")
        kind = "추가" if not name else "삭제" if not target else "이름 변경" if name != target else "수정"
        label = f"{kind} · {h(name or target)}" + (f" · v{r['n']}" if name else "")
        diff = review_diff(before,after,name or "/dev/null",target or "/dev/null")
        if not head or head["id"] == base:
            checked = " checked" if choice == "1" else ""
            detail = "후속 작업에서 제외 · 원본 유지" if not target else "→ " + h(target) if name and target != name else ""
            blocks.append(f"""<section class="review-item"><label><input type="checkbox" name="pick_{base}" value="1"{checked}>
            {label}</label><p>{detail}</p>{diff}</section>""")
            continue
        conflicts += 1
        proof = resolution_token(signature, base, head["id"])
        if choice and fields.get(f"reviewed_{base}") != proof:
            raise ValueError("서버 최신본이 변경됐습니다. 다시 검토하세요.")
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
                identical = raw_head == data and target == name
                option = ""
                if target and not identical:
                    action = "수정본을 새 버전으로 저장" if target == name else "수정본을 변경 경로에 복사"
                    option = f'<option value="incoming"{" selected" if choice == "incoming" else ""}>{action}</option>'
                resolution = f"""{hidden(f"reviewed_{base}",proof)}
                <label>이 파일 처리<select name="pick_{base}">
                <option value="">건너뛰기 · 기준본 유지</option>
                <option value="server"{" selected" if choice == "server" else ""}>{server} 연결{" · 수정본과 동일" if identical else ""}</option>{option}
                </select></label>
                <details><summary>기준본 v{r['n']} 보기</summary><pre class="source">{h(before)}</pre></details>
                <details open><summary>기준본 → {server}</summary>{review_diff(before,current,name,server)}</details>"""
        blocks.append(f"""<section class="review-item conflict"><h2>{label}</h2>
        <p>충돌 · 기준본 v{r['n']} / {server} · {h(head['filename'])}</p>{resolution}
        <details open><summary>기준본 → 수정본 · {h(target)}</summary>{diff}</details></section>""")
    warning = f'<p role="status">충돌 {conflicts}건 · 전체 선택에서 제외됩니다. 파일별로 처리 방법을 선택하세요.</p>' if conflicts else ""
    toggle = '<button type="button" id="toggle-picks" hidden>전체 선택</button>' if conflicts < len(parts[part-1]) else ""
    scope = ""
    if args["package"]:
        scope = "Java package·import 선언만" if args["java_only"] == "1" else "모든 파일의 본문 전체"
        scope = f'<p>패키지 치환 범위 · {scope} · {h(args["package"])} → {h(args["replacement"])}</p>'
    body = f"""<article class="document review-page"><a href="/archive/tasks?task={tid}">← 작업으로 돌아가기</a>
    <h1>변경 검토 · {len(results)}개 파일</h1><form method="post" action="/archive/review" class="stack" id="review-form" enctype="multipart/form-data">
    {inputs}{scope}{nav}{warning}
    <div class="review-bar">{toggle}<output id="picked-count" data-other="{other}" aria-live="polite"></output>
    <button class="primary">후속 작업 만들기</button></div>
    <label>작업 메모 (선택)<input name="done" maxlength="500" value="{h(fields.get("done",""))}"></label>
    {''.join(blocks)}</form></article>"""
    return response(layout("변경 검토",body,user,csrf,folders=folders))


def store_changes(con, task, results, fields, user):
    from archive import task_files
    from app import create_folder, document
    pid = task["project_id"]
    destinations = [target for row,name,target,*_ in results if target and target != name
                    and fields.get(f"pick_{row['id']}") in ("1","incoming")]
    if destinations:
        paths = {"/".join(filter(None,r)).casefold() for r in con.execute("""
            SELECT f.path,v.filename FROM folders f JOIN documents d ON d.folder_id=f.id
            JOIN versions v ON v.document_id=d.id WHERE f.project_id=?""",(pid,))}
        folders = {r[0].casefold() for r in con.execute("SELECT path FROM folders WHERE project_id=?",(pid,))}
        for target in destinations:
            parents = {str(parent) for parent in PurePosixPath(target.casefold()).parents}
            if target.casefold() in paths or target.casefold() in folders or parents & paths:
                raise ValueError(f"대상 경로가 기존 파일 또는 폴더와 충돌합니다. {target}")
            paths.add(target.casefold())
            folders.update(parents)
    chosen = {}
    for row,name,target,before,after,data in results:
        base = row["id"]
        choice = fields.get(f"pick_{base}")
        if not choice:
            continue
        doc = document(con,row["document_id"]) if name else None
        head = review_head(con,row) if name else None
        if doc and doc["project_id"] != pid:
            raise ValueError("프로젝트가 변경됐습니다.")
        if head and head["id"] != base:
            proof = resolution_token(fields["signature"], base, head["id"])
            if choice not in ("server","incoming") or (not target and choice != "server") or not hmac.compare_digest(
                    proof.encode(), fields.get(f"reviewed_{base}","").encode()):
                raise ValueError(f"{name}의 최신 버전이 변경됐습니다. 다시 검토하세요.")
            if choice == "server" or (name == target and con.execute(
                    "SELECT original=? FROM versions WHERE id=?", (data, head["id"])).fetchone()[0]):
                chosen[base] = head["id"]
                continue
        elif choice != "1":
            raise ValueError("검토한 파일을 다시 확인하세요.")
        if not target:
            chosen[base] = None
            continue
        dest = PurePosixPath(target)
        fid = doc["folder_id"] if doc else None
        if name!=target:
            directory = dest.parent.as_posix() if len(dest.parts)>1 else ""
            fid = create_folder(con,pid,directory) if directory else con.execute(
                "SELECT id FROM folders WHERE project_id=? AND path=''", (pid,)).fetchone()[0]
        folder = con.execute("SELECT * FROM folders WHERE id=?", (fid,)).fetchone()
        extras = [(a[0][12:],a[1]) for a in con.execute(
            "SELECT name,data FROM assets WHERE version_id=? AND name LIKE 'attachments/%'",(base,))] if name else []
        _, vid = upload(con,folder,dest.name,data,extras,{"done":fields.get("done","") or "일괄 변경"},
                        user["name"],doc["id"] if name==target else None)
        chosen[row["id"]] = vid
    if not chosen:
        raise ValueError("저장할 파일을 하나 이상 선택하세요.")
    new = con.execute("INSERT INTO tasks(project_id,title,status,instructions,checklist) VALUES(?,?,?,?,?)",
        (pid,task["title"][:145]+" 수정본","준비",task["instructions"],task["checklist"])).lastrowid
    versions = {r["id"]:r["id"] for r in task_files(con,task["id"])}
    versions.update(chosen)
    con.executemany("INSERT INTO task_versions VALUES(?,?)",
                    [(new,vid) for vid in versions.values() if vid is not None])
    memo = fields.get("done","")[:500].strip()
    done = f"작업 {task['id']}에서 {len(chosen)}개 변경" + (f" · {memo}" if memo else "")
    con.execute("INSERT INTO task_log(task,author,status,done,next) VALUES(?,?,?,?,?)",
        (new,user["name"],"준비",done,"변경 파일 검증"))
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
        <div class="rule-pair"><label>사진 선택<input type="file" accept="image/png,image/jpeg,image/webp" id="photo-file"></label>
        <label>카메라 촬영<input type="file" accept="image/*" capture="environment" id="photo-camera"></label></div>
        <canvas id="photo-preview" hidden></canvas>
        <div class="links"><button type="button" class="primary" data-op="recognize">글자 인식</button>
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
