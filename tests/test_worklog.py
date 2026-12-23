import csv
import io
import json
import unittest
from unittest.mock import patch
from urllib.parse import urlencode

import mcp_upload
import test_workspace
from storage import database, digest


class WorklogTests(unittest.TestCase):
    def setUp(self):
        self.w = test_workspace.WorkspaceTests()
        self.w.setUp()
        self.addCleanup(self.w.doCleanups)
        with database() as con:
            con.execute("INSERT INTO tokens VALUES(?, 'team', NULL)", (digest("team"),))
            con.execute("INSERT INTO tokens VALUES(?, 'manager', NULL)", (digest("manager"),))
            con.execute("INSERT INTO admin_tokens VALUES(?)", (digest("manager"),))

    def tool(self, name, auth="team", error=False, **args):
        msg = {"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":name,"arguments":args}}
        status, _, raw = test_workspace.call("/mcp","POST",json.dumps(msg).encode(),"application/json",token=auth)
        self.assertEqual(status, 200)
        result = json.loads(raw)["result"]
        self.assertEqual(result.get("isError",False),error,result)
        if not error:
            return json.loads(result["content"][0]["text"])

    def page(self, url="/worklog"):
        status, _, raw = test_workspace.call(url, cookie=self.w.owner)
        self.assertEqual(status, 200)
        return raw.decode()

    def test_independent_append_retry_stdio_and_isolation(self):
        args = dict(title="보고", done="<script>1</script>", date="2024-02-29", verification="성공",
                    next="점검", category="common", request_id="new-entry-01")
        one = self.tool("append_worklog",**args)
        self.assertEqual(self.tool("append_worklog",**args),one)
        def request(path, data):
            status, _, raw = test_workspace.call(path,"POST",json.dumps(data).encode(),"application/json",token="team")
            self.assertIn(status, (200,201))
            return json.loads(raw)
        with patch("mcp_upload.request",side_effect=request):
            self.assertEqual(mcp_upload.call_tool("append_worklog",args),one)
            self.assertEqual(mcp_upload.call_tool("list_worklogs",{})["total"],1)
        self.tool("append_worklog",error=True,**(args | {"done":"수정"}))
        self.tool("append_worklog",auth="test-only-token",**(args | {"request_id":"new-entry-02"}))
        self.assertEqual(self.tool("list_worklogs",auth="manager")["total"],2)
        self.assertEqual(self.tool("list_worklogs")["total"],1)
        html = self.page(one["url"])
        self.assertIn("&lt;script&gt;1&lt;/script&gt;",html)
        self.assertIn("2024-02-29 2건",self.page("/worklog?view=calendar&date=2024-02-29"))
        with database() as con:
            for table in ("tasks","documents","notes"):
                self.assertFalse(con.execute(f"SELECT 1 FROM {table}").fetchone())
            self.assertEqual(con.execute("SELECT count(*) FROM projects").fetchone()[0],2)

    def test_revision_and_permissions(self):
        one = self.tool("append_worklog",title="일지",done="일지 내용",category="other")
        edit = dict(entry=one["id"],revision=1)
        self.tool("update_worklog",**edit,title="변경",error=True)
        self.tool("delete_worklog",**edit,error=True)
        self.tool("update_worklog",auth="manager",**edit,title="변경")
        self.assertEqual(self.tool("list_worklogs")["total"],0)
        self.assertIn("일지 내용", self.page(one["url"]))
        self.tool("delete_worklog",auth="manager",**edit,error=True)
        self.tool("delete_worklog",auth="manager",entry=one["id"],revision=2)
        self.assertEqual(self.tool("list_worklogs",auth="manager")["total"],0)
        for values in [{"date":"2026-02-29"},{"done":" "},{"title":"a"*151},{"project":1},{"entry":1}]:
            self.tool("append_worklog",error=True,**(dict(title="일지",done="내용",category="common") | values))
        self.assertIn("append_worklog", mcp_upload.dispatch({"method":"initialize"})["instructions"])

    def test_web_crud_search_and_calendar(self):
        post = self.w.archive_post
        self.assertEqual(test_workspace.call("/worklog")[0],303)
        reader, csrf = self.w.login("reader")
        self.assertEqual(test_workspace.call("/worklog",cookie=reader)[0],404)
        body = urlencode(dict(title="title",done="done",csrf=csrf)).encode()
        self.assertEqual(test_workspace.call("/worklog","POST",body,"application/x-www-form-urlencoded",reader)[0],403)
        self.assertEqual(test_workspace.call("/worklog","POST",body,"application/x-www-form-urlencoded",self.w.owner)[0],403)
        fields = dict(title="테스트",done="오늘",verification="Build OK",date="2026-12-31")
        status, headers, _ = post("/worklog",**fields)
        self.assertEqual(status,303)
        self.assertIn("테스트",self.page(headers["Location"]))
        self.assertIn("테스트",self.page("/worklog?query=BUILD"))
        self.assertNotIn("테스트",self.page("/worklog?query=%25"))
        self.assertIn("2026-12-31 1건",self.page("/worklog?view=calendar&date=2026-12-01&query=ok"))
        self.assertIn("2027-01-01",self.page("/worklog?view=calendar&date=2026-12-31"))
        edit = dict(fields,entry=1,revision=1,done="고침")
        self.assertEqual(post("/worklog",**edit)[0],303)
        self.assertEqual(post("/worklog",**edit)[0],400)
        self.assertIn("고침",self.page())
        self.assertEqual(post("/worklog/delete",entry=1,revision=1)[0],400)
        self.assertEqual(post("/worklog/delete",entry=1,revision=2)[0],303)
        self.assertNotIn("고침",self.page())

    def test_project_grouping_filters_and_all_entries(self):
        base = dict(date="2026-12-23",done="점검 완료")
        self.tool("append_worklog",title="공통일지",category="common",**base)
        self.tool("append_worklog",title="기타일지",category="other",**base)
        self.tool("append_worklog",title="업무A",auth="test-only-token",project=1,**base)
        self.tool("append_worklog",title="업무B",auth="manager",project=2,**base)
        self.tool("append_worklog",title="업무C",auth="manager",project=1,**base)
        self.tool("append_worklog",title="전날",auth="manager",project=1,date="2026-12-22",done="별도")
        self.assertEqual(self.tool("list_worklogs",auth="manager",project=1,date=base["date"])["total"],2)
        self.assertEqual(self.tool("list_worklogs",auth="manager",category="other")["total"],1)
        self.assertEqual(self.tool("list_worklogs",auth="manager",query="개인")["total"],1)
        html = self.page()
        self.assertEqual(html.count('class="wl-day"'),2)
        self.assertEqual(html.count('class="wl-group"'),5)
        self.assertEqual(html.count('class="wl-entry"'),6)
        self.assertIn('2026-12-23 5건',self.page("/worklog?view=calendar&date=2026-12-23"))
        filtered = self.page("/worklog?view=calendar&date=2026-12-23&group=1")
        self.assertIn("2026-12-23 2건",filtered)
        self.assertIn("업무A",filtered)
        self.assertNotIn("업무B",filtered)
        self.assertIn("기타일지",self.page("/worklog?group=other"))
        self.assertNotIn("기타일지",self.page("/worklog?group=common"))
        self.assertIn("공통일지",self.page("/worklog?group=common"))

    def test_project_permissions_and_reclassification(self):
        fields = dict(title="보고",done="기록")
        for bad in (dict(project=2),dict(project=1,category="common"),dict(category="invalid")):
            self.tool("append_worklog",auth="test-only-token",error=True,**fields,**bad)
        self.tool("list_worklogs",auth="test-only-token",error=True,project=2)
        with database() as con:
            con.execute("INSERT INTO token_projects VALUES(?,1)",(digest("team"),))
        entry = self.tool("append_worklog",project=1,**fields)["id"]
        self.assertEqual(self.tool("list_worklogs",project=1)["items"][0]["project_name"],"작업")
        with database() as con:
            con.execute("UPDATE tokens SET project_id=2 WHERE hash=?",(digest("team"),))
        self.assertEqual(self.tool("list_worklogs")["total"],0)
        self.tool("update_worklog",auth="manager",entry=entry,revision=1,done="개정")
        self.assertIn("개정",self.page("/worklog?group=1"))
        self.tool("update_worklog",auth="manager",entry=entry,revision=2,category="other")
        self.assertIn("개정",self.page("/worklog?group=other"))
        self.assertEqual(self.w.archive_post("/worklog",entry=entry,revision=3,group="2",**fields)[0],303)
        self.assertIn("기록",self.page("/worklog?group=2"))
        self.assertEqual(self.tool("list_worklogs",auth="manager",category="other")["total"],0)

    def test_old_worklog_and_deleted_project(self):
        from storage import initialize
        with database() as con:
            con.execute("INSERT INTO worklogs(day,title,done,verification,next,author,source) VALUES('2026-12-23','기존','업무','','','작성자','웹')")
            con.execute("DROP INDEX worklogs_project")
            con.execute("ALTER TABLE worklogs DROP COLUMN project_id")
            con.execute("ALTER TABLE worklogs DROP COLUMN category")
        initialize()
        initialize()
        self.assertIn("기존",self.page("/worklog?group=common"))
        with database() as con:
            con.execute("INSERT INTO projects VALUES(3,'임시')")
        self.tool("append_worklog",auth="manager",project=3,title="유지일지",done="업무")
        with database() as con:
            con.execute("DELETE FROM projects WHERE id=3")
        self.assertIn("유지일지",self.page("/worklog?group=other"))

    def test_only_agent_supplied_classification_is_used(self):
        def append(title, **params):
            return self.tool("append_worklog",auth="manager",title=title,done="검증",**params)
        original = append("[ABC] 기존",project=1)
        for title in ("[작업] 이름 일치","[ABC] 이전 약칭","[공통] 확인","[기타] 기록","일반 제목"):
            append(title,error=True)
        self.assertEqual(append("[ABC] 신규",project=2)["project"],2)
        self.assertEqual(append("[작업] 명시",category="other")["category"],"other")
        self.assertEqual(append("[ABC] 공통",category="common")["category"],"common")
        append("중복 지정",project=1,category="other",error=True)
        result = self.tool("list_worklogs",auth="manager")
        self.assertEqual(result["total"],4)
        self.assertEqual(result["items"][-1]["id"],original["id"])
        self.assertEqual(result["items"][-1]["project"],1)
        guide = mcp_upload.call_tool("get_worklog_guide",{})["guide"]
        for term in ("에이전트","list_folders","project_id","사용자에게 확인","정확히 하나"):
            self.assertIn(term,guide)
        self.assertIn('aria-label="프로젝트별 보기"',self.page())
        self.assertIn('작업 <b>1</b>',self.page())
        self.assertIn('전체 <b>4</b>',self.page())

    def test_project_lookup_grouped_timeline_and_range(self):
        scoped = "test-only-token"
        self.assertEqual(self.tool("list_worklog_projects",auth=scoped),[{"project_id":1,"project":"작업"}])
        self.assertEqual(self.tool("list_worklog_projects"),[])
        self.assertEqual(len(self.tool("list_worklog_projects",auth="manager")),2)
        text = '11:05 기준\n- 09:00~10:15 작업 A\n- 10:20~ 진행 중\n10:35 <b>기록</b>\n시간 미상\n25:30 입력'
        one = self.tool("append_worklog",auth=scoped,date="2026-12-20",project=1,
                        title="일정",done=text,verification="미확인",next="검토")
        self.tool("append_worklog",date="2026-12-21",category="common",title="별건",done="공통 내용")
        self.tool("append_worklog",date="2026-12-19",category="other",title="제외",done="지난 일")
        filters = dict(start_date="2026-12-20",end_date="2026-12-21")
        result = self.tool("list_worklogs",auth="manager",view="grouped",**filters)
        self.assertEqual(result["total"],2)
        a,b = result["groups"]
        self.assertEqual((a["category"],b["project"]),("common",1))
        item, = b["items"]
        self.assertEqual((item["done"],item["as_of"],item["verification"],item["next"]),(text,"11:05","미확인","검토"))
        self.assertEqual([r["time"] for r in item["activities"]],["09:00~10:15","10:20~","10:35","",""])
        self.assertEqual(item["activities"][-1]["text"],"25:30 입력")
        self.assertEqual(self.tool("list_worklogs",auth=scoped,entry=one["id"])["items"][0]["done"],text)
        self.assertEqual(self.tool("list_worklogs",entry=one["id"],view="grouped")["groups"],[])
        html = self.page("/worklog?"+urlencode(filters))
        self.assertIn('class="wl-time">09:00~10:15</span>',html)
        self.assertIn("&lt;b&gt;기록&lt;/b&gt;",html)
        self.assertNotIn("지난 일",html)
        self.assertIn("전체 <b>2</b>",html)
        self.assertIn("start_date=2026-12-20&amp;end_date=2026-12-21",html)
        for args in (dict(start_date="2026-13-01"),dict(date="2026-01-01",**filters),
                     dict(start_date="2026-02-02",end_date="2026-02-01"),dict(view="unknown")):
            self.tool("list_worklogs",error=True,**args)
        guide = self.tool("get_worklog_guide")["guide"]
        for name in ("list_worklog_projects","activities","export_worklogs","has_more","미검증"):
            self.assertIn(name,guide)

    def test_export_content_filters_and_token_boundaries(self):
        first = self.tool("append_worklog",title="=1+1",done='09:00 한글, "인용"\n작업',category="common",
                          date="2026-12-23",verification="<script>x</script>",next="@수식")
        self.tool("append_worklog",title="다른 토큰",done="별도",auth="manager",project=2,date="2026-12-23")
        self.tool("append_worklog",title="다른 날짜",done="한글",category="common",date="2026-12-22")
        url = "/worklog/export?format=csv&group=common&start_date=2026-12-23&"+urlencode({"query":"한글"})
        self.assertEqual(test_workspace.call(url)[0],303)
        reader,_ = self.w.login("reader")
        self.assertEqual(test_workspace.call(url,cookie=reader)[0],404)
        status, headers, raw = test_workspace.call(url,cookie=self.w.owner)
        self.assertEqual(status,200)
        self.assertTrue(raw.startswith(b"\xef\xbb\xbf"))
        self.assertIn(".csv",headers["Content-Disposition"])
        self.assertIn("text/csv",headers["Content-Type"])
        self.assertEqual(headers["Cache-Control"],"no-store")
        row, = csv.DictReader(io.StringIO(raw.decode("utf-8-sig")))
        self.assertEqual((row["제목"],row["업무 내용"],row["다음 할 일"]),("'=1+1",'09:00 한글, "인용"\n작업',"'@수식"))
        md = self.page(f"/worklog/export?format=md&entry={first['id']}")
        self.assertIn("2026-12-23 · 공통",md)
        self.assertIn('**09:00** 한글',md)
        self.assertNotIn("<script>",md)
        self.assertNotIn("다른",md)
        self.assertEqual(self.tool("export_worklogs",format="md",date="2026-12-23")["content"],md)
        self.tool("export_worklogs",format="csv",auth="test-only-token",project=2,error=True)
        self.tool("export_worklogs",format="exe",error=True)
        self.assertEqual(test_workspace.call("/worklog/export?format=exe",cookie=self.w.owner)[0],400)
        self.tool("update_worklog",auth="manager",entry=first["id"],revision=1,done="관리자 수정")
        self.assertEqual(self.tool("export_worklogs",format="md",entry=first["id"])["total"],0)

    def test_search_pagination(self):
        for n in range(21):
            self.tool("append_worklog",title=f"항목{n}",category="other",done="요약",next="후속",date="2026-12-01")
        self.assertEqual(self.page().count('class="wl-entry"'),21)
        first = self.tool("export_worklogs",format="csv")
        second = self.tool("export_worklogs",format="csv",page=2)
        self.assertTrue(first["has_more"])
        self.assertFalse(second["has_more"])
        combined = first["content"]+second["content"]
        self.assertEqual(len(list(csv.DictReader(io.StringIO(combined)))),21)
        self.assertEqual(combined,self.page("/worklog/export?format=csv").lstrip("\ufeff"))
        self.assertEqual(self.tool("list_worklogs",view="grouped",page=2)["groups"][0]["items"][0]["title"],"항목0")
        result = self.tool("list_worklogs",query="후속",date="2026-12-01")
        self.assertEqual((result["total"],len(result["items"]),result["has_more"]),(21,20,True))
        self.assertEqual(self.tool("list_worklogs",query="team",page=2)["items"][0]["title"],"항목0")
        self.assertEqual(self.tool("list_worklogs",date="2026-12-02")["total"],0)
