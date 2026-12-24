"""Daily GitHub snapshots. No generated documents are written to the library."""
import hashlib
import html
import json
import logging
import re
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import trend_readme
import trend_translate
from storage import database

KST = timezone(timedelta(hours=9))
PERIODS = {"daily": "일간", "weekly": "주간", "monthly": "월간"}
SLUG = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9-]{0,38}/(?!\.{1,2}$)[a-zA-Z0-9_.-]{1,100}")
SCHEMA = """
CREATE TABLE IF NOT EXISTS trend_legacy(project_id INTEGER PRIMARY KEY REFERENCES projects ON DELETE CASCADE);
CREATE VIEW IF NOT EXISTS library_projects AS SELECT * FROM ordered_projects
    WHERE id NOT IN (SELECT project_id FROM trend_legacy);
CREATE TABLE IF NOT EXISTS trend_days(day TEXT PRIMARY KEY, updated TEXT, summary TEXT,
    version INTEGER REFERENCES versions ON DELETE SET NULL);
CREATE TABLE IF NOT EXISTS trend_rows(day TEXT REFERENCES trend_days ON DELETE CASCADE,
    period TEXT, rank INTEGER, repo TEXT COLLATE NOCASE, stars INTEGER, gain INTEGER, forks INTEGER,
    lang TEXT, category TEXT, note TEXT, detail TEXT, PRIMARY KEY(day,period,rank), UNIQUE(repo,period,day));
CREATE TABLE IF NOT EXISTS trend_ko(original TEXT PRIMARY KEY, korean TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS trend_images(id TEXT PRIMARY KEY, jpeg BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS trend_guides(day TEXT REFERENCES trend_days ON DELETE CASCADE,
    repo TEXT COLLATE NOCASE, info TEXT NOT NULL, image TEXT REFERENCES trend_images,
    PRIMARY KEY(day,repo));
CREATE TABLE IF NOT EXISTS trend_watch(user_id INTEGER REFERENCES users ON DELETE CASCADE,
    repo TEXT COLLATE NOCASE, PRIMARY KEY(user_id,repo));
CREATE TABLE IF NOT EXISTS trend_checks(repo TEXT COLLATE NOCASE, day TEXT, stars INTEGER, tag TEXT,
    PRIMARY KEY(repo,day));
"""


def clean(text):
    return " ".join(html.unescape(re.sub(r"<[^>]*>", " ", text)).split())


def field(pattern, text, default=None):
    match = re.search(pattern, text, re.S)
    if match:
        return clean(match[1])
    if default is not None:
        return default
    raise ValueError("트렌딩 형식을 확인하세요.")


def count(text):
    return int(text.replace(",", ""))


def validate(rows):
    if not rows or len({r["repo"].lower() for r in rows}) != len(rows) or any(
            not SLUG.fullmatch(r["repo"]) or min(r["stars"], r["gain"], r["forks"]) < 0 for r in rows):
        raise ValueError("순위 데이터를 확인하세요.")
    return rows


def parse_report(text):
    sections = re.split(r'id="p-(daily|weekly|monthly)"', text)
    if sections[1::2] != list(PERIODS):
        raise ValueError("기간이 누락되었습니다.")
    result = {}
    for period, section in zip(sections[1::2], sections[2::2]):
        rows = []
        for part in section.split('<article class="card"')[1:]:
            card, end, _ = part.partition("</article>")
            if not end or int(field(r'class="rank">(\d+)', card)) != len(rows) + 1:
                raise ValueError("순위 누락")
            rows.append(dict(repo=field(r'<h3><a href="https://github.com/([^"]+)"', card),
                             stars=count(field(r"★ ([\d,]+)", card)), gain=count(field(r'class="gain">\+([\d,]+)', card)),
                             forks=count(field(r"포크 ([\d,]+)", card)), lang=field(r'class="chip">(.*?)</span>', card),
                             category=field(r'class="chip cat">(.*?)</span>', card), note=field(r'class="lead">(.*?)</p>', card),
                             detail=field(r'<h4>개요</h4>\s*<p>(.*?)</p>', card, "")))
        result[period] = validate(rows)
    summary = re.search(r'<ul class="trends">(.*?)</ul>', text, re.S)
    overview = "\n".join(clean(s) for s in re.findall(r"<li>(.*?)</li>", summary[1], re.S)) if summary else ""
    return result, overview


def store(con, day, periods, summary, updated=None, version=None):
    con.execute("""INSERT INTO trend_days VALUES(?,?,?,?) ON CONFLICT(day) DO UPDATE SET
        updated=excluded.updated,summary=excluded.summary""", (day, updated, summary, version))
    con.execute("DELETE FROM trend_rows WHERE day=?", (day,))
    for period, rows in periods.items():
        con.executemany("""INSERT INTO trend_rows VALUES(:day,:period,:rank,:repo,:stars,:gain,:forks,
            :lang,:category,:note,:detail)""", (dict(row, day=day, period=period, rank=i) for i, row in enumerate(rows, 1)))


