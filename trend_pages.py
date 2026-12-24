import base64
import calendar
import json
import re
from datetime import date, datetime
from pathlib import Path
from urllib.parse import urlencode

import trending
import trend_translate
from pages import h, hidden, icon, page_html
from trending import PERIODS


def url(day, period="daily", tab="rank", repo=""):
    params = {"day": day}
    if period != "daily":
        params["period"] = period
    if tab != "rank":
        params["tab"] = tab
    if repo:
        params["repo"] = repo
    return "/trending?" + urlencode(params)


def watch(con, uid, values):
    repo = values.get("repo", "").strip()
    if not trending.SLUG.fullmatch(repo):
        raise ValueError("저장소를 소유자/저장소 형식으로 입력하세요.")
    day = date.fromisoformat(values["day"]).isoformat() if values.get("day") else ""
    period = values.get("period", "daily")
    tab = values.get("tab", "watch")
    if values.get("remove"):
        con.execute("DELETE FROM trend_watch WHERE user_id=? AND repo=?", (uid, repo))
    else:
        try:
            trending.track(repo, datetime.now(trending.KST).date().isoformat())
        except (OSError, ValueError, KeyError, TypeError):
            if not con.execute("SELECT 1 FROM trend_rows WHERE repo=?", (repo,)).fetchone():
                return url(day, tab="watch") + "&failed=1"
        con.execute("INSERT OR IGNORE INTO trend_watch VALUES(?,?)", (uid, repo))
    return url(day, period, tab) + ("#repo-" + period + "-" + repo if tab == "rank" else "")


def star(repo, selected, csrf, day, period, tab):
    label = "관심 해제" if selected else "관심 등록"
    return f"""<form action="/trending/watch" method="post">{hidden("csrf", csrf)}{hidden("repo", repo)}
        {hidden("day", day)}{hidden("period", period)}{hidden("tab", tab)}{hidden("remove", "1" if selected else "")}
        <button class="tn-star" title="{label}" aria-label="{h(repo)} {label}" aria-pressed="{str(selected).lower()}">
        {icon("star")}</button></form>"""


def month_grid(day, days, period, tab, repo):
    selected = date.fromisoformat(day)
    months = sorted({d[:7] for d in days})
    index = months.index(day[:7])
    def step(offset, label, arrow):
        if not 0 <= index + offset < len(months):
            return "<span></span>"
        target = max(d for d in days if d.startswith(months[index+offset]))
        return f'<a aria-label="{label}" href="{h(url(target, period, tab, repo))}">{arrow}</a>'

    cells = "".join(f"<b>{weekday}</b>" for weekday in "일월화수목금토")
    for n in calendar.Calendar(6).itermonthdays(selected.year, selected.month):
        value = f"{day[:8]}{n:02}"
        if value in days:
            active = ' aria-current="date"' if value == day else ""
            cells += f'<a href="{h(url(value, period, tab, repo))}" aria-label="{value}"{active}>{n}</a>'
        else:
            cells += f'<span>{n or ""}</span>'
    return f"""<details class="tn-calendar" open><summary>날짜 선택 · {day}</summary>
      <div class="tn-month">{step(-1,"이전 기록 월","‹")}<strong>{selected.year}년 {selected.month}월</strong>{step(1,"다음 기록 월","›")}</div>
      <div class="tn-grid">{cells}</div><a class="tn-last" href="{h(url(max(days),period,tab,repo))}">최근 수집일로 이동</a></details>"""


def ranks(con, day, period, *, offline=False):
    if not offline:
        return con.execute("SELECT * FROM trend_rows WHERE day=? AND period=? ORDER BY rank",(day,period)).fetchall()
    return con.execute("""SELECT r.*,g.info,g.image,i.jpeg FROM trend_rows r
        LEFT JOIN trend_guides g ON g.repo=r.repo AND g.day=r.day LEFT JOIN trend_images i ON i.id=g.image
        WHERE r.day=? AND r.period=? ORDER BY r.rank""",(day,period)).fetchall()


def link(repo):
    return f'<a class="tn-name" href="https://github.com/{h(repo)}" target="_blank" rel="noopener noreferrer">{h(repo)}</a>'


def external(href, label, korean=None):
    return f'<a href="{h(href)}" target="_blank" rel="noopener noreferrer">{localized(label,korean)} ↗</a>'


