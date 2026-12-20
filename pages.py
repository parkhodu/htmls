from html import escape
from urllib.parse import urlencode


def h(value):
    return escape(str(value if value is not None else ""), quote=True)


ICONS = {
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
            admin = link("/archive/trash","휴지통","trash") + link("/settings","프로젝트 및 권한","settings")
            if folders:
                if not library and not reader:
                    add = upload_button()
                dialogs = uploader(csrf, folders, active or last_folder, doc)
            else:
                add = '<a href="/settings">프로젝트 만들기</a>'
        sidebar = f"""<aside id="drawer" aria-label="문서 탐색" data-user="{user['id']}">
          <button class="icon close-menu" aria-label="메뉴 닫기">×</button>
          <nav aria-label="문서함">{nav}<h2>프로젝트</h2>{tree(folders, active)}</nav>
          <div class="admin-links">{admin}{android_download()}
          <form class="logout" action="/logout" method="post">{hidden("csrf",csrf)}<button>로그아웃</button></form></div>
          </aside><div id="shade" hidden></div>"""
        search = f'<input type="search" name="q" value="{h(query)}" placeholder="문서명, 프로젝트, 본문, DIFF 검색" aria-label="통합검색" required>'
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
    return f"""<!doctype html>
<html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{h(title)} | DevArchive</title><link rel="stylesheet" href="/static/app.css">
<link rel="stylesheet" href="/static/archive.css"><script src="/static/app.js" defer></script></head>
<body class="{"shell" if user else ""}"><header class="top"><div class="bar">{header}</div></header>
{sidebar}<main>{content}</main>{dialogs}</body></html>"""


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


def login(error=""):
    warning = f'<p role="alert" class="error">{h(error)}</p>' if error else ""
    return layout("로그인", f"""<section class="login"><h1>로그인</h1>{warning}
      <form class="stack" action="/login" method="post">
      <label>계정 <input name="username" required autocomplete="username"></label>
      <label>비밀번호 <input name="password" type="password" required autocomplete="current-password"></label>
      <button class="primary">로그인</button></form>{android_download()}</section>""")


def note_fields():
    return """<label>변경 내용 <textarea name="done" rows="2"></textarea></label>
    <label>검증 결과 <textarea name="verification" rows="2"></textarea></label>
    <label>다음 할 일 <textarea name="next" rows="2"></textarea></label>"""


def uploader(csrf, folders, active, doc):
    options = "".join(f'<option value="{f["id"]}" {"selected" if active == f["id"] else ""}>'
                      f'{h(f["project"])} / {h(f["path"] or "최상위")}</option>' for f in folders)
    version = f'<option value="version">새 버전 · {h(doc["title"])}</option>' if doc else ""
    return f"""<dialog id="uploads" aria-labelledby="upload-title">
    <div class="section-head"><h2 id="upload-title">업로드</h2><button data-close aria-label="닫기">×</button></div>
    <form class="stack" id="upload" action="/upload" method="post" enctype="multipart/form-data" data-doc="{doc['id'] if doc else ''}">
      {hidden("csrf",csrf)}
      <label>등록 방식<select id="mode"><option value="file">파일 올리기 · HTML, PDF, Word, Excel, 소스, ZIP</option>
      <option value="folder">폴더 올리기 · 경로 유지</option>{version}</select></label>
      <label>저장 위치<select name="folder" required>{options}</select></label>
      <label id="single">업로드할 파일 · 최대 24MB<input name="file" type="file" required></label>
      <label hidden id="multiple">업로드할 폴더 · 최대 500개, 합계 24MB<input name="sources" type="file" webkitdirectory multiple disabled></label>
      <details id="extras"><summary>제목 · 첨부 · 작업 기록</summary><div class="stack">
      <label>제목<input name="title" maxlength="160" placeholder="자동 지정"></label>
      <label>원본 첨부<input name="attachments" type="file" multiple accept=".md,.diff,.patch,.txt,.log,.csv"></label>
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


def tree(folders, active):
    projects, groups = {}, {}
    paths = {(f["project_id"], f["path"]) for f in folders}
    for f in folders:
        pid, path = f["project_id"], f["path"]
        projects[pid] = f["project"]
        parent = path.rpartition("/")[0]
        groups.setdefault((pid, parent if path and (pid,parent) in paths else None), []).append(f)

    def branch(pid, name, folder=None):
        fid = folder["id"] if folder else ""
        path = folder["path"] if folder else None
        url = folder_url(pid,fid) if path else f"/?project={pid}"
        children = "".join(branch(pid, row["path"].split("/")[-1], row) for row in groups.get((pid,path),[]))
        selected = 'aria-current="page"' if active == fid else ""
        return f"""<details class="branch" data-folder="{fid}" data-key="{fid or 'p'+str(pid)}">
          <summary>{icon("folder" if path else "project")}<a {selected} href="{url}">{h(name)}</a></summary>
          <div class="folder-tree">{children}<div class="files"></div></div></details>"""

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


def home(user, csrf, folders, project, folder, notes, docs, query="", last_folder=None,
         related_versions=(), view="", pending=""):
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
    tools = ""
    if controls or panel or subfolders or crumbs:
        tools = f"""<button data-dialog="project-tools">{"폴더·메모" if panel else "폴더 관리"}</button>
          <dialog id="project-tools"><div class="section-head"><h2>{h(project["name"])}</h2>
          <button data-close aria-label="닫기">×</button></div>{crumbs}{subfolders}{panel}
          <div class="page-actions">{controls}</div></dialog>"""
    formats = sorted({d["filename"].rpartition(".")[2].lower() for d in docs})
    choices = "".join(f'<option value="{h(ext)}">{h(ext.upper())}</option>' for ext in formats)
    rows = "".join(document_row(d,csrf) for d in docs)
    heads = "".join(f'<th scope="col" class="{key}"><button data-sort="{key}">{label}</button></th>'
                    for key,label in (("name","문서명"),("place","위치"),("version","버전"),("index","화면 색인"),("date","등록일")))
    empty = "검색 결과가 없습니다." if query else "표시할 문서가 없습니다."
    return layout(heading, f"""<div class="library" data-view="{h(view)}">
      <div class="list-head">{title}<span id="count">{len(docs)}</span>
      <div class="list-actions">{tools}
      <select id="format" aria-label="파일 형식"><option value="">모든 형식</option>{choices}</select>
      <div class="view-mode"><button aria-pressed="true" id="single-view">{icon("list")}목록</button>
      <button aria-pressed="false" id="split-view">{icon("split")}분할</button></div>
      {upload_button() if user["admin"] and folders else ""}</div></div>
      <div class="list-body"><div id="documents"><table aria-label="문서 목록">
      <thead><tr><th class="pin" aria-label="즐겨찾기"></th>{heads}<th class="more" aria-label="문서 메뉴"></th></tr></thead>
      <tbody>{rows}</tbody></table><p class="empty" {"hidden" if docs else ""}>{empty}</p></div>
      <section id="pane" aria-label="문서 미리보기" hidden></section></div>
      <div class="list-foot"><span id="range">{len(docs)}개</span>{pending}
      <button id="density" aria-pressed="false">{icon("lines")}<span>촘촘하게</span></button></div>
      <dialog id="row-actions"><div class="section-head"><h2></h2><button data-close aria-label="닫기">×</button></div>
      <div class="stack"></div></dialog></div>""",
      user, csrf, query, folders=folders, active=active, library=True, last_folder=last_folder)


def new_window_link(did, vid):
    return (f'<a class="new-window" href="/documents/{did}?version={vid}" '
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
    return f"""<tr data-type="{ext}">
      <td class="pin"><form method="post" action="/favorite">{hidden("csrf",csrf)}{hidden("document",did)}
      <button aria-label="{name} 즐겨찾기" aria-pressed="{str(d["starred"]).lower()}" name="remove" value="{"1" if d["starred"] else ""}">{icon("star")}</button></form></td>
      <td class="name"><a href="/documents/{did}" title="{tooltip} · {place}">{icon("file")}
      <span><strong>{name}</strong><small class="mini">{h(d["project"])} · v{d["n"]}{" · 갱신 필요" if stale else ""}</small>
      {f'<small class="match">{note}</small>' if d.get("excerpt") else ""}</span></a></td>
      <td class="place" title="{place}">{place}</td><td class="version">v{d["n"]}</td>
      <td class="index"><span class="{"stale" if stale else "fresh" if indexed else ""}" title="{h(d["indexed_at"] or "")}">{state}</span></td>
      <td class="date"><time datetime="{stamp}Z" data-utc>{stamp}</time></td>
      <td class="more"><button aria-label="{name} 메뉴" aria-haspopup="dialog">•••</button>
      <template><small>{filename} · {place} · v{d["n"]}</small><small>{h(d["tags"])}</small><small>{status}</small>
      <a href="/documents/{did}">본문 열기</a>{new_window_link(did, vid)}
      <a href="/archive/editor?version={vid}">소스 편집 및 비교</a>
      <a href="/documents/{did}#versions">버전 이력</a><a href="/documents/{did}#details">상세 정보</a>
      <a href="/versions/{vid}/original" download>원본 다운로드</a></template></td></tr>"""


def file_size(size):
    if size < 1024:
        return f"{size} B"
    if size < 1024**2:
        return f"{size/1024:.1f} KB"
    return f"{size/1024**2:.1f} MB"


def document(user, csrf, doc, version, versions, files, preview, viewer_origin, folders, notes, actions, pane=False):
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
      <label>폴더 <select name="folder">{''.join(f'<option value="{f["id"]}" {"selected" if f["id"] == doc["folder_id"] else ""}>{h(f["path"] or "최상위")}</option>' for f in folders if f["project_id"] == doc["project_id"])}</select></label>
      <button>저장</button></form></details>""" if user["admin"] else ""
    work_log = '<section class="version-log"><h2>이 버전의 작업 기록</h2>' + "".join(map(record, notes)) + "</section>" if notes else ""
    actions, source = actions
    tools = f"""
      <dialog id="tools" aria-label="문서 관리">
      <div class="section-head"><h2>문서 관리</h2><button data-close aria-label="닫기">×</button></div>
      {breadcrumbs(doc["project_id"], doc["project"], doc["path"], folders)}
      <h1>{h(doc["title"])}</h1>
      {'<button data-version>새 버전 올리기</button>' if user["admin"] else ''}
      <div class="links toolbar"><span>버전 {version["n"]}</span>
      <a href="/versions/{version["id"]}/source">소스 원문 보기</a>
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
    pdf = version["entry"].lower().endswith(".pdf")
    if pdf:
        source = (f'<iframe class="preview" data-pdf="/versions/{vid}/file?{urlencode({"name": version["entry"]})}" title="{h(doc["title"])} PDF 미리보기" '
                  f'src="{h(preview)}" referrerpolicy="no-referrer"></iframe>'
                  f'<a href="{h(preview)}" target="_blank" rel="noopener noreferrer">PDF 미리보기 새 탭에서 열기</a>')
    body = source or f"""<div class="rendered" data-doc="{did}">{"" if pane else controls}
      <div class="viewport"><div class="sheet"><iframe class="preview" title="{h(doc["title"])} 미리보기" src="{h(preview)}"
      data-origin="{h(viewer_origin)}" sandbox="allow-scripts" referrerpolicy="no-referrer"></iframe></div></div></div>
      """
    tabs = "".join(f'<button data-tab="{key}" aria-pressed="{str(key=="body").lower()}">{caption}</button>'
                   for key,caption in (("body","본문"),("source","소스"),("versions","버전 이력"),("details","상세 정보")))
    if pdf:
        tabs = "".join(f'<button data-tab="{key}" aria-pressed="{str(key == "body").lower()}">{caption}</button>'
                       for key, caption in (("body", "본문"), ("versions", "버전 이력"), ("details", "상세 정보")))
    edit_link = "" if pdf else f'<a href="/archive/editor?version={vid}">편집·비교</a>'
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
        </dl>
        <h2 class="panel-heading">파일 목록 ({len(files)})</h2>{assets}{work_log}
      </section>"""
    if pane:
        return f"""<div class="pane-head"><button id="close-pane" aria-label="목록으로 돌아가기">{icon("back")}</button>
          <strong class="filename">{h(doc["title"])}</strong>{new_window}
          <a href="/documents/{did}?version={vid}" title="문서 열기" aria-label="문서 열기">{icon("full")}</a></div>{panels}"""
    exit_button = '<button id="exit" class="source-exit" hidden>종료</button>'
    return layout(doc["title"], f'<article class="document reading-page">{tools}{panels}{exit_button}</article>',
                  user, csrf, folders=folders, active=doc["folder_id"], doc=doc, reader=True)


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
        for project in projects:
            pid, name = project["id"], h(project["name"])
            children = groups.get(pid,[])
            parents = "".join(f'<option value="{f["id"]}">{h(f["path"])}</option>' for f in children)
            paths = "".join(f'<a id="folder-{f["id"]}" href="{folder_url(pid,f["id"])}">{icon("folder")}{h(f["path"])}</a>' for f in children)
            opened = " open" if params.get("project")==str(pid) else ""
            rows.append(f"""<details class="manage-row" id="project-{pid}"{opened}>
              <summary>{icon("project")}<strong>{name}</strong><small>폴더 {len(children)}개</small>
              <button data-dialog="add-folder-{pid}" aria-label="{name} 폴더 만들기">＋ 폴더</button></summary>
              <div class="manage-folders"><a href="/?project={pid}">{icon("file")}프로젝트 문서 보기</a>{paths}</div>
              </details>""")
            dialogs.append(dialog(f"add-folder-{pid}","폴더 만들기",form("/folder",f"""
              {hidden("project",pid)}{hidden("settings",1)}<p>프로젝트 <strong>{name}</strong></p>
              <label>상위 폴더<select name="parent"><option value="">최상위</option>{parents}</select></label>
              <label>폴더 이름<input name="path" required maxlength="400" autofocus placeholder="예) 작업 기록"></label>""","폴더 만들기")))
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
            choices = "".join(f'<option value="{f["id"]}">{h(f["project"])} / {h(f["path"])}</option>' for f in folders if f["path"])
            def grant(field, path, label, items, hint):
                return form(path,f"""{hidden("user","")}{hidden("action","grant")}
                  <label>{label}<select name="{field}" required><option value="">선택하세요</option>{items}</select></label>
                  <p>{hint}</p>""","열람 허용")
            content = '<p><strong id="access-name"></strong> 계정에 허용할 범위를 선택하세요.</p>'
            if choices:
                content += """<div class="scope-choice"><label><input type="radio" name="scope" value="folder" checked>폴더만</label>
                  <label><input type="radio" name="scope" value="project">프로젝트 전체</label></div>"""
                content += grant("folder","/settings/folder-access","공유 폴더",choices,"하위 폴더도 포함됩니다. 기존 프로젝트 전체 권한은 유지됩니다.")
            content += grant("project","/settings/access","프로젝트 전체",options,"이 프로젝트의 모든 폴더와 작업을 열람할 수 있습니다.")
            dialogs.append(dialog("add-access","열람 권한 추가",content))
        elif not projects:
            rows.append('<p>열람 권한을 지정하려면 먼저 <a href="/settings">프로젝트를 만드세요.</a></p>')
    else:
        empty = "발급한 토큰이 없습니다."
        action = '<button class="primary" data-dialog="new-token">＋ 토큰 발급</button>'
        dialogs.append(dialog("new-token","MCP 토큰 발급",form("/settings/token",f"""
              <label>에이전트 이름<input name="name" required maxlength="100" autofocus></label>
              <label>허용 프로젝트<select name="project" required><option value="">선택하세요</option><option value="create">프로젝트 생성 및 생성한 프로젝트에 등록</option>{options}</select></label>
              <p>선택한 권한으로 문서를 등록할 수 있습니다. 토큰은 한 번만 표시됩니다.</p>""","토큰 발급")))
        rows.append(f"""<details><summary>다른 PC에서 원격 MCP 연결하기</summary>
          <label>Streamable HTTP 주소<input readonly value="{h(app_origin)}/mcp"></label>
          <p>클라이언트에서 Bearer 인증을 선택하고 발급받은 토큰을 등록하세요.</p>
          <p>Codex CLI에서는 토큰을 환경 변수 DOCS_AGENT_TOKEN에 저장한 뒤 아래 명령을 실행하세요.</p>
          <pre class="source">codex mcp add devarchive --url "{h(app_origin)}/mcp" --bearer-token-env-var DOCS_AGENT_TOKEN</pre>
          </details>""")
        if not tokens:
            rows.append(f"<p>{empty}</p>")
        for token in tokens:
            inputs = hidden("name",token["name"])+hidden("revoke","1")
            remove = revoke("/settings/token", inputs, token["name"]+" · "+token["project"],"토큰 회수")
            rows.append(f"""<div class="token-row">{icon("key")}<strong>{h(token["name"])}</strong>
              <span>{h(token["project"])}</span>{remove}</div>""")
    return layout("프로젝트 및 권한",f"""<div class="manage">
      <div class="manage-head"><a href="/" aria-label="문서함으로">{icon("back")}</a><h1>프로젝트 및 권한</h1>{action}</div>
      <nav aria-label="관리 메뉴">{links}</nav>
      {"".join(rows) or f'<p>{empty}</p>'}{"".join(dialogs)}
      </div>""",user,csrf,folders=folders)
