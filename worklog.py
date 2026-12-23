"""Standalone work journal shared by the web UI and MCP."""
import calendar
import csv
import io
import re
from itertools import groupby
from datetime import date, datetime, timedelta, timezone
from urllib.parse import urlencode

from pages import h, hidden, icon
from storage import normalize

LIMIT = 20
KST = timezone(timedelta(hours=9))
FIELDS = {"title":"제목", "done":"업무 내용", "verification":"검증 결과", "next":"다음 할 일"}
CATEGORIES = {"common":"공통", "other":"기타"}
FROM = " FROM worklogs w LEFT JOIN library_projects p ON p.id=w.project_id"
SELECT = """SELECT w.id,day AS date,title,done,verification,next,author,source,revision,
    p.id AS project, p.name AS project_name, CASE WHEN p.id IS NULL THEN category END AS category,
    datetime(created,'+9 hours') AS recorded""" + FROM


def classification(data):
    if data.get("project") and data.get("category"):
        raise ValueError("프로젝트와 공통·기타 중 하나만 선택하세요.")
    if "category" in data and data["category"] is not None and data["category"] not in CATEGORIES:
        raise ValueError("분류를 확인하세요.")
    return str(data.get("project") or data.get("category") or data.get("group") or "")


def day_of(value):
    if not value:
        return datetime.now(KST).date().isoformat()
    try:
        if date.fromisoformat(value).isoformat() == value:
            return value
    except ValueError:
        pass
    raise ValueError("업무일은 YYYY-MM-DD 형식으로 입력하세요.")


def link(**params):
    query = urlencode({key: value for key, value in params.items() if value})
    return "/worklog" + ("?" + query if query else "")


def save(con, data, author, token=None):
    if "date" in data and not data["date"]:
        raise ValueError("업무일을 입력하세요.")
    day = day_of(data.get("date"))
    group = classification(data) or "common"
    project, category = None, group
    if group not in CATEGORIES:
        # If a project is purged, keep its journal entries under 기타.
        project, category = int(group), "other"
        if not 0 < project < 2**63 or not con.execute("SELECT 1 FROM library_projects WHERE id=?", (project,)).fetchone():
            raise ValueError("프로젝트를 확인하세요.")
    values = []
    for key, label in FIELDS.items():
        value = data.get(key, "").strip()
        maximum = 150 if key == "title" else 6000
        if (key in ("title", "done") and not value) or len(value) > maximum or "\0" in value:
            raise ValueError(f"{label} 항목을 확인하세요. 최대 {maximum}자입니다.")
        values.append(value)
    if data.get("entry"):
        entry = int(data["entry"])
        if not 0 < entry < 2**63:
            raise ValueError("일지 번호를 확인하세요.")
        # Admin edits may contain private information not provided by the original token.
        result = con.execute("""UPDATE worklogs SET day=?,title=?,done=?,verification=?,next=?,
            project_id=?,category=?,token_hash=NULL, revision=revision+1 WHERE id=? AND revision=?""",
            (day,*values,project,category,entry,data.get("revision")))
        if not result.rowcount:
            raise ValueError("이미 변경된 일지입니다. 새로고침 후 다시 확인하세요.")
    else:
        entry = con.execute("""INSERT INTO worklogs(day,title,done,verification,next,author,source,token_hash,project_id,category)
            VALUES(?,?,?,?,?,?,?,?,?,?)""", (day,*values,author,"MCP" if token else "웹",token,project,category)).lastrowid
    return {"id":entry, "date":day, "project":project, "category":None if project else category, "revision":int(data["revision"])+1 if data.get("entry") else 1, "url":link(entry=entry)}


def delete(con, data):
    result = con.execute("DELETE FROM worklogs WHERE id=? AND revision=?", (data.get("entry"),data.get("revision")))
    if not result.rowcount:
        raise ValueError("이미 변경되거나 삭제된 일지입니다. 새로고침 후 다시 확인하세요.")


