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
    "clock": "M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0M12 7v5l4 2",
    "tasks": "M6 4H4v17h16V4h-3M8 2h8v5H8zM8 13l3 3 5-5",
    "diff": "M4 3h16v18H4zM9 8h6M12 5v6M9 16h6",
    "folder": "M2 5h7l2 2h11v13H2zM2 10h20",
    "project": "M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z",
    "trash": "M3 6h18M9 6V3h6v3M6 6l1 15h10l1-15M10 10v7M14 10v7",
    "settings": "M3 6h11m4 0h3M3 18h3m4 0h11M3 12h5m4 0h9M14 4h4v4h-4zM8 10h4v4H8zM6 16h4v4H6z",
    "back": "M20 12H4m7-7-7 7 7 7",
    "lines": "M3 4h18M3 9h18M3 14h18M3 19h18",
    "full": "M9 4H4v5m11-5h5v5M4 15v5h5m6 0h5v-5",
    "x": "m6 6 12 12M6 18 18 6",
}


def icon(name):
    return f'<svg class="glyph" viewBox="0 0 24 24" aria-hidden="true"><path d="{ICONS[name]}"/></svg>'


def upload_button():
    return f'<button class="primary add" data-dialog="uploads" aria-label="업로드">{icon("upload")}업로드</button>'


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
          <div class="admin-links">{admin}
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


