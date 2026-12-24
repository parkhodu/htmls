import hashlib
from html import escape
from pathlib import Path
from urllib.parse import urlencode

from storage import ARCHIVE_ENTRY, ZIP_CHUNK, ZIP_LIMIT, BINARY_ENTRIES, EXCLUDED, IMAGE_TYPES, LIMIT, MAX_FILES, UPLOAD_RULE, UPLOAD_TYPES


STYLES = ("tokens.css","base.css","app.css","archive.css","trending.css")
STATIC_VERSION = {name: hashlib.sha256(Path(__file__).with_name(name).read_bytes()).hexdigest()[:16]
                  for name in (*STYLES,"app.js","favicon.svg")}
STYLESHEETS = "".join(f'<link rel="stylesheet" href="/static/{name}?v={STATIC_VERSION[name]}">' for name in STYLES)


def h(value):
    return escape(str(value if value is not None else ""), quote=True)


ICONS = {
    "calendar": "M3 5h18v16H3zM3 10h18M8 3v4m8-4v4M7 14h2m2 0h2m2 0h2M7 17h2m2 0h2",
    "journal": "M6 3h14v18H6a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2ZM4 18h16M9 8h7M9 12h5",
    "trend": "M3 18 10 11 14 15 22 5m-7 0h7v7",
    "refresh": "M20 11a8 8 0 1 0-2 6M20 4v7h-7",
    "menu": "M3 6h18M3 12h18M3 18h18",
    "search": "M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0m-2 5 6 6",
    "star": "m12 2 3 6.5 7 .9-5.2 5.1 1.4 7-6.2-3.4-6.2 3.4 1.4-7L2 9.4l7-.9z",
    "list": "M9 5h12M9 12h12M9 19h12M3 5h1M3 12h1M3 19h1",
    "split": "M3 4h18v16H3zM13 4v16",
    "upload": "M12 16V3m-5 5 5-5 5 5M3 14v6h18v-6",
    "file": "M5 3h9l5 5v13H5zM14 3v6h5M8 13h8M8 17h6",
    "download": "M12 3v12m-5-5 5 5 5-5M4 15v5h16v-5",
    "check": "m5 12 4 4 10-10",
    "next": "m9 5 7 7-7 7",
    "clock": "M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0M12 7v5l4 2",
    "tasks": "M6 4H4v17h16V4h-3M8 2h8v5H8zM8 13l3 3 5-5",
    "diff": "M4 3h16v18H4zM9 8h6M12 5v6M9 16h6",
    "folder": "M2 5h7l2 2h11v13H2zM2 10h20",
    "project": "M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z",
    "trash": "M3 6h18M9 6V3h6v3M6 6l1 15h10l1-15M10 10v7M14 10v7",
    "account": "M16 8a4 4 0 1 1-8 0 4 4 0 1 1 8 0M4 21v-2a5 5 0 0 1 5-5h6a5 5 0 0 1 5 5v2",
    "key": "M14 13a6 6 0 1 0-3-3l-8 8v3h4v-3h3v-2zM17 7h.01",
    "settings": "M3 6h11m4 0h3M3 18h3m4 0h11M3 12h5m4 0h9M14 4h4v4h-4zM8 10h4v4H8zM6 16h4v4H6z",
    "back": "M20 12H4m7-7-7 7 7 7",
    "lines": "M3 4h18M3 9h18M3 14h18M3 19h18",
    "full": "M9 4H4v5m11-5h5v5M4 15v5h5m6 0h5v-5",
    "external": "M10 5H4v15h15v-6M14 4h6v6M20 4 10 14",
    "x": "m6 6 12 12M6 18 18 6",
}


def icon(name):
    return f'<svg class="glyph" viewBox="0 0 24 24" aria-hidden="true"><path d="{ICONS[name]}"/></svg>'


def upload_button():
    return f'<button class="primary add" data-dialog="uploads" aria-label="업로드">{icon("upload")}업로드</button>'


def android_download():
    return (f'<a class="android-download" href="/android/DevArchive.apk" download>'
            f'{icon("download")}Android 앱 다운로드</a>')


def layout(title, content, user=None, csrf="", query="", *, folders=(), active=None, doc=None, reader=False, library=False, last_folder=None, editor_header=""):
    header = """<a class="brand" href="/"><svg width="24" height="24" viewBox="0 0 24 25" aria-hidden="true">
      <path fill="#204fc7" d="M1 6 12 0 23 6 12 12Z"/><path fill="#477bea" d="M1 10 12 16 23 10V13.5L12 19.5 1 13.5Z"/>
      <path fill="#86aafa" d="M1 16 12 22 23 16V19L12 25 1 19Z"/></svg>DevArchive</a>"""
    sidebar = dialogs = ""
    if user:
        def link(url, label, symbol):
            return f'<a href="{url}">{icon(symbol)}{label}</a>'

        nav = ('<h2>문서함</h2>' + link("/","전체 문서","file") + link("/?recent=1","최근 열람","clock")
               + link("/?favorites=1","즐겨찾기","star") + '<h2>작업</h2>'
               + link("/archive/tasks","작업 목록","tasks") + link("/archive/tasks?review=1","변경 검토","diff"))
        admin = add = ""
        if user["admin"]:
            nav += link("/worklog","업무일지","journal")
            admin = link("/trending","GitHub 트렌딩","trend") + link("/archive/trash","휴지통","trash") + link("/settings","프로젝트 및 권한","settings")
            if folders:
                if not library and not reader:
                    add = upload_button()
                dialogs = uploader(csrf, folders, active or last_folder, doc)
            else:
                add = '<a href="/settings">프로젝트 만들기</a>'
        sidebar = f"""<aside id="drawer" aria-label="문서 탐색" data-user="{user['id']}">
          <button class="icon close-menu" aria-label="메뉴 닫기">×</button>
          <nav aria-label="문서함">{nav}
            <h2>프로젝트</h2>{tree(folders, active)}</nav>
          <div class="admin-links">{admin}{android_download()}
          <form class="logout" action="/logout" method="post">{hidden("csrf",csrf)}<button>로그아웃</button></form></div>
          </aside><div id="shade" hidden></div>"""
        search = f'<input type="search" name="q" value="{h(query)}" placeholder="문서명, 프로젝트, 본문, DIFF 검색" aria-label="통합검색" required>'
        if user["admin"]:
            dialogs += f"""<dialog id="reauth" aria-label="다시 로그인">
              <div class="section-head"><h2>다시 로그인</h2><button data-close aria-label="닫기">×</button></div>
              <form class="stack" method="post" action="/login">
              <label>계정<input name="username" autocomplete="username" readonly value="{h(user['name'])}"></label>
              {remember_login()}<output role="status"></output><button class="primary">로그인</button></form></dialog>"""
        dialogs += f"""<dialog id="search" aria-label="문서 통합검색">
          <form class="search" action="/" role="search">{search}
          <button>검색</button><button type="button" data-close aria-label="닫기">×</button></form></dialog>"""
        actions = ""
        if editor_header:
            header = editor_header
            add = ""
        elif reader:
            header = f"""<a id="back-list" href="/">{icon("back")}목록</a>
              <strong class="filename" title="{h(title)}">{h(title)}</strong>"""
            actions = f"""<button class="icon" id="expand" aria-label="전체화면" title="전체화면">{icon("full")}</button>
              <button class="icon" data-dialog="tools" aria-label="문서 관리" title="문서 관리">⋮</button>"""
        else:
            header += f'<form class="quick-search" action="/" role="search">{icon("search")}{search}<kbd>/</kbd></form>'
        header = f"""<button class="icon" id="menu" aria-controls="drawer" aria-label="메뉴">{icon("menu")}</button>
          {header}<button class="icon search-toggle" data-dialog="search" aria-label="통합검색" title="통합검색">{icon("search")}</button>
          {add}{actions}"""
    return page_html(title, f"""<body class="{"shell" if user else ""}"><header class="top"><div class="bar">{header}</div></header>
{sidebar}<main>{content}</main>{dialogs}</body>""")