def period(params):
    day, start, end = (day_of(params[k]) if params.get(k) else "" for k in ("date","start_date","end_date"))
    if day and (start or end):
        raise ValueError("업무일과 기간 중 하나만 지정하세요.")
    if start and end and start > end:
        raise ValueError("시작일은 종료일보다 늦을 수 없습니다.")
    return day, start, end


def filters(con, query, group, token=None, dates=()):
    clauses, args = [], []
    if token and not token["admin"]:
        clauses.append("token_hash=?")
        args.append(token["hash"])
        clauses.append("""(w.project_id IS NULL OR p.id=? OR p.id IN
            (SELECT project_id FROM token_projects WHERE token_hash=?))""")
        args.extend((token["project_id"],token["hash"] if token["project_id"] is None else None))
    for op, stamp in zip(("=",">=","<="),dates):
        if stamp:
            clauses.append("day"+op+"?")
            args.append(stamp)
    if group in CATEGORIES:
        clauses.append("p.id IS NULL AND category=?")
        args.append(group)
    elif group:
        clauses.append("p.id=?")
        args.append(group)
    if query:
        if len(query) > 150:
            raise ValueError("검색어는 150자 이내로 입력하세요.")
        con.create_function("fold_text", 1, normalize)
        clauses.append("instr(fold_text(coalesce(p.name,CASE category WHEN 'common' THEN '공통' ELSE '기타' END)||char(10)||title||char(10)||done||char(10)||verification||char(10)||next||char(10)||author),?)>0")
        args.append(normalize(query))
    return clauses, args


def where(clauses):
    return " WHERE " + " AND ".join(clauses) if clauses else ""


def records(con, params, token=None):
    clauses, args = filters(con, params.get("query","").strip(), classification(params), token, period(params))
    if params.get("entry"):
        entry = int(params["entry"])
        if not 0 < entry < 2**63:
            raise ValueError("일지 번호를 확인하세요.")
        clauses.append("w.id=?")
        args.append(entry)
    condition = where(clauses)
    grouped = params.get("view") == "grouped"
    exporting = params.get("operation") == "export_worklogs"
    order = " ORDER BY day DESC,p.id IS NULL,p.position NULLS LAST,p.name,p.id,category,w.id DESC"
    if token is None:
        return con.execute(SELECT + condition + order,args)
    if not (grouped or exporting):
        order = " ORDER BY day DESC,w.id DESC"
    page = int(params.get("page", 1))
    if not 1 <= page <= (2**63-1)//LIMIT:
        raise ValueError("페이지 번호를 확인하세요.")
    total = con.execute("SELECT count(*)" + FROM + condition,args).fetchone()[0]
    rows = con.execute(SELECT + condition + order + " LIMIT ? OFFSET ?", (*args,LIMIT,(page-1)*LIMIT))
    result = {"total":total,"page":page,"has_more":page*LIMIT < total}
    if exporting:
        result["content"] = export(rows, params["format"], header=page==1)
    elif grouped:
        result["groups"] = [{"date":stamp,"project":pid,"category":category,
                             "project_name":name,"items":[dict(row) | timeline(row["done"]) for row in entries]}
                            for (stamp,pid,category,name),entries in groupby(rows, group_key)]
    else:
        result["items"] = [dict(r) for r in rows]
    return result


def group_key(row):
    return row["date"],row["project"],row["category"],row["project_name"]


CLOCK = r"(?:[01]?\d|2[0-3]):[0-5]\d"
TIMED = re.compile(rf"({CLOCK}(?:\s*[~–-](?:\s*{CLOCK})?)?)\s+(.+)")


def timeline(done):
    """Recognize only explicit line prefixes. The stored text remains the edit source."""
    activities, as_of = [], ""
    for line in done.splitlines():
        text = re.sub(r"^[-*•]\s+", "", line.strip())
        if not text:
            continue
        if not activities and not as_of and (match := re.fullmatch(rf"({CLOCK})\s*기준",text)):
            as_of = match[1]
            continue
        match = TIMED.fullmatch(text)
        stamp, body = match.groups() if match else ("",text)
        activities.append({"time":stamp.strip(),"text":body.strip()})
    return {"as_of":as_of,"activities":activities}