def migrate(con):
    # Only retire an unshared project consisting entirely of recognized reports.
    project = con.execute("""SELECT id FROM active_projects p WHERE name IN ('깃허브 트렌딩','깃허브 트랜딩')
        AND NOT EXISTS(SELECT 1 FROM trend_legacy)
        AND NOT EXISTS(SELECT 1 FROM grants WHERE project_id=p.id)
        AND NOT EXISTS(SELECT 1 FROM tokens WHERE project_id=p.id)
        AND NOT EXISTS(SELECT 1 FROM tasks WHERE project_id=p.id)
        AND NOT EXISTS(SELECT 1 FROM folders f WHERE f.project_id=p.id AND
            (path<>'' OR f.id IN (SELECT folder_id FROM folder_grants)))""").fetchall()
    if len(project) != 1:
        return
    pid = project[0][0]
    reports = con.execute("""SELECT v.id,v.filename,length(v.original) size FROM documents d JOIN folders f ON f.id=d.folder_id
        LEFT JOIN versions v ON v.id=(SELECT id FROM versions WHERE document_id=d.id ORDER BY n DESC LIMIT 1)
        WHERE f.project_id=? AND d.id NOT IN (SELECT item FROM trash WHERE kind='doc')""", (pid,)).fetchall()
    parsed = {}
    for report in reports:
        name = re.fullmatch(r"github-trending-(\d{4}-\d\d-\d\d)\.html", report["filename"] or "")
        if not name or not 0 < (report["size"] or 0) <= 5_000_000 or name[1] in parsed:
            return
        try:
            day = date.fromisoformat(name[1]).isoformat()
            raw = con.execute("SELECT original FROM versions WHERE id=?", (report["id"],)).fetchone()[0]
            parsed[day] = (*parse_report(raw.decode("utf-8-sig")), report["id"])
        except ValueError:
            logging.warning("Unrecognized trending report, keeping project (version %s)", report["id"])
            return
    if parsed:
        for day, (periods, summary, version) in parsed.items():
            if not con.execute("SELECT 1 FROM trend_days WHERE day=?", (day,)).fetchone():
                store(con, day, periods, summary, version=version)
            else:
                con.execute("UPDATE trend_days SET version=? WHERE day=?", (version, day))
        con.execute("INSERT INTO trend_legacy VALUES(?)", (pid,))


def fetch(url):
    with urlopen(Request(url, headers={"User-Agent": "DevArchive-Trending"}), timeout=12) as response:
        raw = response.read(4_000_001)
        if len(raw) > 4_000_000:
            raise ValueError("응답 크기 초과")
        return raw.decode("utf-8")


def parse_github(text):
    rows = []
    for section in re.split(r'<article\b[^>]*class="[^"]*\bBox-row\b[^"]*"[^>]*>', text)[1:]:
        card, end, _ = section.partition("</article>")
        if not end:
            raise ValueError("불완전한 순위")
        repo = field(r'<h2\b.*?href="/([^"]+)"', card)
        def metric(path):
            return count(field(r'href="/' + re.escape(repo) + '/' + path + r'"[^>]*>(.*?)</a>', card))
        rows.append(dict(repo=repo, stars=metric("stargazers"), forks=metric("forks"),
                         gain=count(field(r'([\d,]+)\s+stars?\s+(?:today|this week|this month)', card)),
                         lang=field(r'itemprop="programmingLanguage"[^>]*>(.*?)</span>', card, ""),
                         detail=field(r'<p\b[^>]*>(.*?)</p>', card, "")[:900]))
    if len(rows) != len(re.findall(r"<article\b", text)):
        raise ValueError("인식하지 못한 저장소가 있습니다.")
    return validate(rows)