def page_html(title, body):
    return f"""<!doctype html>
<html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{h(title)} | DevArchive</title>
<link rel="icon" href="/favicon.ico" sizes="16x16 32x32 48x48">
<link rel="icon" href="/static/favicon.svg?v={STATIC_VERSION["favicon.svg"]}" type="image/svg+xml" sizes="any">
{STYLESHEETS}
<script src="/static/app.js?v={STATIC_VERSION["app.js"]}" defer blocking="render"></script></head>
{body}</html>"""


def hidden(name, value):
    return f'<input type="hidden" name="{h(name)}" value="{h(value)}">'


def offline_page(title, content):
    return f"""<!doctype html><html lang="ko"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <title>{h(title)}</title><style>
    body {{margin:auto;max-width:960px;padding:12px 16px;color:#1d2939;font:14px/1.55 system-ui,sans-serif;overflow-wrap:anywhere}}
    h1 {{margin:0 0 12px;font-size:19px}} dt {{font-weight:600}} dd {{margin:0}}
    pre {{white-space:pre-wrap;font:inherit;background:#f6f8fb;margin:4px 0 12px;padding:10px;border-radius:6px}}
    a {{color:#275bdb}} ul {{padding-inline-start:20px}}
    </style><h1>{h(title)}</h1>{content}</html>"""


def remember_login(checked=False):
    return f'<label class="remember"><input type="checkbox" name="remember" value="1"{" checked" if checked else ""}>이 기기에서 로그인 유지 (사용 시 자동 연장)</label>'


def login(error="", remember=False):
    warning = f'<p role="alert" class="error">{h(error)}</p>' if error else ""
    return layout("로그인", f"""<section class="login"><h1>로그인</h1>{warning}
      <form class="stack" action="/login" method="post">
      <label>계정 <input name="username" required autocomplete="username"></label>
      <label>비밀번호 <input name="password" type="password" required autocomplete="current-password"></label>
      {remember_login(remember)}
      <button class="primary">로그인</button></form>{android_download()}</section>""")


def note_fields():
    return """<label>변경 내용 <textarea name="done" rows="2"></textarea></label>
    <label>검증 결과 <textarea name="verification" rows="2"></textarea></label>
    <label>다음 할 일 <textarea name="next" rows="2"></textarea></label>"""


INLINE_FOLDERS = 64


def uploader(csrf, folders, active, doc):
    initial = next((f for f in folders if f["id"] == active), folders[0])
    options = f'<option value="{initial["id"]}" selected>{h(initial["project"])} / {h(initial["path"] or "최상위")}</option>'
    version = f'<option value="version">새 버전 · {h(doc["title"])}</option>' if doc else ""
    return f"""<dialog id="uploads" aria-labelledby="upload-title">
    <div class="section-head"><h2 id="upload-title">업로드</h2><button data-close aria-label="닫기">×</button></div>
    <form class="stack" id="upload" data-max-files="{MAX_FILES}" data-max-bytes="{LIMIT}" data-zip-max="{ZIP_LIMIT}" data-chunk="{ZIP_CHUNK}"
      data-types="{' '.join(sorted(UPLOAD_TYPES))}" data-excluded="{' '.join(sorted(EXCLUDED))}" action="/upload" method="post" enctype="multipart/form-data" data-doc="{doc['id'] if doc else ''}">
      {hidden("csrf",csrf)}
      <label>등록 방식<select id="mode"><option value="file">파일 올리기 · 여러 파일 선택 가능</option>
      <option value="folder">폴더 올리기 · 경로 유지</option><option value="zip">ZIP을 폴더로 풀기</option>{version}</select></label>
      <label>저장 위치<select name="folder" required data-options="upload">{options}</select></label>
      <label id="single">문서 · 이미지 · 소스 · ZIP<input name="file" type="file" multiple required></label>
      <label hidden id="multiple">업로드할 폴더<input name="sources" type="file" webkitdirectory multiple disabled></label>
      <small>{UPLOAD_RULE}<br>
      암호 ZIP, 내부 파일이 2,000개를 넘거나 압축 전후 100MB를 넘는 ZIP은 원본으로 저장합니다. 일반 ZIP은 폴더로 풀고 HTML 시작 파일이 있으면 한 문서로 엽니다.<br>
      ‘ZIP을 폴더로 풀기’는 제외 파일까지 포함된 원본 ZIP도 상위 폴더에 보관합니다. 해제 후 최대 2,000개, 합계 2GB, 개별 파일 100MB까지 가능합니다. 한도를 넘으면 ‘파일 올리기’로 보관하세요.</small>
      <details id="extras"><summary>제목 · 첨부 · 작업 기록</summary><div class="stack">
      <label>제목<input name="title" maxlength="160" placeholder="자동 지정"></label>
      <label>원본 첨부<input name="attachments" type="file" multiple accept=".md,.markdown,.diff,.patch,.txt,.log,.csv"></label>
      {note_fields()}</div></details>
      <output aria-live="polite"></output><div id="review" hidden></div>
      <button class="primary" disabled>파일 확인</button>
    </form></dialog>"""


def record(note):
    if not note:
        return '<p class="muted">아직 작업 기록이 없습니다.</p>'
    fields = "".join(f"<div><dt>{label}</dt><dd>{h(note[key])}</dd></div>" for key, label in (
        ("done", "변경 내용"), ("verification", "검증 결과"), ("next", "다음 할 일")) if note[key])
    link = ""
    if note["version_id"]:
        link = f'<a href="/documents/{note["document_id"]}?version={note["version_id"]}">당시 문서 열기</a>'
    return f"""<article class="record">
      <p class="muted"><time datetime="{h(note["created"])}Z" data-utc>{h(note["created"])} UTC</time>
      <span>{h(note["author"])}</span></p><dl>{fields}</dl><div class="links">{link}</div></article>"""