def export(rows, fmt, header=True):
    if fmt not in ("md","csv"):
        raise ValueError("내보내기 형식을 확인하세요.")
    out = io.StringIO(newline="")
    if fmt == "csv":
        writer = csv.writer(out)
        if header:
            writer.writerow(["업무일","프로젝트","제목","업무 내용","검증 결과","다음 할 일","작성자","출처","기록 시각(KST)","일지 ID"])
        def safe(value):
            text = str(value)
            return "'" + text if text.lstrip().startswith(("=","+","-","@","＝","＋","－","＠")) else text
        for row in rows:
            name = row["project_name"] or CATEGORIES[row["category"]]
            writer.writerow(map(safe,(row["date"],name,*(row[k] for k in FIELDS),
                                      row["author"],row["source"],row["recorded"],row["id"])))
    else:
        def md(text):
            return re.sub(r"([\\!*_>\[\]~|`])", r"\\\1", text.replace("&","&amp;").replace("<","&lt;"))
        if header:
            out.write("# 업무일지\n\n")
        for (stamp,_,category,name), entries in groupby(rows, group_key):
            out.write(f"## {stamp} · {md(name or CATEGORIES[category])}\n\n")
            for row in entries:
                out.write(f"### {md(row['title'])}\n\n")
                info = timeline(row["done"])
                if info["as_of"]:
                    out.write(f"{info['as_of']} 기준\n\n")
                for item in info["activities"]:
                    clock = f"**{item['time']}** " if item["time"] else ""
                    out.write(f"- {clock}{md(item['text'])}\n")
                for key in ("verification","next"):
                    if row[key]:
                        out.write(f"\n**{FIELDS[key]}**\n\n")
                        for line in row[key].splitlines():
                            out.write(f"- {md(line)}\n")
                out.write(f"\n{md(row['author'])} · {md(row['source'])} · {row['recorded']} KST · ID {row['id']}\n\n")
    return out.getvalue()


def month(con, day, query, group):
    selected = date.fromisoformat(day)
    clauses, args = filters(con, query, group)
    clauses.append("day BETWEEN ? AND ?")
    args.extend([day[:8]+"01",day[:8]+"31"])
    counts = dict(con.execute("SELECT day,count(*)"+FROM+where(clauses)+" GROUP BY day",args))
    def cell_link(target, label, title, current=False):
        attrs = ' aria-current="date"' if current else ""
        url = link(view="calendar",date=target,query=query,group=group)
        return f'<a href="{h(url)}" aria-label="{title}"{attrs}>{label}</a>'

    def move(delta):
        year, index = divmod(selected.year*12+selected.month-1+delta,12)
        if not 1 <= year <= 9999:
            return "<span></span>"
        first = date(year,index+1,1).isoformat()
        return cell_link(first,"‹" if delta<0 else "›","이전 달" if delta<0 else "다음 달")

    cells = "".join(f"<b>{wd}</b>" for wd in "일월화수목금토")
    for n in calendar.Calendar(6).itermonthdays(selected.year, selected.month):
        if not n:
            cells += "<span></span>"
            continue
        target = f"{day[:8]}{n:02}"
        count = counts.get(target,0)
        badge = f'<small>{count}건</small>' if count else ""
        cells += cell_link(target,f'{n}{badge}',f"{target} {count}건",target==day)
    return f"""<section class="wl-month" aria-label="월간 업무일지">
      <div>{move(-1)}<strong>{selected.year}년 {selected.month}월 · {sum(counts.values())}건</strong>{move(1)}</div>
      <div class="wl-grid">{cells}</div>
      {cell_link(day_of(None),"오늘로 이동","오늘로 이동")}</section>"""