def localized(text,korean):
    if not korean or text not in korean:
        return h(text)
    return (f'<span class="tn-ko" lang="ko">{h(korean[text])}</span>'
            f'<span class="tn-en" lang="en">{h(text)}</span>')


def guide(row,korean, *, opened=False):
    info = json.loads(row["info"]) if row["info"] else {}
    sections = info.get("sections",{})
    source = f'https://github.com/{row["repo"]}#readme'
    links = [external(source,"README")]
    if info.get("source",source) != source:
        links.append(external(info["source"],"한국어 README"))
    links.extend(external(href,label,korean) for href,label in info.get("links",[]))
    dependencies = ""
    if info.get("dependents"):
        names = "".join(external("https://github.com/"+name,name) for name in info["dependents"])
        ref = external(f'https://github.com/{row["repo"]}/network/dependents',"GitHub 의존성 목록")
        dependencies = f'<div class="tn-used"><b>의존 관계가 있는 공개 저장소</b><div class="tn-sources">{names}</div>{ref}</div>'
    intro = [item["text"] for item in sections.get("intro",[])]
    if info.get("source",source) != source and not intro and sections.get("features"):
        first = sections["features"][0]
        if not first["code"] and re.search("[가-힣]",first["text"]):
            intro.append(first["text"])
    if row["detail"] and row["detail"] not in intro:
        intro.insert(1 if intro and re.search("[가-힣]",intro[0]) else 0,row["detail"])
    lead = "".join(f"<p>{localized(text,korean)}</p>" for text in intro[:2])
    photo = ""
    if row["image"]:
        src = ("data:image/jpeg;base64,"+base64.b64encode(row["jpeg"]).decode()
               if row["jpeg"] else "/trending/image/"+row["image"])
        photo = f"""<a href="{h(info['image'])}" target="_blank" rel="noopener noreferrer" class="tn-photo">
            <img src="{src}" loading="lazy" alt="{h(info['alt'] or row['repo']+' README 이미지')}"></a>"""
    panels = []
    labels = []
    for key,label in (("cases","README 도입 사례"),("examples","활용 예시"),("usage","사용법"),
                      ("install","설치·준비"),("features","기능·구성")):
        if key not in sections:
            continue
        body = ""
        heading = ""
        for block in sections[key]:
            if key=="features" and block["text"] in intro[:2]:
                continue
            if block["heading"] and block["heading"] != heading:
                heading = block["heading"]
                body += f'<h4>{localized(heading,korean)}</h4>'
            if block["code"]:
                body += f'<pre tabindex="0"><code>{h(block["text"])}</code></pre>'
            else:
                ref = " " + external(block["link"],"참고") if block["link"] else ""
                body += f'<p>{localized(block["text"],korean)}{ref}</p>'
        if not body:
            continue
        labels.append(label)
        opened = " open" if not panels else ""
        panels.append(f'<details class="tn-panel"{opened}><summary>{label}</summary>{body}</details>')
    if dependencies:
        labels.append("사용 저장소")
    hint = " · ".join(labels[:3]) or "저장소 소개"
    switch = ""
    if korean and any(s in korean for s in trend_translate.sources([row])):
        switch = ('<div class="tn-language"><span>한국어 자동 번역</span>'
                  '<label><input type="checkbox"> 영어 원문 보기</label></div>')
    return f"""<details class="tn-detail"{" open" if opened else ""}><summary>자세히 보기 <span>{hint}</span></summary>{switch}
      <div class="tn-overview">{photo}<div>{lead}</div></div>
      {"".join(panels)}{dependencies}<div class="tn-sources">{"".join(links)}</div></details>"""


def guide_page(con,row):
    korean = trend_translate.cached(con,trend_translate.sources([row]))
    return page_html(row["repo"], f"""<body><main class="tn tn-file"><h1>{link(row["repo"])}</h1>
        {guide(row,korean,opened=True)}</main></body>""")


def badge(row):
    fields = [row["category"]]
    if row["lang"] and row["lang"] != row["category"]:
        fields.append(row["lang"])
    return h(" · ".join(fields))