# Match the most specific topic first. Keep the original description for context.
TOPICS = (
    (r"computer.use|computer agent", "데스크톱 자동화", "AI가 데스크톱이나 브라우저를 직접 조작해 반복 작업을 처리하는 데"),
    (r"llm vulnerability", "보안", "대규모 언어 모델의 취약점을 자동으로 검사하는 데"),
    (r"responsive.*mobile|mobile.first", "웹 개발", "작은 화면을 기준으로 다양한 기기에 맞는 반응형 웹 화면을 만드는 데"),
    (r"frontend tooling", "웹 개발", "프런트엔드 개발 서버와 빌드 도구를 구성하는 데"),
    (r"film styles?", "영상 제작", "코드로 영화의 시각적 스타일을 재현하는 데"),
    ("desktop automation", "데스크톱 자동화", "화면과 입력 장치를 통해 앱을 제어하는 자동화"),
    ("face swap|deepfake", "영상 처리", "사진이나 영상 속 얼굴을 바꾸는 영상 합성"),
    ("motion|animation|transitions", "UI 디자인", "화면 전환과 애니메이션 효과를 만드는 작업"),
    ("vulnerability|security|pentest", "보안", "취약점을 찾고 보안을 점검하는 작업"),
    ("film style|video|cinema", "영상 제작", "영상의 스타일을 구성하거나 영상을 제작하는 작업"),
    ("front.?end|responsive|css|react|vue", "웹 개발", "웹 화면을 만들고 개발 과정을 개선하는 작업"),
    ("speech|voice|audio|music", "음성·음악", "음성 및 오디오 처리"),
    ("image|diffusion|vision", "이미지", "이미지 생성 및 분석"),
    ("trading|stock market", "금융", "시장 데이터 분석과 거래"),
    ("browser|scrap|crawl", "웹 자동화", "브라우저 조작과 웹 데이터 수집"),
    ("code review|coding agent|code generation", "개발 자동화", "코드 작성과 검토를 자동화하는 작업"),
    ("agent|claude|codex|\\bmcp\\b", "AI 에이전트", "AI 에이전트를 활용한 작업 자동화"),
    ("\\bllms?\\b|language model|inference|deep learning|\\bai\\b", "인공지능", "AI 모델의 개발과 활용"),
    ("database|sql|storage|file system", "데이터 관리", "데이터 저장과 조회"),
    ("monitor|observability|metrics", "모니터링", "시스템 상태와 지표를 관찰하는 작업"),
    ("tutorial|course|learn|awesome", "학습 자료", "기술 학습과 참고 자료 탐색"),
    ("terminal|command.line|\\bcli\\b", "CLI", "터미널에서 명령을 실행하는 작업"),
)


def explain(row):
    topic = row["detail"] or row["repo"].split("/")[1]
    lang = row["lang"]
    for pattern, category, usage in TOPICS:
        if re.search(pattern, topic, re.I):
            return category, f"{usage}에 쓰이는 프로젝트입니다."
    return lang or "기타", topic if re.search("[가-힣]", topic) else ""


def annotate(con, periods):
    places = {}
    for period, rows in periods.items():
        for i, row in enumerate(rows, 1):
            places.setdefault(row["repo"].lower(), {})[period] = i
    for period, rows in periods.items():
        for row in rows:
            old = con.execute("""SELECT category,note FROM trend_rows JOIN trend_days USING(day)
                WHERE repo=? AND updated IS NULL AND note<>'' ORDER BY day DESC LIMIT 1""", (row["repo"],)).fetchone()
            if old:
                row["category"], row["note"] = old
                continue
            category, note = explain(row)
            other = [f"{PERIODS[p]} {i}위" for p,i in places[row["repo"].lower()].items() if p != period]
            if other:
                insight = " · ".join(other) + "에도 올랐습니다."
            elif row["stars"] and row["gain"] <= row["stars"]:
                ratio = 100 * row["gain"] / row["stars"]
                insight = f'누적 별의 {ratio:.1f}%가 이번 {PERIODS[period]} 집계 기간에 추가됐습니다.'
            else:
                insight = f'이번 {PERIODS[period]} 집계에서 별 {row["gain"]:,}개를 얻었습니다.'
            row["category"], row["note"] = category, (note + " " + insight).strip()
    daily = periods["daily"]
    leader = daily[0]
    category, size = Counter(r["category"] for r in daily).most_common(1)[0]
    common = {name for name, ranks in places.items() if len(ranks) == len(PERIODS)}
    shared = [r["repo"] for r in daily if r["repo"].lower() in common]
    summary = f'일간 1위는 {leader["repo"]}로 오늘 별 {leader["gain"]:,}개를 얻었습니다. '
    if size > 1 and category != "기타":
        summary += f'일간 {len(daily)}개 중 {category} 분야가 {size}개로 가장 많습니다. '
    if shared:
        summary += f'세 기간 모두에 오른 저장소는 {len(shared)}개입니다. 대표적으로 {", ".join(shared[:3])}가 있습니다.'
    else:
        summary += '일간·주간·월간에 모두 오른 저장소는 없습니다.'
    return summary


def check_watch(repo):
    if not SLUG.fullmatch(repo):
        raise ValueError("owner/repository 형식으로 입력하세요.")
    url = "https://api.github.com/repos/" + repo
    info = json.loads(fetch(url))
    stars = info["stargazers_count"]
    if not isinstance(stars, int) or stars < 0:
        raise ValueError("별 수 확인 실패")
    try:
        tag = json.loads(fetch(url + "/releases/latest"))["tag_name"]
        if not isinstance(tag, str) or not tag:
            raise ValueError("릴리스 확인 실패")
    except HTTPError as error:
        if error.code != 404:
            raise
        tag = ""
    return stars, tag