def folder_url(project_id, folder_id):
    return f"/?project={project_id}&amp;folder={folder_id}"


def tree(folders, active, parent_id=None):
    projects, groups = {}, {}
    paths = {(f["project_id"], f["path"]) for f in folders}
    for f in folders:
        pid, path = f["project_id"], f["path"]
        projects[pid] = f["project"]
        parent = path.rpartition("/")[0]
        groups.setdefault((pid, parent if path and (pid,parent) in paths else None), []).append(f)

    selected_folder = next((f for f in folders if f["id"] == active), None)

    def children(pid, path):
        return "".join(branch(pid, row["path"].rsplit("/",1)[-1], row) for row in groups.get((pid,path),[]))

    def branch(pid, name, folder=None):
        fid = folder["id"] if folder else ""
        path = folder["path"] if folder else None
        url = folder_url(pid,fid) if path else f"/?project={pid}"
        has_children = (pid,path) in groups
        on_path = selected_folder and pid == selected_folder["project_id"] and (
            not path or selected_folder["path"].startswith(path + "/"))
        lazy = has_children and folder and len(folders) > INLINE_FOLDERS and not on_path
        nodes = "" if lazy else children(pid,path)
        deferred = ' data-children="1"' if lazy else ""
        selected = ' aria-current="page"' if active == fid else ""
        key = fid or "p"+str(pid)
        count = folder["file_count"] if folder else 0
        toggle = (f'<button type="button" class="tree-toggle" aria-controls="tree-{key}" aria-expanded="false" '
                  f'aria-label="{h(name)} 하위 항목" title="펼치기">+</button>' if has_children or count else "")
        return f"""<div class="branch" data-folder="{fid}" data-key="{key}"{deferred}>
          <div class="branch-row">{toggle}
          <a href="{url}"{selected}>{icon("folder" if path else "project")}{h(name)}</a></div>
          <div class="folder-tree" id="tree-{key}" hidden>{nodes}<div class="files" data-count="{count}"></div></div></div>"""

    if parent_id is not None:
        parent = next(f for f in folders if f["id"] == parent_id)
        return children(parent["project_id"], parent["path"])
    roots = {f["project_id"]:f for f in folders if not f["path"]}
    return "".join(branch(pid, name, roots.get(pid)) for pid,name in projects.items())


def breadcrumbs(project_id, project, path, folders):
    links = [f'<a href="/?project={project_id}">{h(project)}</a>']
    names = path.split("/") if path else []
    by_path = {folder["path"]: folder["id"] for folder in folders if folder["project_id"] == project_id}
    for index, name in enumerate(names, 1):
        parent_id = by_path.get("/".join(names[:index]))
        if parent_id:
            links.append(f'<a href="{folder_url(project_id, parent_id)}">{h(name)}</a>')
    return '<nav class="crumb" aria-label="현재 위치">' + '<span aria-hidden="true">/</span>'.join(links) + "</nav>"


def folder_form(csrf, project_id, parent=None):
    summary = "하위 폴더 만들기" if parent else "폴더 만들기"
    parent_id = hidden("parent", parent["id"]) if parent else ""
    return f"""<details class="disclosure"><summary>{summary}</summary>
    <form class="stack" action="/folder" method="post">{hidden("csrf", csrf)}{hidden("project", project_id)}{parent_id}
    <label>폴더 이름 <input name="path" maxlength="120" required></label>
    <button class="primary">{summary}</button></form></details>"""


def index_status(n, indexed_n, updated):
    if indexed_n is None:
        return "화면 색인 없음"
    status = "색인 갱신 필요" if n != indexed_n or not updated else "색인 갱신"
    when = f'<time datetime="{h(updated)}Z" data-utc>{h(updated)} UTC</time>' if updated else "시각 미상"
    return f"{status} · v{indexed_n} · {when}"


def link_choices(files):
    return "".join(f"""<label data-path="{h(v['path'])}">
        <input type="checkbox" value="{v['id']}"><span>{h(v['path'] + '/' if v['path'] else '')}{h(v['filename'])}
        {f'<small>{h(v["title"])}</small>' if v["title"] != v["filename"] else ""}</span><small>v{v['n']}</small></label>""" for v in files)


def link_dialog(csrf, project, folders, tasks=(), task=None, current=None):
    options = "".join(f'<option value="{t["id"]}">{h(t["title"])} · {h(t["status"])} (#{t["id"]})</option>' for t in tasks)
    target = hidden("task",task["id"]) if task else f"""
      <label>연결할 작업<select name="task"><option value="">＋ 새 작업 만들기</option>{options}</select></label>
      <label>새 작업명<input name="title" maxlength="160" placeholder="예) 로그인 오류 수정" required></label>"""
    paths = "".join(f'<option value="{h(f["path"])}" selected>{h(f["path"])}</option>'
                    for f in folders if f["project_id"]==project and f["path"] and current==f["id"])
    return f"""<dialog id="link-files" aria-labelledby="link-heading"><div class="section-head">
      <h2 id="link-heading">{"파일 연결 · " + h(task["title"]) if task else "작업 만들기 · 기존 작업에 연결"}</h2>
      <button data-close aria-label="닫기">×</button></div>
      <form class="stack" method="post" action="/archive/link-files">
      {hidden("csrf",csrf)}{hidden("project",project)}{hidden("versions","[]")}{target}
      <div class="file-filters"><select aria-label="폴더와 하위 폴더" data-options="link" data-project="{project}"><option value="">모든 폴더</option>{paths}</select>
      <input type="search" aria-label="연결 파일 검색" placeholder="파일명 · 경로 검색"></div>
      <div class="file-count"><label><input type="checkbox" id="pick-visible"> 표시된 파일 전체 선택</label>
      <button type="button" id="clear-files">선택 해제</button></div>
      <div class="file-choices" data-url="/archive/link-files?project={project}{'&amp;task='+str(task['id']) if task else ''}"><p>파일을 불러오는 중…</p></div>
      <small>체크한 파일만 연결됩니다. 폴더를 바꿔도 선택은 유지됩니다. 기존 연결의 기준 버전은 유지합니다.</small>
      <div class="file-count"><strong role="status"></strong><button class="primary" type="submit">파일 연결</button></div>
      </form></dialog>"""