def login(error=""):
    warning = f'<p role="alert" class="error">{h(error)}</p>' if error else ""
    return layout("로그인", f"""<section class="login"><h1>로그인</h1>{warning}
      <form class="stack" action="/login" method="post">
      <label>계정 <input name="username" required autocomplete="username"></label>
      <label>비밀번호 <input name="password" type="password" required autocomplete="current-password"></label>
      <button class="primary">로그인</button></form></section>""")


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
      <label>등록 방식<select id="mode"><option value="file">파일 올리기 · HTML, 소스, ZIP</option>
      <option value="folder">폴더 올리기 · 경로 유지</option>{version}</select></label>
      <label>저장 위치<select name="folder" required>{options}</select></label>
      <label id="single">파일 선택<input name="file" type="file" required></label>
      <label hidden id="multiple">폴더 선택<input name="sources" type="file" webkitdirectory multiple disabled></label>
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
      <a href="/documents/{did}">본문 열기</a><a href="/archive/editor?version={vid}">소스 편집 및 비교</a>
      <a href="/documents/{did}#versions">버전 이력</a><a href="/documents/{did}#details">상세 정보</a>
      <a href="/versions/{vid}/original" download>원본 다운로드</a></template></td></tr>"""


def document(user, csrf, doc, version, versions, files, preview, viewer_origin, folders, notes, actions, pane=False):
    history = "".join(
        f'<li><a href="/documents/{doc["id"]}?version={row["id"]}">버전 {row["n"]}</a>'
        f' <time datetime="{h(row["created"])}Z" data-utc>{h(row["created"])} UTC</time> {h(row["author"])}</li>'
        for row in versions)
    assets = "".join(f'<li><a href="/versions/{version["id"]}/file?{urlencode({"name": row["name"]})}">{h(row["name"])}</a></li>'
                     for row in files)
    edit = f"""<details><summary>제목 또는 폴더 변경</summary><form class="stack" method="post" action="/documents/{doc["id"]}/edit">
      {hidden("csrf", csrf)}<label>제목 <input name="title" required maxlength="160" value="{h(doc["title"])}"></label>
      <label>폴더 <select name="folder">{''.join(f'<option value="{f["id"]}" {"selected" if f["id"] == doc["folder_id"] else ""}>{h(f["path"] or "최상위")}</option>' for f in folders if f["project_id"] == doc["project_id"])}</select></label>
      <button>저장</button></form></details>""" if user["admin"] else ""
    work_log = '<section class="resume"><h2>이 버전의 작업 기록</h2>' + "".join(map(record, notes)) + "</section>" if notes else ""
    actions, source = actions
    did, vid = doc["id"], version["id"]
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
    body = source or f"""<div class="rendered" data-doc="{did}">{"" if pane else controls}
      <div class="viewport"><div class="sheet"><iframe class="preview" title="{h(doc["title"])} 미리보기" src="{h(preview)}"
      data-origin="{h(viewer_origin)}" sandbox="allow-scripts" referrerpolicy="no-referrer"></iframe></div></div></div>
      """
    tabs = "".join(f'<button data-tab="{key}" aria-pressed="{str(key=="body").lower()}">{caption}</button>'
                   for key,caption in (("body","본문"),("source","소스"),("versions","버전 이력"),("details","상세 정보")))
    panels = f"""<div class="doc-tabs">{tabs}<a href="/archive/editor?version={vid}">편집·비교</a></div>
      <div data-panel="body">{body}</div>
      <pre class="source" data-panel="source" data-src="/versions/{vid}/source" hidden></pre>
      <section data-panel="versions" hidden><h2>버전 이력</h2><ul>{history}</ul></section>
      <section data-panel="details" hidden><h2>{h(doc["title"])}</h2>
      {breadcrumbs(doc["project_id"],doc["project"],doc["path"],folders)}
      <p>{h(version["filename"])} · v{version["n"]} · {h(version["author"])}</p>
      <h2>파일 목록</h2><ul>{assets}</ul>{work_log}</section>"""
    if pane:
        return f"""<div class="pane-head"><button id="close-pane" aria-label="목록으로 돌아가기">{icon("back")}</button>
          <strong class="filename">{h(doc["title"])}</strong>
          <a href="/documents/{did}?version={vid}" title="문서 열기" aria-label="문서 열기">{icon("full")}</a></div>{panels}"""
    exit_button = '<button id="exit" class="source-exit" hidden>종료</button>'
    return layout(doc["title"], f'<article class="document reading-page">{tools}{panels}{exit_button}</article>',
                  user, csrf, folders=folders, active=doc["folder_id"], doc=doc, reader=True)


def settings(user, csrf, projects, readers, grants, tokens, folders, scoped):
    options = "".join(f'<option value="{p["id"]}">{h(p["name"])}</option>' for p in projects)
    folder = f"""<section><h2>폴더 만들기</h2><form class="stack" action="/folder" method="post">
    {hidden("csrf", csrf)}<label>프로젝트 <select name="project" required>{options}</select></label>
    <label>폴더 경로 <input name="path" required placeholder="01 작업 기록"></label><button class="primary">폴더 만들기</button>
    </form></section>""" if options else ""
    people = "".join(f'<option value="{reader["id"]}">{h(reader["name"])}</option>' for reader in readers)
    add = f"""<form class="stack" action="/settings/access" method="post">{hidden("csrf", csrf)}{hidden("action","grant")}
    <label>계정 <select name="user" required>{people}</select></label>
    <label>프로젝트 <select name="project" required>{options}</select></label>
    <button>열람 허용</button></form>""" if people and options else ""
    entries = "".join(f"""<li><form class="links" action="/settings/access" method="post">
    {hidden("csrf", csrf)}{hidden("action","revoke")}{hidden("user", g["user_id"])}{hidden("project", g["project_id"])}
    <span>{h(g["user"])} / {h(g["project"])}</span><button>열람 권한 회수</button></form></li>""" for g in grants)
    access = f"""<section><h2>읽기 전용 계정</h2><form class="stack" action="/settings/users" method="post">
    {hidden("csrf", csrf)}<label>계정 이름 <input name="name" required maxlength="120" autocomplete="off"></label>
    <label>초기 비밀번호 <input name="password" type="password" required minlength="12" maxlength="512" autocomplete="new-password"></label>
    <button class="primary">계정 만들기</button></form></section>
    <section><h2>프로젝트 열람 권한</h2>{add}{f'<ul>{entries}</ul>' if entries else '<p>등록된 열람 권한이 없습니다.</p>'}</section>"""
    choices = "".join(f'<option value="{f["id"]}">{h(f["project"])} / {h(f["path"])}</option>' for f in folders if f["path"])
    if people:
        access += '<section><h2>폴더별 열람 권한</h2><p>하위 폴더도 포함됩니다. 폴더만 공유하려면 해당 계정의 프로젝트 전체 권한을 회수하세요. 두 권한은 독립적으로 유지됩니다.</p>'
        if choices:
            access += f"""<form class="stack" action="/settings/folder-access" method="post">
            {hidden("csrf",csrf)}{hidden("action","grant")}<label>계정<select name="user">{people}</select></label>
            <label>공유 폴더<select name="folder">{choices}</select></label><button>폴더 열람 허용</button></form>"""
        for grant in scoped:
            access += f"""<form class="toolbar" action="/settings/folder-access" method="post">{hidden("csrf",csrf)}
            {hidden("action","revoke")}{hidden("user",grant["user_id"])}{hidden("folder",grant["folder_id"])}
            {h(grant["user"])} / {h(grant["project"])} / {h(grant["path"])}<button>폴더 권한 회수</button></form>"""
        access += '</section>'
    agents = "".join(f"""<li><form method="post" class="links" action="/settings/token">
    {hidden("csrf", csrf)}{hidden("name", token["name"])}{hidden("revoke", "1")}
    {h(token["name"])} / {h(token["project"])} <button>토큰 회수</button></form></li>""" for token in tokens)
    if options:
        access += f"""<section><h2>MCP 에이전트</h2><form class="stack" action="/settings/token" method="post">
        {hidden("csrf", csrf)}<label>에이전트 이름<input name="name" required maxlength="100"></label>
        <label>허용 프로젝트<select name="project">{options}</select></label><button>토큰 발급</button></form><ul>{agents}</ul></section>"""
    return layout("프로젝트 관리", f"""<div class="settings"><a href="/">문서함으로</a><h1>프로젝트 관리</h1>
    <section><h2>프로젝트 만들기</h2><form class="stack" action="/project" method="post">
    {hidden("csrf", csrf)}<label>프로젝트 이름 <input name="name" maxlength="120" required></label>
    <button class="primary">프로젝트 만들기</button></form></section>{folder}{access}</div>""", user, csrf, folders=folders)