def track(repo, day):
    stars, tag = check_watch(repo)
    with database() as con:
        con.execute("INSERT OR REPLACE INTO trend_checks VALUES(?,?,?,?)", (repo, day, stars, tag))


def read_guide(repo):
    try:
        page = fetch("https://github.com/"+repo)
        info,image = trend_readme.extract(repo,page)
        if ">Used by<" in page or "/network/dependents" in page:
            try:
                data = fetch(f"https://github.com/{repo}/network/dependents")
                names = re.findall(r'data-hovercard-type="repository"[^>]*href="/([^"]+)"',
                                   data.partition('data-test-id="dg-repo-pkg-dependent"')[2])
                info["dependents"] = list(dict.fromkeys(name for name in names
                                          if SLUG.fullmatch(name) and name.lower()!=repo.lower()))[:4]
            except (OSError,ValueError):
                pass
        return info,image
    except Exception as exc:
        # A missing or malformed README must not discard any period's rankings.
        logging.info("Trending README unavailable for %s (%s)",repo,type(exc).__name__)
        return None


def enrich(day, periods):
    repos = {row["repo"].lower():row["repo"] for rows in periods.values() for row in rows}
    missing = 0
    with ThreadPoolExecutor(max_workers=3) as pool:
        for repo, result in zip(repos.values(),pool.map(read_guide,repos.values())):
            if result is None:
                missing += 1
                continue
            info, image = result
            image_id = hashlib.sha256(image).hexdigest() if image else None
            with database() as con:
                if image:
                    con.execute("INSERT OR IGNORE INTO trend_images VALUES(?,?)",(image_id,image))
                con.execute("""INSERT OR REPLACE INTO trend_guides(day,repo,info,image)
                    VALUES(?,?,?,?)""",(day,repo,json.dumps(info,ensure_ascii=False),image_id))
    with database() as con:
        con.execute("""DELETE FROM trend_guides WHERE day=? AND repo NOT IN
                    (SELECT repo FROM trend_rows WHERE day=?)""",(day,day))
        con.execute("DELETE FROM trend_images WHERE id NOT IN (SELECT image FROM trend_guides WHERE image IS NOT NULL)")
    return missing


def collect(now):
    global revision
    day = now.date().isoformat()
    def read(period):
        return parse_github(fetch("https://github.com/trending?since=" + period))

    with ThreadPoolExecutor(max_workers=3) as pool:
        periods = dict(zip(PERIODS, pool.map(read, PERIODS)))
    with database() as con:
        summary = annotate(con, periods)
        store(con, day, periods, summary, now.strftime("%H:%M"))
        watches = con.execute("SELECT DISTINCT repo FROM trend_watch ORDER BY repo").fetchall()
    revision += 1  # Publish rankings before slower GitHub requests and translation.
    failed = 0
    for repo, in watches:
        try:
            track(repo, day)
        except (OSError, ValueError, KeyError, TypeError):
            failed += 1
    return failed, enrich(day,periods)


revision = 0
running = threading.Lock()
notice = ""


def refresh(*, background=False):
    if not running.acquire(blocking=False):
        return
    if background:
        threading.Thread(target=_refresh, daemon=True).start()
    else:
        _refresh()


def _refresh():
    global notice
    try:
        now = datetime.now(KST)
        failed, missing = collect(now)
        parts = ["업데이트 완료"]
        if not trend_translate.translate_day(now.date().isoformat()):
            parts.append("한국어 번역 실패 · 원문 표시")
        if missing:
            parts.append(f"README 미수집 {missing}개")
        if failed:
            parts.append(f"관심 저장소 {failed}개 조회 실패")
        notice = " · ".join(parts)
    except Exception as exc:
        notice = "수집 실패 · 마지막으로 저장된 순위를 유지합니다."
        logging.warning("Trending refresh failed (%s)", type(exc).__name__)
    finally:
        running.release()


def due(con, now):
    return now.hour >= 9 and not con.execute("""SELECT 1 FROM trend_days WHERE day=? AND updated>='09:00'""",
                                             (now.date().isoformat(),)).fetchone()


def scheduler():
    first = True
    while True:
        pending = False
        try:
            with database() as con:
                pending = due(con, datetime.now(KST))
                latest = con.execute("SELECT max(day) FROM trend_days").fetchone()[0] if first else None
            if pending:
                refresh()
            elif latest and running.acquire(blocking=False):
                # Translate the most recent snapshot on upgrade without changing its rankings.
                try:
                    trend_translate.translate_day(latest)
                finally:
                    running.release()
            first = False
        except Exception:
            logging.exception("Trending scheduling error")
        time.sleep(900 if pending else 30)