def card(item):
    info = timeline(item["done"])
    lines = []
    for activity in info["activities"]:
        clock = f'<span class="wl-time">{h(activity["time"])}</span>' if activity["time"] else ""
        lines.append(f'<li>{clock}<span>{h(activity["text"])}</span></li>')
    cutoff = f'<small>{info["as_of"]} 기준</small>' if info["as_of"] else ""
    details = "".join(f'<div class="wl-{key}"><b>{icon(symbol)}{FIELDS[key]}</b>'
                      f'<p data-field="{key}">{h(item[key])}</p></div>'
                      for key,symbol in (("verification","tasks"),("next","next")) if item[key])
    edited = " · 수정됨" if item["revision"] > 1 else ""
    return f"""<article class="wl-entry" data-group="{item['project'] or item['category']}" data-id="{item['id']}" data-revision="{item['revision']}" data-day="{item['date']}">
      <h3><a data-field="title" href="{link(entry=item['id'])}">{h(item['title'])}</a>{cutoff}</h3>
      <ul class="wl-lines" data-field="done" data-raw="{h(item['done'])}">{"".join(lines)}</ul>
      {details}
      <div class="wl-meta"><span>{h(item['source'])} · {h(item['author'])} · 등록 {item['recorded'][11:16]}{edited}</span>
      <button data-dialog="wl-editor" aria-label="{h(item['title'])} 수정">수정</button></div></article>"""


def editor(csrf, day, view, options):
    hints = {"done":"한 줄에 한 항목씩 입력하세요. 예) 09:00~10:30 검색 조건 개선",
             "verification":"확인한 결과와 미검증 범위","next":"남은 일 또는 후속 조치"}
    inputs = "".join(f'<label>{label}<textarea name="{key}" rows="{4 if key=="done" else 2}" maxlength="6000"'
                     f'{" required" if key=="done" else ""} placeholder="{hints[key]}"></textarea></label>'
                     for key,label in FIELDS.items() if key!="title")
    return f"""<dialog id="wl-editor" aria-labelledby="wl-title">
      <div class="section-head"><h2 id="wl-title">업무일지 작성</h2><button data-close aria-label="닫기">×</button></div>
      <form class="stack" method="post" action="/worklog">{hidden("csrf",csrf)}{hidden("view",view)}
      {hidden("entry","")}{hidden("revision","")}
      <div class="wl-fields"><label>업무일<input type="date" name="date" value="{day}" required></label>
      <label>프로젝트<select name="group">{options}</select></label></div>
      <label>제목<input name="title" maxlength="150" required autofocus></label>{inputs}
      <div class="wl-actions"><button class="primary">저장</button>
      <button formaction="/worklog/delete" formnovalidate hidden>삭제</button></div></form></dialog>"""


def project_nav(con, groups, selected, conditions, view):
    clauses, args = filters(con,conditions["query"],"",dates=period(conditions))
    counts = dict(con.execute("SELECT coalesce(cast(p.id AS text),category) AS label,count(*)" +
                              FROM + where(clauses) + " GROUP BY label",args))
    counts[""] = sum(counts.values())
    names = {"":"전체", **{k:v for k,v in groups.items() if k not in CATEGORIES}, **CATEGORIES}
    links = []
    for key,label in names.items():
        active = ' aria-current="page"' if key == selected else ""
        target = link(view=view,**(conditions | {"group":key}))
        links.append(f'<a href="{h(target)}"{active}>{h(label)} <b>{counts.get(key,0)}</b></a>')
    return '<nav class="wl-projects" aria-label="프로젝트별 보기">' + "".join(links) + '</nav>'


def export_dialog(conditions, label):
    query = "".join("&amp;" + h(urlencode({k:v})) for k,v in conditions.items() if v)
    return f"""<dialog id="wl-export" aria-labelledby="wl-export-title">
      <div class="section-head"><h2 id="wl-export-title">업무일지 내보내기</h2><button data-close aria-label="닫기">×</button></div>
      <p>{h(label)}</p>
      <a href="/worklog/export?format=md{query}" download>{icon("journal")}Markdown 보고서 (.md){icon("download")}</a>
      <a href="/worklog/export?format=csv{query}" download>{icon("list")}Excel용 표 (.csv){icon("download")}</a></dialog>"""


