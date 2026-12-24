import io
import json
import re
import unittest

from PIL import Image
import trend_readme
import trend_translate
from datetime import datetime
from urllib.error import HTTPError
from urllib.parse import urlencode
from unittest.mock import patch

import test_workspace
import trending
from storage import database, initialize, upload

GITHUB = """<article class="Box-row"><h2><a href="/team/tool">tool</a></h2>
<p>desktop automation &amp; &lt;script&gt;fake&lt;/script&gt;</p>
<span itemprop="programmingLanguage">Python</span>
<a href="/team/tool/stargazers"><svg></svg>1,205</a><a href="/team/tool/forks">23</a>
<span>105 stars today</span></article>"""
REPORT = '<ul class="trends"><li>오늘 요약</li></ul>' + "".join(
    f"""<section id="p-{p}"><article class="card"><div class="rank">1</div><h3><a href="https://github.com/team/tool">tool</a></h3>
    <span class="chip cat">도구</span><span class="chip">Python</span>★ 1,100 <span class="gain">+16</span>
    포크 10<p class="lead">기존 한국어 해설</p><h4>개요</h4><p>기존 개요</p></article></section>""" for p in trending.PERIODS)


class TrendingTests(unittest.TestCase):
    def setUp(self):
        self.workspace = test_workspace.WorkspaceTests()
        self.workspace.setUp()
        self.addCleanup(self.workspace.doCleanups)
        self.now = datetime(2026, 12, 23, 9, tzinfo=trending.KST)

    def get(self, url):
        return test_workspace.call(url, cookie=self.workspace.owner)

    def post(self, path, **fields):
        body = urlencode(dict(csrf=self.workspace.csrf, **fields)).encode()
        return test_workspace.call(path, "POST", body, "application/x-www-form-urlencoded", self.workspace.owner)

    def guide(self, day="2026-12-23", period="daily"):
        return self.get(f"/trending/guide?day={day}&period={period}&repo=team/tool")[2].decode()

    def test_search_all_dates_and_periods(self):
        self.legacy()
        with patch("trending.fetch", return_value=GITHUB.replace("team/tool","owner/app")):
            trending.collect(self.now)
        with database() as con:
            con.execute("INSERT INTO trend_ko SELECT detail, '화면 제어' FROM trend_rows WHERE repo='owner/app' LIMIT 1")
            con.execute("DELETE FROM trend_rows WHERE repo='team/tool' AND period<>'weekly'")
        for query in ("TEAM/TOOL", "기존 한국어", "도구", "기존 개요"):
            page = self.get("/trending?" + urlencode({"q":query}))[2].decode()
            self.assertIn("2026-12-21 · 주간 1위", page)
            self.assertIn("period=weekly#repo-weekly-team/tool", page)
            self.assertNotIn("owner/app",page)
        for query in ("DESKTOP", "화면 제어", "pYthon"):
            page = self.get("/trending?" + urlencode({"q":query}))[2].decode()
            self.assertEqual(page.count(">owner/app</a>"),1)
            self.assertIn("2026-12-23 · 일간 1위",page)
        for query in ("%", "_", '<script>alert("x")</script>'):
            page = self.get("/trending?" + urlencode({"q":query}))[2].decode()
            self.assertIn("검색 결과가 없습니다",page)
            self.assertNotIn("<script>alert",page)
        self.assertIn('name="q"',self.get("/trending?q=%20%20")[2].decode())

    def legacy(self, extra=False):
        with database() as con:
            con.execute("INSERT INTO projects VALUES(3,'깃허브 트렌딩')")
            con.execute("INSERT INTO folders VALUES(4,3,'')")
            folder = con.execute("SELECT * FROM folders WHERE id=4").fetchone()
            upload(con, folder, "github-trending-2026-12-21.html", REPORT.encode(), [], {}, "test")
            if extra:
                upload(con, folder, "github-trending-2026-12-22.html", b"broken", [], {}, "test")
        initialize()

    @patch("trending.fetch", return_value=GITHUB)
    def test_migration_calendar_history_export(self, fetch):
        self.legacy()
        initialize()
        trending.collect(self.now)
        self.assertEqual(fetch.call_count, 4)  # Three charts, one unique repository.
        self.assertNotIn("깃허브 트렌딩", self.get("/")[2].decode())
        self.assertEqual(self.get("/?project=3")[1]["Location"], "/trending")
        self.assertEqual(self.get("/versions/1/original")[2], REPORT.encode())
        html = self.get("/trending")[2].decode()
        self.assertIn("기존 한국어 해설", html)
        self.assertIn('aria-label="2026-12-21"', html)
        self.assertNotIn("순위 변화", html)
        self.assertIn("2026-12-21 대비 순위 변화", self.get("/trending?tab=history")[2].decode())
        self.assertIn("기존 개요", self.guide("2026-12-21","weekly"))
        status, headers, body = self.get("/trending/export?day=2026-12-23")
        self.assertIn("github-trending-2026-12-23.html", headers["Content-Disposition"])
        self.assertEqual((status, body.count(b'<article')), (200, 3))
        self.assertIn(b"&lt;script&gt;", body)
        self.assertNotIn(b"<script", body)
        self.assertNotIn(b"/static/", body)
        self.assertNotIn(b"csrf", body)
        with database() as con:
            self.assertEqual(con.execute("SELECT count(*) FROM versions").fetchone()[0], 1)

    def test_readme_details_image_and_offline_report(self):
        readme = """<article class="markdown-body entry-content"><h1>Test</h1>
            <img src="https://internal.invalid/pixel.png"><img src="/team/tool/raw/main/logo.png">
            <img src="/team/tool/raw/main/preview.png" alt="테스트 화면">
            <h2>Installation</h2><pre>pip install tool</pre>
            <h2>Usage</h2><pre>tool run &lt;input&gt;\nmore</pre>
            <h2>Examples</h2><h3>Daily workflow</h3><p>일일 보고서 자동 작성</p>
            <h2>Used by</h2><p><a href="https://example.org/story">기관 적용 기록</a></p>
            <a href="javascript:alert(1)">Docs</a><a href="/team/tool/wiki">Documentation</a>
            <h2>Features</h2><p>&lt;script&gt;invalid&lt;/script&gt;</p></article>
            <span>Used by</span>"""
        dependents = """<div data-test-id="dg-repo-pkg-dependent">
            <a data-hovercard-type="repository" href="/public/demo">demo</a>
            <a data-hovercard-type="repository" href="/../../no">ignore</a></div>"""
        def github(url):
            if "trending?" in url:
                return GITHUB
            return dependents if url.endswith("/dependents") else readme
        image = io.BytesIO()
        Image.new("RGB",(1030,650)).save(image,"PNG")
        with patch("trending.fetch",side_effect=github) as fetch, patch("trend_readme.download",return_value=image.getvalue()) as asset:
            self.assertEqual(trending.collect(self.now),(0,0))
            self.assertEqual(fetch.call_count,5)
            asset.assert_called_once_with("https://raw.githubusercontent.com/team/tool/main/preview.png",4_000_000)
            trending.collect(self.now.replace(day=24))
        with database() as con:
            self.assertEqual(con.execute("SELECT count(*) FROM trend_images").fetchone()[0],1)
            self.assertEqual(con.execute("SELECT count(*) FROM trend_guides").fetchone()[0],2)
        page = self.get("/trending?period=weekly")[2].decode()
        detail_url = "/trending/guide?day=2026-12-24&period=weekly&repo=team%2Ftool"
        self.assertIn(detail_url.replace("&","&amp;"),page)
        self.assertNotIn("pip install tool",page)
        self.assertNotIn("/trending/image/",page)
        self.assertEqual(test_workspace.call(detail_url)[0],303)
        reader,_ = self.workspace.login("reader")
        self.assertEqual(test_workspace.call(detail_url,cookie=reader)[0],404)
        self.assertEqual(self.get(detail_url.replace("tool","absent"))[0],404)
        html = self.guide("2026-12-24","weekly")
        for value in ("pip install tool","tool run &lt;input&gt;","활용 예시","도입 사례","일일 보고서","기관 적용 기록",
                      "https://github.com/public/demo","https://github.com/team/tool/wiki","테스트 화면"):
            self.assertIn(value,html)
        for value in ("javascript:","<script>invalid","internal.invalid","../../no"):
            self.assertNotIn(value,html)
        url = re.search(r'src="(/trending/image/[0-9a-f]+)"',html)[1]
        self.assertEqual(test_workspace.call(url)[0],303)
        reader,_ = self.workspace.login("reader")
        self.assertEqual(test_workspace.call(url,cookie=reader)[0],404)
        status,headers,data = self.get(url)
        self.assertEqual((status,headers["Content-Type"]),(200,"image/jpeg"))
        with Image.open(io.BytesIO(data)) as saved:
            self.assertLessEqual(saved.width,960)
        report = self.get("/trending/export?day=2026-12-23")[2].decode()
        self.assertIn("data:image/jpeg;base64,",report)
        self.assertNotIn("/trending/image/",report)
        self.assertIn("일일 보고서",report)
        def unavailable(url):
            if "trending?" in url:
                return GITHUB
            raise OSError()
        with patch("trending.fetch",side_effect=unavailable):
            self.assertEqual(trending.collect(self.now),(0,1))
        self.assertIn("일일 보고서",self.guide())

    def test_korean_markdown_and_example_source_restrictions(self):
        html = """<article class="markdown-body"><h2>Usage</h2><p>English description</p>
            <p><a href="/team/tool/blob/main/README.ko.md">한국어</a></p>
            <p><a href="https://other.invalid/story.md">Examples</a></p>
            <p><a href="/team/tool/blob/main/examples/demo.md">Demo</a></p>
            <img src="https://raw.githubusercontent.com/other/tool/main/preview.jpg"></article>"""
        with patch("trend_readme.download",side_effect=["## 사용법\n\n한국어 설명입니다".encode(),
                                                       "## Demo\n\n자동화 예시입니다".encode()]) as download:
            info,image = trend_readme.extract("team/tool",html)
        self.assertIsNone(image)
        self.assertEqual([c.args[0] for c in download.call_args_list],[
            "https://raw.githubusercontent.com/team/tool/main/README.ko.md",
            "https://raw.githubusercontent.com/team/tool/main/examples/demo.md"])
        self.assertEqual(info["sections"]["usage"][0]["text"],"한국어 설명입니다")
        self.assertEqual(info["sections"]["examples"][0]["text"],"자동화 예시입니다")
        self.assertNotIn("cases",info["sections"])

    def test_bad_image_and_missing_readme_do_not_lose_rank(self):
        html = """<article class="markdown-body"><h2>Use cases</h2><p>활용 방식 설명</p>
            <img src="/team/tool/raw/main/picture.jpg"></article>"""
        with patch("trend_readme.download",return_value=b"<svg onload='bad()'>"):
            info,image = trend_readme.extract("team/tool",html)
        self.assertIsNone(image)
        self.assertIn("examples",info["sections"])
        self.assertNotIn("cases",info["sections"])
        with patch("trending.fetch",return_value=GITHUB):
            self.assertEqual(trending.collect(self.now),(0,1))
        self.assertIn("team/tool#readme",self.guide())

    def test_korean_translation_cache_original_switch_and_code(self):
        readme = """<article class="markdown-body"><h2>Examples</h2>
          <p>Run <code>demo --list</code> to see all projects.</p>
          <pre>demo --list</pre><p>한국어 예시입니다.</p>
          <h2>Install</h2><p>Open https://example.org/start for instructions.</p></article>"""
        with patch("trending.fetch",side_effect=lambda u:GITHUB if "trending?" in u else readme):
            trending.collect(self.now)
        seen = []
        def translate(sentences):
            seen.extend(sentences)
            return ["<1> 명령으로 프로젝트를 조회합니다." if s.startswith("Run ") else
                    "설명은 <1>에서 확인하세요." if s.startswith("Open ") else
                    "안내 <script>unsafe</script>" for s in sentences]
        with patch("trend_translate.batch_model", return_value=translate) as engine:
            self.assertTrue(trend_translate.translate_day("2026-12-23"))
            self.assertTrue(trend_translate.translate_day("2026-12-23"))
            engine.assert_called_once()
        self.assertEqual(seen.count("Run <1> to see all projects."),1)
        self.assertNotIn("demo --list","".join(seen))
        self.assertNotIn("한국어 예시입니다.","".join(seen))
        for page in (self.guide(), self.guide(period="weekly"), self.get("/trending/export?day=2026-12-23")[2].decode()):
            self.assertIn("영어 원문 보기",page)
            self.assertIn('lang="ko">demo --list 명령으로 프로젝트를 조회합니다.',page)
            self.assertIn('lang="en">Run demo --list to see all projects.',page)
            self.assertIn("설명은 https://example.org/start에서 확인하세요.",page)
            self.assertIn("<code>demo --list</code>",page)
            self.assertIn("한국어 예시입니다.",page)
            self.assertIn("안내 &lt;script&gt;unsafe",page)
            self.assertNotIn("<script>unsafe",page)
        with database() as con:
            self.assertIn("Run demo --list",con.execute("SELECT info FROM trend_guides").fetchone()[0])

    def test_translation_failures_keep_original_and_rankings(self):
        with patch("trending.fetch",return_value=GITHUB):
            trending.collect(self.now)
        with patch("trend_translate.batch_model",side_effect=OSError), self.assertLogs(level="WARNING"):
            self.assertFalse(trend_translate.translate_day("2026-12-23"))
        page = self.guide()
        self.assertIn("desktop automation",page)
        self.assertNotIn("영어 원문 보기",page)
        for output in ("옵션 누락","중복 <1> <1>","번호 오류 <2>","English <1>"):
            self.assertFalse(trend_translate.restore(output,["--help"]))
        self.assertEqual(trend_translate.restore("옵션 <1>",["--help"]),"옵션 --help")

    def test_unrecognized_report_keeps_project(self):
        with self.assertLogs(level="WARNING"):
            self.legacy(extra=True)
        self.assertIn("깃허브 트렌딩", self.get("/")[2].decode())
        with database() as con:
            self.assertFalse(con.execute("SELECT 1 FROM trend_days").fetchone())

    def test_rankings_are_visible_before_readme_collection_finishes(self):
        before = json.loads(self.get("/trending/status")[2])
        def enrich(day, periods):
            status = json.loads(self.get("/trending/status")[2])
            self.assertTrue(status["running"])
            self.assertGreater(status["revision"], before["revision"])
            page = self.get("/trending")[2].decode()
            self.assertIn('data-collecting="%d"' % status["revision"], page)
            self.assertIn(">team/tool</a>",page)
            return 0

        with patch("trending.fetch",return_value=GITHUB), patch("trending.enrich",side_effect=enrich) as detail, \
                patch("trend_translate.translate_day",return_value=True), patch("trending.notice",""):
            trending.refresh()
            detail.assert_called_once()
            self.assertIn("업데이트 완료",trending.notice)
        self.assertFalse(json.loads(self.get("/trending/status")[2])["running"])

    def test_daily_schedule_atomic_retry(self):
        with database() as con:
            self.assertFalse(trending.due(con, self.now.replace(hour=8)))
            self.assertTrue(trending.due(con, self.now))
        with patch("trending.fetch", return_value=GITHUB):
            trending.collect(self.now)
            trending.collect(self.now)
        with patch("trending.fetch", side_effect=lambda u: "broken" if "weekly" in u else GITHUB.replace("1,205","22")):
            with self.assertRaises(ValueError):
                trending.collect(self.now)
        with database() as con:
            self.assertFalse(trending.due(con, self.now))
            self.assertTrue(trending.due(con, self.now.replace(day=24)))
            self.assertEqual([r[0] for r in con.execute("SELECT stars FROM trend_rows")], [1205]*3)
        self.assertIn("데스크톱 자동화", self.get("/trending")[2].decode())

    def test_authorization_and_watch(self):
        reader, _ = self.workspace.login("reader")
        self.assertEqual(test_workspace.call("/trending")[0], 303)
        self.assertEqual(test_workspace.call("/trending", cookie=reader)[0], 404)
        self.assertEqual(test_workspace.call("/trending/refresh","POST",cookie=self.workspace.owner)[0],403)
        with patch("trending.fetch", return_value=GITHUB):
            trending.collect(self.now)
        with patch("trending.fetch", side_effect=['{"stargazers_count":15}', '{"tag_name":"v1.2.3"}']) as api:
            self.assertEqual(self.post("/trending/watch",repo="owner/..")[0], 400)
            api.assert_not_called()
            self.assertEqual(self.post("/trending/watch",repo="owner/other")[0],303)
            self.assertIn("v1.2.3", self.get("/trending?tab=watch")[2].decode())
        with patch("trending.fetch", side_effect=['{"stargazers_count":18}', HTTPError("",404,"",{},None)]):
            self.assertEqual(trending.check_watch("a/b"),(18,""))
        with patch("trending.fetch", side_effect=OSError):
            self.post("/trending/watch",repo="owner/other")
            self.assertIn("v1.2.3", self.get("/trending?tab=watch")[2].decode())
        self.post("/trending/watch",repo="owner/other",remove="1")
        self.assertNotIn("owner/other", self.get("/trending?tab=watch")[2].decode())