def home(user, csrf, folders, project, folder, notes, docs, query="", last_folder=None,
         related_versions=(), view="", pending="", tasks=None, roots=()):
    children = {}
    visible_paths = {f["path"] for f in folders if project and f["project_id"]==project["id"]}
    if project:
        for entry in folders:
            if entry["project_id"] == project["id"] and entry["path"]:
                parent_path = entry["path"].rpartition("/")[0]
                children.setdefault(parent_path if parent_path in visible_paths else "", []).append(entry)
    heading = "검색 결과" if query else folder["path"].rsplit("/", 1)[-1] if folder and folder["path"] else project["name"] if project else "전체 문서"
    active = folder["id"] if folder else next((r["id"] for r in folders if project and r["project_id"] == project["id"]), None)
    heading = view or heading
    title = f'<h1 title="{h(heading)}">{h(heading)}</h1>'
    panel = ""
    subfolders = ""
    crumbs = ""
    controls = ""
    if project and not query:
        if user["admin"]:
            controls = folder_form(csrf, project["id"], folder)
            if folder and folder["path"]:
                controls += f'<form action="/archive/trash" method="post">{hidden("csrf", csrf)}{hidden("kind","folder")}{hidden("item",active)}<button>폴더 휴지통으로</button></form>'
        path = folder["path"] if folder else ""
        if path:
            crumbs = breadcrumbs(project["id"], project["name"], path, folders)
        current_children = children.get(path, [])
        if current_children:
            links = "".join(f'<li><a href="{folder_url(project["id"], item["id"])}">{h(item["path"].rsplit("/", 1)[-1])}</a></li>'
                            for item in current_children)
            subfolders = f'<section class="subfolders"><h2>{"하위 폴더" if path else "폴더"}</h2><ul>{links}</ul></section>'
        if not folder or not path:
            latest = record(notes[0]) if notes else record(None)
            older = "".join(record(note) for note in notes[1:])
            history = f'<details><summary>이전 작업 기록</summary>{older}</details>' if older else ""
            related_options = "".join(
                f'<option value="{v["id"]}">{h(v["title"])} (버전 {v["n"]})</option>' for v in related_versions)
            related_field = (f'<label>관련 문서 버전 <select name="version"><option value="">선택 안 함</option>'
                             f'{related_options}</select></label>') if related_options else ""
            new_note = f"""<details class="disclosure"><summary>작업 메모 남기기</summary>
            <form class="stack" action="/note" method="post">{hidden("csrf", csrf)}{hidden("project", project["id"])}
            {note_fields()}{related_field}<button class="primary">메모 저장</button></form></details>""" if user["admin"] else ""
            bundle = f'<a href="/projects/{project["id"]}/resume">오프라인 작업 묶음 (.zip)</a>' if notes else ""
            panel = f"""<section class="resume"><div class="section-head"><h2>마지막 작업 및 메모</h2>
            <div class="links">{new_note}{bundle}</div></div>{latest}{history}</section>"""
    zip_nav = ""
    if folder and not query:
        for root in roots:
            name = h(root["path"].rsplit("/", 1)[-1])
            if root["source"] == active:
                zip_nav += f'<a href="{folder_url(root["project_id"],root["id"])}">{name} · 등록 폴더 열기</a>'
            if root["project_id"] == project["id"] and (root["id"] == active or path.startswith(root["path"] + "/")):
                zip_nav += (f'<a href="/versions/{root["version_id"]}/original" download>원본 ZIP 다운로드</a>'
                            f'<a href="/folders/{root["id"]}/documents.zip" download>등록 문서 전체 ZIP 다운로드</a>')
                zip_nav += "".join(f'<a href="{folder_url(project["id"], item["id"])}">{icon("folder")}{h(item["path"].rsplit("/",1)[-1])}</a>'
                                   for item in current_children)
    if zip_nav:
        zip_nav = f'<nav class="project-tasks zip-links" aria-label="ZIP 및 하위 폴더">{zip_nav}</nav>'
    tools = ""
    if controls or panel or subfolders or crumbs:
        tools = f"""<button data-dialog="project-tools">{"폴더·메모" if panel else "폴더 관리"}</button>
          <dialog id="project-tools"><div class="section-head"><h2>{h(project["name"])}</h2>
          <button data-close aria-label="닫기">×</button></div>{crumbs}{subfolders}{panel}
          <div class="page-actions">{controls}</div></dialog>"""
    handoff = ""
    if tasks is not None:
        pid = project["id"]
        start = ""
        if user["admin"]:
            start = ('<button data-dialog="link-files">＋ 작업 만들기·연결</button>' +
                     link_dialog(csrf,pid,folders,tasks,current=active))
        latest = next((t for t in tasks if t["status"] != "완료"), tasks[0] if tasks else None)
        if latest:
            current = f"""<a class="resume-task" href="/archive/tasks?task={latest['id']}">
              <small>{h(latest["status"])}</small><strong>{h(latest["title"])}</strong>
              {f'<span>다음 · {h(latest["next"])}</span>' if latest["next"] else ""}</a>"""
        else:
            current = '<span class="resume-task">진행할 일에 필요한 문서만 선택해 연결하세요.</span>' if user["admin"] else ""
        handoff = f"""<section class="project-tasks"><a href="/archive/tasks?project={pid}">{icon("tasks")} 작업 {len(tasks)}</a>
            {current}{start}</section>"""
    formats = sorted({d["filename"].rpartition(".")[2].lower() for d in docs})
    choices = "".join(f'<option value="{h(ext)}">{h(ext.upper())}</option>' for ext in formats)
    rows = "".join(document_row(d,csrf) for d in docs)
    heads = "".join(f'<th scope="col" class="{key}"><button data-sort="{key}">{label}</button></th>'
                    for key,label in (("name","문서명"),("place","위치"),("version","버전"),("index","화면 색인"),("date","등록일")))
    empty = "검색 결과가 없습니다." if query else "표시할 문서가 없습니다."
    return layout(heading, f"""<div class="library" data-view="{h(view)}">
      <div class="list-head">{title}<span id="count">{len(docs)}</span>
      <div class="list-actions">{tools}
      <select id="group-mode" aria-label="문서 묶기"><option value="name">파일명별</option>
      <option value="all">전체 목록</option><option value="folder">폴더별</option></select>
      <select id="format" aria-label="파일 형식"><option value="">모든 형식</option>{choices}</select>
      <div class="view-mode"><button aria-pressed="true" id="single-view">{icon("list")}목록</button>
      <button aria-pressed="false" id="split-view">{icon("split")}분할</button></div>
      {upload_button() if user["admin"] and folders else ""}</div></div>
      {handoff}{zip_nav}<div class="list-body"><div id="documents"><table aria-label="문서 목록">
      <thead><tr><th class="pin" aria-label="즐겨찾기"></th>{heads}<th class="more" aria-label="문서 메뉴"></th></tr></thead>
      <tbody>{rows}</tbody></table><p class="empty" {"hidden" if docs else ""}>{empty}</p></div>
      <section id="pane" aria-label="문서 미리보기" hidden></section></div>
      <div class="list-foot"><span id="range">{len(docs)}개</span>{pending}
      <button id="density" aria-pressed="false">{icon("lines")}<span>촘촘하게</span></button></div>
      <template id="group-row"><tr class="file-group"><td colspan="7"><div>
        <button type="button" class="toggle-group"><strong></strong><span></span><small aria-live="polite"></small></button>
        <button type="button" class="compare-group" aria-haspopup="dialog">비교</button>
      </div></td></tr></template>
      <dialog id="compare-files" aria-labelledby="compare-title"><div class="section-head"><h2 id="compare-title"></h2>
        <button data-close aria-label="닫기">×</button></div>
        <form class="stack" action="/archive/compare"><label>기준 파일<select name="left"></select><small></small></label>
        <label>비교할 파일<select name="right"></select><small></small></label><button class="primary">파일 비교</button></form></dialog>
      <dialog id="row-actions"><div class="section-head"><h2></h2><button data-close aria-label="닫기">×</button></div>
      <div class="stack"></div></dialog></div>""",
      user, csrf, query, folders=folders, active=active, library=True, last_folder=last_folder)