def cards(con, rows, watching=(), csrf=""):
    if not csrf:
        korean = trend_translate.cached(con,trend_translate.sources(rows))
    html = []
    for r in rows:
        repo, day, period = r["repo"], r["day"], r["period"]
        follow = chart = ""
        if csrf:
            follow = star(repo, repo.lower() in watching, csrf, day, period, "rank")
            chart = f'<a class="tn-chartlink" href="{h(url(day, period, "history", repo))}" title="추이" aria-label="{h(repo)} 추이">{icon("trend")}</a>'
            query = urlencode(dict(day=day,period=period,repo=repo))
            detail = f"""<details class="tn-detail"><summary>자세히 보기</summary>
              <a class="tn-load" href="/trending/guide?{h(query)}">상세 정보 열기</a></details>"""
        else:
            detail = guide(r,korean)
        note = r["note"] or f'{r["repo"]}는 {PERIODS[period]} {r["rank"]}위로 이 기간에 별 {r["gain"]:,}개가 추가됐습니다.'
        html.append(f"""<article class="tn-card" id="repo-{period}-{repo}">
          <b class="tn-rank">{r["rank"]}</b>
          <div class="tn-body"><div class="tn-row">{link(repo)}<span>{badge(r)}</span></div>
          <p>{h(note)}</p><div class="tn-stats"><span>★ {r["stars"]:,}</span><b>+{r["gain"]:,} {PERIODS[period]}</b>
          <span>포크 {r["forks"]:,}</span>{chart}</div></div>{follow}{detail}</article>""")
    return "".join(html)


def export(con, snapshot):
    day = snapshot["day"]
    css = Path(__file__).with_name("trending.css").read_text(encoding="utf8")
    sections = "".join(f'<h2 id="{key}">{name} 순위</h2>' + cards(con, ranks(con, day, key, offline=True)) for key, name in PERIODS.items())
    jumps = "".join(f'<a href="#{key}">{name}</a>' for key, name in PERIODS.items())
    return f"""<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
      <title>GitHub 트렌딩 · {day}</title><style>{css}</style><main class="tn tn-file">
      <h1>GitHub 트렌딩 · {day}</h1><nav class="tn-tabs">{jumps}</nav><p class="tn-summary">{h(snapshot["summary"])}</p>{sections}</main></html>"""


def history(con, day, period, repo, rows):
    if not trending.SLUG.fullmatch(repo):
        previous = con.execute("SELECT max(day) FROM trend_days WHERE day<?", (day,)).fetchone()[0]
        if not previous:
            return '<p class="tn-empty">비교할 이전 수집일이 없습니다.</p>'
        before = {r["repo"].lower(): r["rank"] for r in ranks(con, previous, period)}
        body = ""
        for r in rows:
            name = r["repo"]
            last = before.get(name.lower())
            diff = last - r["rank"] if last else 0
            movement = "진입" if not last else "—" if not diff else f"↑ {diff}" if diff>0 else f"↓ {-diff}"
            body += f"""<tr><td><a href="{h(url(day,period,"history",name))}">{h(name)}</a></td>
                <td>{last or "—"}</td><td>{r["rank"]}</td><td>{movement}</td></tr>"""
        return f"""<h2>{previous} 대비 순위 변화</h2><table><thead><tr><th>저장소</th><th>이전</th>
            <th>현재</th><th>변동</th></tr></thead><tbody>{body}</tbody></table>"""
    timeline = con.execute("""SELECT d.day,r.rank,coalesce(c.stars,r.stars) stars,r.gain,c.tag
        FROM trend_days d LEFT JOIN trend_rows r ON r.day=d.day AND r.repo=? AND r.period=?
        LEFT JOIN trend_checks c ON c.repo=? AND c.day=d.day WHERE d.day<=? ORDER BY d.day DESC LIMIT 30""",
        (repo,period,repo,day)).fetchall()
    options = "".join(f'<option value="{h(r["repo"])}">' for r in rows)
    table = ""
    for t in timeline:
        rank = f'{t["rank"]}위' if t["rank"] else '순위 밖'
        stars = f'{t["stars"]:,}' if t["stars"] is not None else '—'
        gain = f'+{t["gain"]:,}' if t["gain"] is not None else '—'
        tag = f'<br>{h(t["tag"])}' if t["tag"] else ''
        table += f'<tr><td><a href="{h(url(t["day"], period))}">{t["day"]}</a>{tag}</td><td>{rank}</td><td>{stars}</td><td>{gain}</td></tr>'
    return f"""<a href="{h(url(day,period,"history"))}">← 전체 순위 변화</a>
        <form class="tn-row" action="/trending">{hidden("day",day)}{hidden("period",period)}{hidden("tab","history")}
        <input name="repo" value="{h(repo)}" list="tn-names" aria-label="추이 조회 저장소" required><datalist id="tn-names">{options}</datalist>
        <button>조회</button></form>
        <h2>{link(repo)}</h2><table><thead><tr><th>수집일</th><th>{PERIODS[period]} 순위</th><th>누적 별</th><th>기간 증가</th></tr></thead>
        <tbody>{table}</tbody></table>"""