def page(con, csrf, params):
    view = "calendar" if params.get("view") == "calendar" else ""
    query = params.get("query","").strip()
    day, start, end = period(params)
    if view:
        day = day or start or end or day_of(None)
        start = end = ""
    entry = params.get("entry") if not view else None
    group = params.get("group","")
    conditions = dict(date=day,start_date=start,end_date=end,query=query,entry=entry,group=group)
    groups = dict(CATEGORIES)
    groups.update((str(p["id"]),p["name"]) for p in con.execute("SELECT id,name FROM library_projects ORDER BY position NULLS LAST,name"))
    if group and group not in groups:
        raise ValueError("프로젝트를 확인하세요.")
    options = "".join(f'<option value="{key}"{" selected" if key==group else ""}>{h(label)}</option>'
                      for key,label in groups.items())
    grid = month(con,day,query,group) if view else ""
    rows = records(con,conditions)
    sections = []
    total = 0
    for stamp, daily in groupby(rows, lambda r: r["date"]):
        blocks = []
        size = 0
        for key, entries in groupby(daily, lambda r: str(r["project"] or r["category"])):
            cards = [card(row) for row in entries]
            size += len(cards)
            symbol = "project" if key not in CATEGORIES else "journal"
            blocks.append(f"""<details class="wl-group" open><summary>{icon(symbol)}
              {h(groups[key])} <small>{len(cards)}건</small></summary>{"".join(cards)}</details>""")
        total += size
        weekday = "월화수목금토일"[date.fromisoformat(stamp).weekday()]
        sections.append(f'<section class="wl-day"><h2>{icon("calendar")}{stamp} ({weekday}) <small>{size}건</small></h2>'
                        f'<div class="wl-cards">{"".join(blocks)}</div></section>')
    items = "".join(sections)
    if not items:
        message = "검색 결과가 없습니다." if query else "해당 일지를 찾을 수 없습니다." if entry else "등록된 업무일지가 없습니다."
        items = f'<p class="wl-empty">{message}</p>'
    def tab(mode, label, glyph):
        active = ' aria-current="page"' if mode==view and not entry else ""
        url = link(view=mode,query=query,date=(day or start or end) if mode else "",group=group)
        return f'<a href="{h(url)}"{active}>{icon(glyph)}{label}</a>'
    reset = '<a href="/worklog">전체 보기</a>' if any(conditions.values()) else ""
    toggle = '<button id="wl-toggle" aria-expanded="true">모두 접기</button>' if total>1 else ""
    scope = "일지 상세" if entry else day or (f"{start or '처음'} ~ {end or '마지막'}" if start or end else "전체 기간")
    label = f'{scope} · {groups.get(group,"전체 프로젝트")} · {total}건'
    dates = (f'<input aria-label="업무일" type="date" name="date" value="{day}">' if view else
             f'<input aria-label="시작일" type="date" name="start_date" value="{day or start}"> ~ '
             f'<input aria-label="종료일" type="date" name="end_date" value="{day or end}">')
    return f"""<section class="wl">
      <div class="wl-actions"><h1>업무일지</h1>
      <button data-dialog="wl-export" {"disabled" if not total else ""}>{icon("download")}내보내기</button><button class="primary" data-dialog="wl-editor">＋ 일지 작성</button></div>
      <div class="wl-toolbar"><nav aria-label="업무일지 보기">{tab("","목록","list")}{tab("calendar","캘린더","calendar")}</nav>
      <form action="/worklog" role="search" aria-label="업무일지 검색">{hidden("view",view)}
      {hidden("group",group)}
      <input type="search" name="query" aria-label="일지 검색어" value="{h(query)}" placeholder="프로젝트, 제목, 내용 검색" maxlength="150">
      <span class="wl-dates">{dates}</span><button aria-label="검색">{icon("search")}</button></form></div>
      {project_nav(con,groups,group,conditions,view) if not entry else ""}
      <div class="wl-layout">{grid}<div class="wl-results">
      <div class="wl-count">{h(label)} {reset}{toggle}</div>
      {items}</div></div>
      {export_dialog(conditions, label + (f" · 검색어 “{query}”" if query else ""))}
      {editor(csrf,day or (start if start==end else "") or day_of(None),view,options)}</section>"""