def new_window_link(did, vid):
    return (f'<a class="new-window" href="/documents/{did}?version={vid}&amp;standalone=1" '
            f'target="_blank" rel="noopener noreferrer">{icon("external")}새 창에서 보기</a>')


def document_row(d, csrf):
    did, vid = d["id"], d["version_id"]
    name, filename = h(d["title"]), h(d["filename"])
    ext = h(d["filename"].rpartition(".")[2].lower())
    place = h(" / ".join(filter(None,(d["project"],d["path"]))))
    note = h(d.get("excerpt"))
    tooltip = h(" · ".join(dict.fromkeys(filter(None,(d["title"],d["filename"],d["tags"])))))
    indexed = d["indexed_n"] and d["entry"].lower().endswith((".html",".htm"))
    stale = indexed and (d["indexed_n"] != d["n"] or not d["indexed_at"])
    state = "갱신 필요" if stale else "최신" if indexed else "—"
    status = index_status(d["n"],d["indexed_n"],d["indexed_at"]) if indexed else ""
    stamp = h(d["created"])
    editor = "" if d["entry"].lower().endswith(BINARY_ENTRIES) else f'<a href="/archive/editor?version={vid}">소스 편집 및 비교</a>'
    return f"""<tr data-type="{ext}" data-project="{d['project_id']}" data-project-name="{h(d['project'])}" data-folder="{d['folder_id']}" data-filename="{filename}" data-vid="{vid}">
      <td class="pin"><form method="post" action="/favorite">{hidden("csrf",csrf)}{hidden("document",did)}
      <button aria-label="{name} 즐겨찾기" aria-pressed="{str(d["starred"]).lower()}" name="remove" value="{"1" if d["starred"] else ""}">{icon("star")}</button></form></td>
      <td class="name"><a href="/documents/{did}" title="{tooltip} · {place}">{icon("file")}
      <span><strong>{name}</strong><small class="mini"><span>{h(d["project"])} · </span>v{d["n"]}{" · 갱신 필요" if stale else ""}</small>
      {f'<small class="match">{note}</small>' if d.get("excerpt") else ""}</span></a></td>
      <td class="place" title="{place}">{place}</td><td class="version">v{d["n"]}</td>
      <td class="index"><span class="{"stale" if stale else "fresh" if indexed else ""}" title="{h(d["indexed_at"] or "")}">{state}</span></td>
      <td class="date"><time datetime="{stamp}Z" data-utc>{stamp}</time></td>
      <td class="more"><button aria-label="{name} 메뉴" aria-haspopup="dialog">•••</button>
      <template><small>{filename} · {place} · v{d["n"]}</small><small>{h(d["tags"])}</small><small>{status}</small>
      <a href="/documents/{did}">본문 열기</a>{new_window_link(did, vid)}
      {editor}
      <a href="/documents/{did}#versions">버전 이력</a><a href="/documents/{did}#details">상세 정보</a>
      <a href="/versions/{vid}/original" download>원본 다운로드</a></template></td></tr>"""


def file_size(size):
    if size < 1024:
        return f"{size} B"
    if size < 1024**2:
        return f"{size/1024:.1f} KB"
    return f"{size/1024**2:.1f} MB"