def watchlist(con, watching, csrf, day, period):
    content = f"""<form class="tn-row" action="/trending/watch" method="post">{hidden("csrf",csrf)}{hidden("day",day)}
       <input name="repo" placeholder="소유자/저장소" aria-label="GitHub 저장소" maxlength="140" required><button>관심 등록</button></form>"""
    if not watching:
        return content + '<p class="tn-empty">순위에서 별표를 누르면 별 수와 최신 릴리스를 매일 확인합니다.</p>'
    for repo in watching.values():
        checks = con.execute("SELECT * FROM trend_checks WHERE repo=? ORDER BY day DESC LIMIT 2", (repo,)).fetchall()
        stats = "조회 대기 · 다음 수집 때 다시 확인합니다."
        if checks:
            latest = checks[0]
            change = ""
            if len(checks) > 1:
                change = f' ({latest["stars"] - checks[1]["stars"]:+,})'
                if latest["tag"] != checks[1]["tag"] and latest["tag"]:
                    change += " · 새 릴리스"
            tag = h(latest["tag"]) or "릴리스 없음"
            stats = f'★ {latest["stars"]:,}{change} · <a href="https://github.com/{repo}/releases" target="_blank" rel="noopener noreferrer">{tag}</a> · {latest["day"]} 확인'
        content += f"""<article class="tn-card">{star(repo,True,csrf,day,period,"watch")}
          <div class="tn-body">{link(repo)}<p>{stats}</p></div>
          <a class="tn-chartlink" href="{h(url(day,period,"history",repo))}" aria-label="{repo} 추이">{icon("trend")}</a></article>"""
    return content


def search(con, q, offset, selected_day, selected_period):
    # Show the latest matching chart per repository, preferring daily on ties.
    rows = con.execute("""WITH matches AS (
        SELECT r.day,r.period,r.rank,r.repo,r.lang,r.category,r.note,r.detail,k.korean,
            row_number() OVER (PARTITION BY r.repo ORDER BY r.day DESC,
                CASE r.period WHEN 'daily' THEN 1 WHEN 'weekly' THEN 2 ELSE 3 END) AS position
        FROM trend_rows r LEFT JOIN trend_ko k ON k.original=r.detail
        WHERE instr(lower(r.repo),lower(?1)) OR instr(lower(r.lang),lower(?1))
           OR instr(lower(r.category),lower(?1)) OR instr(lower(r.note),lower(?1))
           OR instr(lower(r.detail),lower(?1)) OR instr(lower(k.korean),lower(?1)))
        SELECT * FROM matches WHERE position=1 ORDER BY day DESC,rank,repo LIMIT 31 OFFSET ?2""",
        (q,offset)).fetchall()
    result = '<p>전체 수집일에서 검색했습니다. 저장소별로 가장 최근에 일치한 순위를 표시합니다.</p>'
    if not rows:
        result += '<p class="tn-empty">검색 결과가 없습니다. 다른 검색어를 입력해 보세요.</p>'
    for row in rows[:30]:
        day,period,repo = row["day"],row["period"],row["repo"]
        target = url(day,period) + f"#repo-{period}-{repo}"
        texts = [row["korean"], row["detail"], row["note"]]
        description = next((s for s in texts if s and q.casefold() in s.casefold()), None)
        if not description:
            description = row["korean"] or row["detail"] or row["note"]
        result += f"""<article class="tn-result"><div class="tn-row">{link(repo)}
            <span>{badge(row)}</span>
            <a href="{h(target)}">{day} · {PERIODS[period]} {row["rank"]}위</a></div>
            <p>{h(description)}</p></article>"""
    def more(start,label):
        target = url(selected_day,selected_period) + "&" + urlencode(dict(q=q,offset=start))
        return f'<a href="{h(target)}">{label}</a>'
    previous = more(max(0,offset-30),"← 이전") if offset else ""
    following = more(offset+30,"다음 →") if len(rows)>30 else ""
    return result + f'<div class="tn-row">{previous}{following}</div>'


def page(con, uid, csrf, params):
    revision = trending.revision
    days = {row[0] for row in con.execute("SELECT day FROM trend_days")}
    day = params.get("day")
    if day not in days or params.get("tab") == "watch":
        day = max(days, default="")
    tab = params.get("tab", "rank")
    period = params.get("period", "daily")
    if period not in PERIODS:
        period = "daily"
    watching = {r[0].lower(): r[0] for r in con.execute("SELECT repo FROM trend_watch WHERE user_id=? ORDER BY repo", (uid,))}
    tabs = {"rank":"트렌딩 순위", "history":"추이", "watch":f"관심 목록 {len(watching)}"}
    if tab not in tabs:
        tab = "rank"
    repo = params.get("repo", "") if tab == "history" else ""
    busy = trending.running.locked()
    message = "순위·상세 정보와 한국어 번역을 업데이트하고 있습니다." if busy else trending.notice if params.get("update") or "실패" in trending.notice else ""
    if params.get("failed"):
        message = "저장소를 확인할 수 없습니다. 이름과 GitHub 조회 제한을 확인하세요."
    collecting = f'data-collecting="{revision}"' if busy else ""
    feedback = f'<output role="status" {collecting}>{h(message)}</output>' if message else ""
    q = params.get("q","").strip()[:120] if tab == "rank" else ""
    download = f'<a class="tn-download" href="/trending/export?day={day}" download title="HTML 저장">{icon("download")} HTML</a>' if day and not q else ""
    header = f"""<div class="tn-head"><h1>GitHub 트렌딩</h1>{download}
      <form method="post" action="/trending/refresh">{hidden("csrf",csrf)}
      <button class="primary" {"disabled" if busy else ""}>{icon("refresh")} 지금 업데이트</button></form></div>{feedback}"""
    if not day:
        return f'<section class="tn">{header}<p class="tn-empty">아직 수집한 순위가 없습니다. 매일 오전 9시(한국 시간)에 수집합니다.</p></section>'
    def choice(target, label, active):
        current = ' aria-current="page"' if active else ""
        return f'<a href="{h(target)}"{current}>{label}</a>'
    nav = "".join(choice(url(day,period,k), name, tab == k) for k,name in tabs.items())
    grid = ""
    if q:
        raw = params.get("offset","")
        offset = int(raw) if re.fullmatch("[0-9]{1,8}",raw) else 0
        content = search(con,q,offset,day,period)
    elif tab == "watch":
        content = watchlist(con, watching, csrf, day, period)
    else:
        snap = con.execute("SELECT * FROM trend_days WHERE day=?", (day,)).fetchone()
        grid = month_grid(day, days, period, tab, repo)
        meta = f'{day} · {snap["updated"]} 수집' if snap["updated"] else f'{day} · 이전 보고서'
        original = f'<a href="/versions/{snap["version"]}/original" download>기존 HTML 원본</a>' if snap["version"] else ""
        rows = ranks(con, day, period)
        choices = "".join(choice(url(day,k,tab,repo), name, period==k) for k,name in PERIODS.items())
        content = f'<div class="tn-period"><div>{choices}</div><span>{meta}</span></div>'
        if tab == "history":
            content += history(con, day, period, repo, rows)
        else:
            content += f'<details class="tn-summary"><summary>하루 요약</summary><p>{h(snap["summary"])}</p></details>'
            content += cards(con, rows, watching, csrf)
        grid = f'<div class="tn-side">{grid}<div class="tn-foot">매일 오전 9시 · 한국 시간 {original}</div></div>'
    if tab == "rank":
        reset = f'<a href="{h(url(day,period))}">검색 해제</a>' if q else ""
        content = f"""<form class="tn-row tn-search" action="/trending" role="search" aria-label="트렌딩 검색">
            {hidden("day",day)}{hidden("period",period)}
            <input type="search" name="q" value="{h(q)}" maxlength="120" placeholder="전체 수집일 · 저장소, 언어, 분류, 설명"
            aria-label="전체 수집일에서 저장소, 언어, 분류, 설명 검색">
            <button>{icon("search")}검색</button>{reset}</form>""" + content
    return f"""<section class="tn">{header}<nav class="tn-tabs" aria-label="트렌딩 메뉴">{nav}</nav>
      <div class="tn-layout">{grid}<div class="tn-content">{content}</div></div></section>"""