def document(user, csrf, doc, version, versions, files, preview, viewer_origin, folders, notes, actions, pane=False, tasks=(), extracted=None, standalone=False):
    did, vid = doc["id"], version["id"]

    def version_row(row):
        current = row["id"] == vid
        selected = ' aria-current="true"' if current else ""
        latest = '<small>최신</small>' if row["id"] == versions[0]["id"] else ""
        return f"""<a class="version-row" href="/documents/{did}?version={row["id"]}"{selected}>
          <strong>버전 {row["n"]}{latest}</strong>
          <time datetime="{h(row["created"])}Z" data-utc>{h(row["created"])} UTC</time>
          <span>{h(row["author"])}</span>{icon("check" if current else "next")}</a>"""

    assets = "".join(f"""<a class="asset-row" href="/versions/{vid}/file?{urlencode({"name": row["name"]})}" download>
        {icon("file")}<span>{h(row["name"])}</span><small>{file_size(row["size"])}</small>
        <span class="visually-hidden">다운로드</span>{icon("download")}</a>""" for row in files)
    original = (f'<dt>원본 ZIP</dt><dd><a href="/versions/{vid}/original" download>{h(version["filename"])}</a></dd>'
                if version["filename"].lower().endswith(".zip") else "")
    edit = f"""<details><summary>제목 또는 폴더 변경</summary><form class="stack" method="post" action="/documents/{doc["id"]}/edit">
      {hidden("csrf", csrf)}<label>제목 <input name="title" required maxlength="160" value="{h(doc["title"])}"></label>
      <label>폴더 <select name="folder" data-options="move" data-project="{doc['project_id']}"><option value="{doc['folder_id']}" selected>{h(doc["path"] or "최상위")}</option></select></label>
      <button>저장</button></form></details>""" if user["admin"] else ""
    work_log = '<section class="version-log"><h2>이 버전의 작업 기록</h2>' + "".join(map(record, notes)) + "</section>" if notes else ""
    image = version["entry"].lower().endswith(tuple(IMAGE_TYPES))
    pdf = version["entry"].lower().endswith(".pdf")
    plain_zip = version["entry"] == ARCHIVE_ENTRY
    locked = plain_zip or version["entry"].lower().endswith(".zip")
    source_link = "" if image or pdf or locked else f'<a href="/versions/{vid}/source">소스 원문 보기</a>'
    actions, source = actions
    tools = f"""
      <dialog id="tools" aria-label="문서 관리">
      <div class="section-head"><h2>문서 관리</h2><button data-close aria-label="닫기">×</button></div>
      {breadcrumbs(doc["project_id"], doc["project"], doc["path"], folders)}
      <h1>{h(doc["title"])}</h1>
      {'<button data-version>새 버전 올리기</button>' if user["admin"] else ''}
      <div class="links toolbar"><span>버전 {version["n"]}</span>
      {source_link}
      <a class="original" href="/versions/{version["id"]}/original" download>원본 다운로드 <span>{h(version["filename"])}</span></a>
      {edit}</div>{actions}</dialog>"""
    controls = """
      <button id="palette" aria-label="보기 도구" aria-expanded="false">☰</button>
      <div class="reader-bar" hidden>
      <select id="display" aria-label="보기 방식"><option value="auto">자동</option><option value="pc">PC 화면</option></select>
      <select id="file-tabs-mode" aria-label="문서 안 파일 탭"><option value="auto">파일 탭 자동</option>
      <option value="single">파일 탭 한 줄</option><option value="original">파일 탭 원본</option></select>
      <output id="file-tabs-status" role="status"></output>
      <button id="minus" aria-label="축소">−</button><button id="zoom" title="원래 크기">100%</button><button id="plus" aria-label="확대">＋</button>
      <button id="fit">너비 맞춤</button>
      <form class="find" role="search"><input id="find" aria-label="문서 안 찾기" placeholder="문서 안 찾기" type="search" maxlength="120"><button>찾기</button><output aria-live="polite"></output></form></div>
      """
    if locked:
        source = f"""<section class="zip-reader" data-url="/versions/{vid}/original" data-range="{version['chunked']}">
          <form class="stack" autocomplete="off">
            <h2>{"ZIP 파일 보기" if plain_zip else "암호 ZIP 열기"}</h2><strong>{h(version["filename"])}</strong>
            {"" if plain_zip else '<p>이 기기에서만 암호를 사용합니다. 파일을 닫으면 다시 입력해야 합니다.</p><label>ZIP 암호<input type="password" autocomplete="off" required></label>'}
            <button class="primary">열기</button>
          </form>
          <div class="links" hidden><input hidden type="search" aria-label="ZIP 파일 검색" placeholder="경로 검색 · 최대 500개 표시"><select aria-label="ZIP 파일 선택"></select>
            <button type="button">{"닫기" if plain_zip else "다시 잠그기"}</button></div>
          <output role="status"></output><pre class="source" hidden></pre>
        </section>"""
    if image:
        source = f'<img class="image-preview" alt="{h(doc["title"])}" src="/versions/{vid}/image">'
    if pdf:
        source = (f'<iframe class="preview" data-original="{h(version["filename"])}" data-pdf="/versions/{vid}/file?{urlencode({"name": version["entry"]})}" title="{h(doc["title"])} PDF 미리보기" '
                  f'src="{h(preview)}" referrerpolicy="no-referrer"></iframe>')
        if not standalone:
            source += f'<a href="{h(preview)}" target="_blank" rel="noopener noreferrer">PDF 미리보기 새 탭에서 열기</a>'
    body = source or f"""<iframe class="preview" title="{h(doc["title"])} 미리보기" src="{h(preview)}"
      data-origin="{h(viewer_origin)}" sandbox="allow-scripts" referrerpolicy="no-referrer"></iframe>"""
    if standalone:
        return page_html(doc["title"], f'<body class="shell standalone"><main data-panel="body">{body}</main></body>')
    if not source:
        body = f"""<div class="rendered" data-doc="{did}">{"" if pane else controls}
          <div class="viewport"><div class="sheet">{body}</div></div></div>"""
    tabs = "".join(f'<button data-tab="{key}" aria-pressed="{str(key=="body").lower()}">{caption}</button>'
                   for key,caption in (("body","본문"),("source","소스"),("versions","버전 이력"),("details","상세 정보"))
                   if key != "source" or source_link)
    edit_link = "" if not source_link else f'<a href="/archive/editor?version={vid}">편집·비교</a>'
    linked = "".join(f'<a href="/archive/tasks?task={r["id"]}">{h(r["title"])} · v{r["n"]}</a>' for r in tasks)
    if locked and linked:
        body = '<div class="linked-tasks">연결 작업 ' + linked + '</div>' + body
    if extracted:
        body = (f'<div class="linked-tasks"><a href="{folder_url(extracted["project_id"], extracted["id"])}">'
                f'등록 폴더 열기</a></div>') + body
    new_window = new_window_link(did, vid)
    panels = f"""<div class="doc-tabs">{tabs}{edit_link}{"" if pane else new_window}</div>
      <div data-panel="body">{body}</div>
      <pre class="source" data-panel="source" data-src="/versions/{vid}/source" hidden></pre>
      <section data-panel="versions" aria-label="버전 이력" hidden>
        <div class="version-row panel-heading"><span>버전 ({len(versions)})</span><span>등록일시</span><span>작성자</span></div>
        {"".join(map(version_row,versions))}
      </section>
      <section data-panel="details" aria-label="상세 정보" hidden>
        <dl class="doc-meta">
          <dt>문서명</dt><dd><strong>{h(doc["title"])}</strong></dd>
          <dt>위치</dt><dd>{breadcrumbs(doc["project_id"],doc["project"],doc["path"],folders)}</dd>
          <dt>버전</dt><dd>v{version["n"]}</dd>
          <dt>작성자</dt><dd>{h(version["author"])}</dd>
          <dt>등록일시</dt><dd><time datetime="{h(version["created"])}Z" data-utc>{h(version["created"])} UTC</time></dd>
          {original}
          {f'<dt>연결 작업</dt><dd class="linked-tasks">{linked}</dd>' if linked else ""}
        </dl>
        <h2 class="panel-heading">파일 목록 ({len(files)})</h2>{assets}{work_log}
      </section>"""
    if pane:
        return f"""<div class="pane-head" data-vid="{vid}"><button id="close-pane" aria-label="목록으로 돌아가기">{icon("back")}</button>
          <strong class="filename">{h(doc["title"])}</strong>{new_window}
          <a href="/documents/{did}?version={vid}" title="문서 열기" aria-label="문서 열기">{icon("full")}</a></div>{panels}"""
    exit_button = '<button id="exit" class="source-exit" hidden>종료</button>'
    return layout(doc["title"], f'<article class="document reading-page" data-vid="{vid}">{tools}{panels}{exit_button}</article>',
                  user, csrf, folders=folders, active=doc["folder_id"], doc=doc, reader=True)


def pick(kind, item, name):
    return f'<input type="checkbox" data-kind="{kind}" value="{item}" data-name="{h(name)}" aria-label="{h(name)} 선택">'


def actions(name):
    return f"""<button data-edit aria-label="{name} 수정">수정</button>
      <button data-delete aria-label="{name} 삭제">삭제</button>"""


def folder_lines(pid, children):
    return "".join(f"""<div class="folder-line" id="folder-{f['id']}">
        {pick("folder",f["id"],f["path"])}
        <a href="{folder_url(pid,f["id"])}">{icon("folder")}<span>{h(f["path"])}</span></a>
        {actions(h(f["path"]))}</div>""" for f in children)


def settings(user, csrf, projects, readers, grants, tokens, folders, scoped, params, app_origin):
    tab = params.get("tab")
    tabs = {"projects":("프로젝트",projects), "accounts":("계정·권한",readers), "tokens":("MCP 토큰",tokens)}
    if tab not in tabs:
        tab = "projects"
    links = ""
    for key, (label, items) in tabs.items():
        url = "/settings" if key=="projects" else "/settings?tab="+key
        current = ' aria-current="page"' if key==tab else ""
        links += f'<a href="{url}"{current}>{label}<small>{len(items)}</small></a>'

    def dialog(key, title, content):
        return f"""<dialog id="{key}" aria-labelledby="{key}-label">
          <div class="section-head"><h2 id="{key}-label">{title}</h2>
          <button type="button" data-close aria-label="닫기">×</button></div>{content}</dialog>"""

    def form(path, inputs, submit):
        return f"""<form class="stack" action="{path}" method="post">{hidden("csrf",csrf)}{inputs}
          <output role="alert"></output><button class="primary">{submit}</button></form>"""

    def revoke(path, inputs, target, label):
        return f"""<form action="{path}" method="post" data-confirm="{h(target)}">
          {hidden("csrf",csrf)}{inputs}<button aria-label="{h(target)} {label}">회수</button></form>"""

    options = "".join(f'<option value="{p["id"]}">{h(p["name"])}</option>' for p in projects)
    rows, dialogs = [], []
    if tab == "projects":
        action = '<button class="primary" data-dialog="new-project">＋ 프로젝트</button>'
        dialogs.append(dialog("new-project","프로젝트 만들기",form("/project",
            hidden("settings",1)+'<label>프로젝트 이름<input name="name" required maxlength="120" autofocus></label>',"프로젝트 만들기")))
        empty = "아직 프로젝트가 없습니다. 새 프로젝트를 만들어 문서와 폴더를 정리하세요."
        groups = {}
        for f in folders:
            if f["path"]:
                groups.setdefault(f["project_id"],[]).append(f)
        if not projects:
            rows.append(f'<p>{empty} <a href="/archive/trash">휴지통에서 복원</a></p>')
        else:
            reorder = ""
            if len(projects) > 1:
                reorder = '<button type="button" id="start-order" aria-controls="project-rows">순서 변경</button>'
                ids = ",".join(str(p["id"]) for p in projects)
                rows.append(f"""<form id="project-order" action="/settings/project-order" method="post" hidden>
                  {hidden("csrf",csrf)}{hidden("before",ids)}{hidden("order",ids)}
                  <strong>프로젝트 순서</strong><small>모든 계정에 적용됩니다.</small>
                  <button type="button" id="cancel-order">취소</button>
                  <button class="primary" disabled>순서 저장</button><output role="alert"></output></form>""")
            rows.append(f"""<div class="project-bar">
              <input type="search" id="filter-project" placeholder="프로젝트 이름 검색" aria-label="프로젝트 이름 검색">
              {reorder}<a href="/archive/trash">{icon("trash")} 휴지통</a></div>
              <div class="selection-bar"><label><input type="checkbox" id="all-projects"> 프로젝트 전체 선택</label>
              <span id="picked" role="status"></span><button id="unpick" hidden>선택 해제</button>
              <button class="danger" id="delete-picked" disabled>선택 삭제</button></div>
              <p id="no-projects" hidden>일치하는 프로젝트가 없습니다.</p>""")
            dialogs.append(dialog("edit-item","이름 및 위치 수정",form("/archive/rename", """
              <input type="hidden" name="kind"><input type="hidden" name="item">
              <label>이름<input name="name" required autofocus></label>
              <label>상위 폴더<select name="parent"></select></label>
              <small>폴더 이동 시 하위 문서도 함께 이동하며 새 위치의 열람 권한이 적용됩니다.</small>""","저장")))
            dialogs.append(dialog("delete-items","휴지통으로 이동",form("/archive/trash-selection", """
              <input type="hidden" name="items"><strong></strong><ul></ul>
              <p>하위 폴더와 문서도 함께 이동합니다. 30일 안에 휴지통에서 복원할 수 있습니다.</p>""","휴지통으로 이동")))

        rows.append('<div id="project-rows">')
        for project in projects:
            pid, name = project["id"], h(project["name"])
            children = groups.get(pid,[])
            paths = (folder_lines(pid,children) if len(children) <= INLINE_FOLDERS or params.get("project")==str(pid)
                     else '<p data-load-folders role="status">폴더를 불러오는 중…</p>')
            opened = " open" if params.get("project")==str(pid) else ""
            rows.append(f"""<details class="manage-row project-group" data-pid="{pid}" id="project-{pid}"{opened}>
              <summary><span class="order-grip" aria-hidden="true">⠿</span>
              {pick("project",pid,project["name"])}{icon("project")}<strong>{name}</strong><small>폴더 {len(children)}</small>
              <span class="order-moves"><button type="button" data-up aria-label="{name} 위로">↑</button>
              <button type="button" data-down aria-label="{name} 아래로">↓</button></span>
              <div class="project-actions"><button data-dialog="add-folder-{pid}" aria-label="{name} 폴더 만들기">＋ 폴더</button>
              {actions(name)}</div></summary>
              <div class="folder-head"><label><input type="checkbox" data-all-folders {"" if children else "disabled"}> 폴더 전체 선택</label>
              <a href="/?project={pid}">프로젝트 문서 보기 {icon("next")}</a></div>
              {paths or '<p>하위 폴더가 없습니다.</p>'}</details>""")
            dialogs.append(dialog(f"add-folder-{pid}","폴더 만들기",form("/folder",f"""
              {hidden("project",pid)}{hidden("settings",1)}<p>프로젝트 <strong>{name}</strong></p>
              <label>상위 폴더<select name="parent" data-options="parent" data-project="{pid}"><option value="">최상위</option></select></label>
              <label>폴더 이름<input name="path" required maxlength="400" autofocus placeholder="예) 작업 기록"></label>""","폴더 만들기")))
        rows.append("</div>")
    elif tab == "accounts":
        action = '<button class="primary" data-dialog="new-reader">＋ 계정</button>'
        empty = "계정을 만든 뒤 열람할 프로젝트나 폴더를 지정하세요."
        dialogs.append(dialog("new-reader","읽기 전용 계정 만들기",form("/settings/users","""
          <label>계정 이름<input name="name" required maxlength="120" autocomplete="off" autofocus></label>
          <label>초기 비밀번호<input name="password" type="password" required minlength="12" maxlength="512"
            autocomplete="new-password" placeholder="12자 이상"></label>
          <p>처음에는 열람 권한이 없습니다. 계정을 만든 뒤 공유할 범위를 선택하세요.</p>""","계정 만들기")))
        permissions = {}
        for group, field, path in ((grants,"project","/settings/access"),(scoped,"folder","/settings/folder-access")):
            for g in group:
                uid = g["user_id"]
                scope = g["project"]+" / "+(g["path"] if field=="folder" else "프로젝트 전체")
                inputs = hidden("user",uid)+hidden("action","revoke")+hidden(field,g[field+"_id"])
                remove = revoke(path,inputs,f'{g["user"]} · {scope}',"열람 권한 회수")
                permissions.setdefault(uid,[]).append(f'<div class="permission">{icon(field)}<span>{h(scope)}</span>{remove}</div>')
        for person in readers:
            uid, name = person["id"], h(person["name"])
            rights = permissions.get(uid,[])
            status = f"권한 {len(rights)}건" if rights else "권한 없음"
            add = f'<button data-dialog="add-access" data-reader="{uid}" aria-label="{name} 권한 추가">권한 추가</button>' if projects else ""
            opened = " open" if params.get("reader")==str(uid) else ""
            rows.append(f"""<details class="manage-row" id="reader-{uid}"{opened}>
              <summary>{icon("account")}<strong>{name}</strong><small>{status}</small>{add}</summary>
              {"".join(rights) or '<p>아직 열람할 수 있는 문서가 없습니다.</p>'}</details>""")
        if projects and readers:
            choices = any(f["path"] for f in folders)
            def grant(field, path, label, items, hint):
                lazy = ' data-options="grant"' if field == "folder" else ""
                return form(path,f"""{hidden("user","")}{hidden("action","grant")}
                  <label>{label}<select name="{field}" required{lazy}><option value="">선택하세요</option>{items}</select></label>
                  <p>{hint}</p>""","열람 허용")
            content = '<p><strong id="access-name"></strong> 계정에 허용할 범위를 선택하세요.</p>'
            if choices:
                content += """<div class="scope-choice"><label><input type="radio" name="scope" value="folder" checked>폴더만</label>
                  <label><input type="radio" name="scope" value="project">프로젝트 전체</label></div>"""
                content += grant("folder","/settings/folder-access","공유 폴더","","하위 폴더도 포함됩니다. 기존 프로젝트 전체 권한은 유지됩니다.")
            content += grant("project","/settings/access","프로젝트 전체",options,"이 프로젝트의 모든 폴더와 작업을 열람할 수 있습니다.")
            dialogs.append(dialog("add-access","열람 권한 추가",content))
        elif not projects:
            rows.append('<p>열람 권한을 지정하려면 먼저 <a href="/settings">프로젝트를 만드세요.</a></p>')
    else:
        empty = "발급한 토큰이 없습니다."
        action = '<button class="primary" data-dialog="new-token">＋ 토큰 발급</button>'
        fields = f"""
          <label>에이전트 이름<input name="name" required maxlength="100" autofocus></label>
          <label>접근 권한<select name="project" required>
            <option value="">권한을 선택하세요</option>
            <option value="create">프로젝트 생성 · 직접 만든 프로젝트만 접근</option>
            <option value="admin">전체 관리 · 모든 프로젝트 수정·삭제·복원</option>
            {f'<optgroup label="특정 프로젝트에만 등록">{options}</optgroup>' if options else ""}
          </select></label>"""
        dialogs.append(dialog("new-token", "MCP 토큰 발급", form("/settings/token", fields +
            "<p>발급한 토큰 값은 한 번만 표시됩니다.</p>", "토큰 발급")))
        dialogs.append(dialog("edit-token", "MCP 토큰 수정", form("/settings/token/edit",
            hidden("original", "") + hidden("revision", "") + fields +
            "<p>저장하면 기존 토큰에 새 권한이 바로 적용됩니다. 연결된 에이전트의 설정은 그대로 사용할 수 있습니다.</p>", "변경 저장")))
        dialogs.append(dialog("issued-token", "MCP 토큰 발급 완료", f"""
          <div class="stack">
            <strong id="issued-info"></strong>
            <p>창을 닫으면 토큰을 다시 볼 수 없습니다. 지금 복사해 안전한 곳에 저장하세요.</p>
            <label>토큰<textarea id="issued-value" readonly rows="2" autocomplete="off" spellcheck="false"></textarea></label>
            <label>원격 MCP 주소<input readonly value="{h(app_origin)}/mcp"></label>
            <p>에이전트의 Bearer 토큰 또는 DOCS_AGENT_TOKEN에 등록하세요.</p>
            <div class="links"><button class="primary" id="copy-token" autofocus>토큰 복사</button>
              <button data-close>닫기</button><span role="status"></span></div>
          </div>"""))
        rows.append(f"""<details><summary>다른 PC에서 원격 MCP 연결하기</summary>
          <label>Streamable HTTP 주소<input readonly value="{h(app_origin)}/mcp"></label>
          <p>클라이언트에서 Bearer 인증을 선택하고 발급받은 토큰을 등록하세요.</p>
          <p>Codex CLI에서는 토큰을 환경 변수 DOCS_AGENT_TOKEN에 저장한 뒤 아래 명령을 실행하세요.</p>
          <pre class="source">codex mcp add devarchive --url "{h(app_origin)}/mcp" --bearer-token-env-var DOCS_AGENT_TOKEN</pre>
          </details>""")
        if not tokens:
            rows.append(f"<p>{empty}</p>")
        for token in tokens:
            inputs = hidden("name",token["name"]) + hidden("revision",token["revision"]) + hidden("revoke","1")
            remove = revoke("/settings/token", inputs, token["name"]+" · "+token["project"],"토큰 회수")
            rows.append(f"""<div class="token-row">{icon("key")}
              <div><strong>{h(token["name"])}</strong><span>{h(token["project"])}</span></div>
              <button data-dialog="edit-token" data-scope="{h(token["scope"])}"
                aria-label="{h(token["name"])} 토큰 수정">수정</button>{remove}</div>""")
    return layout("프로젝트 및 권한",f"""<div class="manage">
      <div class="manage-head"><a href="/" aria-label="문서함으로">{icon("back")}</a><h1>프로젝트 및 권한</h1>{action}</div>
      <nav aria-label="관리 메뉴">{links}</nav>
      {"".join(rows) or f'<p>{empty}</p>'}{"".join(dialogs)}
      </div>""",user,csrf,folders=folders)
