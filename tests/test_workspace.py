import base64
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlencode, urlsplit
from wsgiref.util import setup_testing_defaults

from app import wsgi
from manage import backup
from storage import database, digest, initialize, password_hash


def call(path, method="GET", data=b"", kind="", cookie="", token="", viewer=False, **headers):
    address = urlsplit(path)
    env = {}
    setup_testing_defaults(env)
    env.update(PATH_INFO=address.path, QUERY_STRING=address.query, REQUEST_METHOD=method,
               CONTENT_LENGTH=str(len(data)), CONTENT_TYPE=kind, HTTP_COOKIE=cookie,
               HTTP_AUTHORIZATION=f"Bearer {token}" if token else "")
    env.update(headers)
    env["wsgi.input"] = io.BytesIO(data)
    result = []
    payload = b"".join(wsgi(env, lambda status, headers: result.extend([int(status.split()[0]), dict(headers)]), viewer))
    return (*result, payload)


def upload_body(filename, body, csrf, folder, **fields):
    boundary = "document-test-boundary"
    data = bytearray()
    for key, value in {"csrf": csrf, "folder": folder, **fields}.items():
        data.extend(f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'.encode())
    data.extend(f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{filename}"\r\n\r\n'.encode())
    data.extend(body)
    data.extend(f"\r\n--{boundary}--\r\n".encode())
    return bytes(data), "multipart/form-data; boundary=" + boundary


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        settings = patch.dict(os.environ, {"DOCS_DATA": self.tmp.name})
        settings.start()
        self.addCleanup(settings.stop)
        initialize()
        hashed = password_hash("test-only-password")
        with database() as con:
            con.execute("INSERT INTO users VALUES(1,'owner',?,1)", (hashed,))
            con.execute("INSERT INTO users VALUES(2,'reader',?,0)", (hashed,))
            con.executescript("""INSERT INTO projects VALUES(1,'작업'),(2,'개인');
             INSERT INTO folders VALUES(1,1,''),(2,1,'01 작업 기록'),(3,2,'');
             INSERT INTO grants VALUES(2,2);""")
            con.execute("INSERT INTO tokens VALUES(?, 'test agent',1)", (digest("test-only-token"),))
        self.owner, self.csrf = self.login("owner")

    def login(self, name):
        status, headers, _ = call("/login", "POST", urlencode(
            {"username": name, "password": "test-only-password"}).encode(), "application/x-www-form-urlencoded")
        self.assertEqual(status, 303)
        cookie = headers["Set-Cookie"].split(";")[0]
        status, _, body = call("/", cookie=cookie)
        self.assertEqual(status, 200)
        return cookie, re.search(rb'name="csrf" value="([a-f0-9]+)"', body)[1].decode()

    def browser_upload(self, filename, payload, **fields):
        body, kind = upload_body(filename, payload, self.csrf, 2, **fields)
        return call("/upload", "POST", body, kind, self.owner)

    def test_remember_login_expiry_and_restart(self):
        start = int(time.time())
        kind = "application/x-www-form-urlencoded"
        with patch("app.time.time", return_value=start) as clock:
            for remember, ttl in (({}, 43200), ({"remember":"1"}, 2592000)):
                clock.return_value = start
                data = urlencode(dict(username="owner",password="test-only-password",**remember)).encode()
                status, headers, _ = call("/login","POST",data,kind)
                self.assertEqual(status,303)
                self.assertIn(f"Max-Age={ttl}",headers["Set-Cookie"])
                cookie = headers["Set-Cookie"].split(";")[0]
                clock.return_value = start + ttl - 1
                self.assertEqual(call("/login",cookie=cookie)[1]["Location"],"/")
                clock.return_value += 1
                self.assertEqual(call("/",cookie=cookie)[1]["Location"],"/login")
        with patch("app.SECRET",os.urandom(48)):
            self.assertEqual(self.archive_post("/logout",csrf="invalid")[0],403)
            status, headers, _ = self.archive_post("/logout")
            self.assertEqual(status,303)
            self.assertIn("Max-Age=0",headers["Set-Cookie"])
            self.assertEqual(call("/",cookie=self.owner)[1]["Location"],"/login")

    def test_remembered_device_renews_on_use_and_stops_on_logout(self):
        start = int(time.time())
        day = 86400
        data = urlencode(dict(username="owner",password="test-only-password",remember=1)).encode()
        with patch("app.time.time",return_value=start) as clock:
            _, headers, _ = call("/login","POST",data,"application/x-www-form-urlencoded")
            cookie = headers["Set-Cookie"].split(";")[0]
            self.assertNotIn("Set-Cookie",call("/",cookie=cookie)[1])
            clock.return_value += 29 * day
            self.assertNotIn("Set-Cookie",call("/trending/status",cookie=cookie)[1])
            status, headers, page = call("/",cookie=cookie)
            self.assertEqual(status,200)
            self.assertIn(cookie+";",headers["Set-Cookie"])
            self.assertIn("Max-Age=2592000",headers["Set-Cookie"])
            csrf = re.search(rb'name="csrf" value="([a-f0-9]+)"',page)[1].decode()
            clock.return_value += 29 * day
            with patch("app.SECRET",os.urandom(48)):
                self.assertEqual(call("/",cookie=cookie)[0],200)
                clock.return_value += day
                _, headers, _ = call("/logout","POST",urlencode({"csrf":csrf}).encode(),
                                     "application/x-www-form-urlencoded",cookie)
                self.assertIn("Max-Age=0",headers["Set-Cookie"])
            self.assertEqual(call("/",cookie=cookie)[1]["Location"],"/login")

    def test_remembered_device_has_a_final_expiry(self):
        start = int(time.time())
        day = 86400
        data = urlencode(dict(username="owner",password="test-only-password",remember=1)).encode()
        with patch("app.time.time",return_value=start) as clock:
            _, headers, _ = call("/login","POST",data,"application/x-www-form-urlencoded")
            cookie = headers["Set-Cookie"].split(";")[0]
            for elapsed in range(29,180,29):
                clock.return_value = start + elapsed * day
                status, headers, _ = call("/",cookie=cookie)
                self.assertEqual(status,200)
            self.assertIn(f"Max-Age={6*day}",headers["Set-Cookie"])
            clock.return_value = start + 180 * day
            self.assertEqual(call("/",cookie=cookie)[1]["Location"],"/login")

    def test_password_change_revokes_only_that_accounts_sessions(self):
        reader,_ = self.login("reader")
        data = urlencode(dict(username="owner",password="test-only-password",remember=1)).encode()
        status, headers, _ = call("/login","POST",data,"application/x-www-form-urlencoded",
                                  HTTP_X_DEVARCHIVE_USER="1")
        self.assertEqual(status,200)
        self.assertIn("Max-Age=2592000",headers["Set-Cookie"])
        other = headers["Set-Cookie"].split(";")[0]
        with database() as con:
            con.execute("UPDATE users SET password=? WHERE id=1",(password_hash("changed-password"),))
        for cookie in (self.owner,other):
            self.assertEqual(call("/",cookie=cookie)[1]["Location"],"/login")
        self.assertEqual(call("/",cookie=reader)[0],200)

    def test_android_app_download(self):
        url = "/android/DevArchive.apk"
        for page in (call("/login")[2], call("/", cookie=self.owner)[2]):
            self.assertIn(f'href="{url}" download'.encode(), page)
        status, headers, apk = call(url)
        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Type"], "application/vnd.android.package-archive")
        self.assertIn("attachment", headers["Content-Disposition"])
        with zipfile.ZipFile(io.BytesIO(apk)) as package:
            self.assertTrue({"AndroidManifest.xml", "classes.dex"} <= set(package.namelist()))
        status, headers, body = call(url, "HEAD")
        self.assertEqual((status, headers["Content-Length"], body), (200, str(len(apk)), b""))

    def test_browser_upload_search_viewer_version_and_resume(self):
        html = "<title>배치 수정 작업순서</title><p>DB 마이그레이션</p><script>document.title='dynamic'</script>".encode()
        status, headers, _ = self.browser_upload("work.html", html, done="변경 완료", next="재배포")
        self.assertEqual(status, 303)
        self.assertEqual(headers["Location"], "/documents/1")
        status, _, result = call("/?" + urlencode({"q": "마이그레이션"}), cookie=self.owner)
        self.assertIn("배치 수정 작업순서", result.decode())
        status, _, doc = call("/documents/1", cookie=self.owner)
        self.assertEqual(status, 200)
        preview = re.search(rb'iframe .*? src="([^"]+)"', doc)[1].decode()
        res = call(preview, viewer=True)
        self.assertEqual(res[0], 200)
        self.assertIn("sandbox allow-scripts", res[1]["Content-Security-Policy"])
        self.assertIn(b"find-result", res[2])
        self.assertEqual(self.browser_upload("new.html", b"<title>New</title>", document=1, done="재시도")[0], 303)
        self.assertIn("버전 2", call("/documents/1", cookie=self.owner)[2].decode())
        original = call("/versions/1/original", cookie=self.owner)
        self.assertEqual(original[2], html)
        self.assertIn('filename="work.html"', original[1]["Content-Disposition"])
        self.assertIn("work.html", doc.decode())
        self.assertIn("text/plain", call("/versions/1/source", cookie=self.owner)[1]["Content-Type"])
        status, _, archive = call("/projects/1/resume", cookie=self.owner)
        with zipfile.ZipFile(io.BytesIO(archive)) as package:
            resume = package.read("이어하기.html").decode()
            self.assertIn("재시도", resume)
            self.assertIn('name="viewport"', resume)
            self.assertIn("files/new.html", package.namelist())

    def test_access_applies_to_search_download_and_writes(self):
        self.assertEqual(self.browser_upload("team.html", "<title>프로젝트 비공개</title>".encode())[0], 303)
        reader, csrf = self.login("reader")
        self.assertNotIn("프로젝트 비공개", call("/?" + urlencode({"q": "비공개"}), cookie=reader)[2].decode())
        self.assertEqual(call("/documents/1", cookie=reader)[0], 404)
        self.assertEqual(call("/versions/1/original", cookie=reader)[0], 404)
        self.assertEqual(call("/projects/1/resume", cookie=reader)[0], 404)
        self.assertEqual(call("/versions/1/original")[0], 303)
        self.assertEqual(call("/note", "POST", urlencode({"csrf": csrf, "project": 2, "done": "note"}).encode(),
                              "application/x-www-form-urlencoded", reader)[0], 403)

    def test_public_favicon(self):
        page = call("/login")[2]
        self.assertIn(b'rel="icon" href="/favicon.ico"', page)
        svg = re.search(rb'rel="icon" href="(/static/favicon.svg\?v=[0-9a-f]+)"', page)
        self.assertIsNotNone(svg)
        status, headers, body = call(svg[1].decode())
        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Type"], "image/svg+xml")
        self.assertIn("immutable", headers["Cache-Control"])
        self.assertIn(b"<svg", body)
        status, headers, body = call("/favicon.ico")
        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Type"], "image/x-icon")
        self.assertTrue(body.startswith(b"\x00\x00\x01\x00"))

    def test_gzip_negotiation_and_originals(self):
        import gzip
        for path in ("/","/static/app.js","/worklog"):
            raw = call(path,cookie=self.owner)[2]
            _, headers, body = call(path,cookie=self.owner,HTTP_ACCEPT_ENCODING="br, gzip;q=0.7")
            self.assertEqual(headers["Content-Encoding"],"gzip")
            self.assertIn("Accept-Encoding",headers["Vary"])
            self.assertEqual(int(headers["Content-Length"]),len(body))
            self.assertEqual(gzip.decompress(body),raw)
            self.assertLess(len(body),len(raw))
            for encoding in ("br","gzip;q=0","gzip;q=0.00, br"):
                self.assertNotIn("Content-Encoding",call(path,cookie=self.owner,HTTP_ACCEPT_ENCODING=encoding)[1])
        self.browser_upload("unchanged.txt",b"a"*8192)
        _, headers, data = call("/versions/1/original",cookie=self.owner,HTTP_ACCEPT_ENCODING="gzip")
        self.assertNotIn("Content-Encoding",headers)
        self.assertEqual(data,b"a"*8192)

    def test_deferred_folders_respect_grants_and_selection(self):
        with database() as con:
            con.executemany("INSERT INTO folders(project_id,path) VALUES(1,?)",
                            [(f"01 작업 기록/nested-{i}",) for i in range(70)])
        owner = lambda path: call(path,cookie=self.owner)[2].decode()
        self.assertNotIn("nested-69",owner("/worklog"))
        self.assertNotIn("nested-69",owner("/settings"))
        self.assertIn("nested-69",owner("/settings/folders?project=1"))
        self.assertIn("nested-69",owner("/folder-options"))
        self.assertIn("nested-69",owner("/?project=1&folder=73"))
        branch = "/folder-files?folder=2&children=1"
        self.assertIn("nested-69",json.loads(owner(branch))["children"])
        reader = self.login("reader")[0]
        for path in (branch,"/folder-options","/settings/folders?project=1"):
            self.assertEqual(call(path,cookie=reader)[0],404)
        self.archive_post("/settings/folder-access",user=2,folder=2,action="grant")
        self.assertIn(b"nested-69",call(branch,cookie=reader)[2])
        self.assertEqual(call("/folder-files?folder=1&children=1",cookie=reader)[0],404)

    def test_index_matches_unindexed_search_and_invalidates(self):
        from storage import index_batch
        self.browser_upload("Guide.txt",'한글테스트 ＡＢＣＤ Straße a"b*% foo oob 기타 oba bar'.encode())
        def search(term, cookie=None, **params):
            return call("/?"+urlencode(dict(q=term,**params)),cookie=cookie or self.owner)[2]
        terms = ["글","테스","글테스","ABCD","strasse",'a"b*%',"foobar","작업","Guide","notfound"]
        before = [search(t) for t in terms]
        with database() as con:
            self.assertTrue(index_batch(con))
        self.assertEqual(before,[search(t) for t in terms])
        self.assertIn(b"Guide.txt",search("strasse"))
        self.assertNotIn(b"Guide.txt",search("foobar"))
        self.assertNotIn(b"Guide.txt",search("strasse",self.login("reader")[0]))
        self.assertNotIn(b"Guide.txt",search("strasse",recent=1))
        call("/documents/1",cookie=self.owner)
        self.assertIn(b"Guide.txt",search("strasse",recent=1))
        self.assertNotIn(b"Guide.txt",search("strasse",favorites=1))
        self.archive_post("/archive/screen",version=1,content="DynamicText")
        self.assertIn(b"Guide.txt",search("Dynamic"))
        with database() as con:
            self.assertTrue(index_batch(con))
        self.archive_post("/archive/screen",version=1,content="")
        self.assertNotIn(b"Guide.txt",search("Dynamic"))
        self.browser_upload("Guide.txt",b"newversion",document=1)
        self.assertNotIn(b"Guide.txt",search("strasse"))
        self.assertIn(b"Guide.txt",search("newversion"))
        with database() as con:
            self.assertTrue(index_batch(con))
        self.assertNotIn(b"Guide.txt",search("strasse"))

    def test_menu_resources_and_folder_space(self):
        self.browser_upload("menu.txt",b"hello")
        _, headers, body = call("/archive/tasks",cookie=self.owner)
        self.assertEqual(headers["Cache-Control"],"no-store")
        self.assertIn(b'class="files" data-count="1"',body)
        resources = re.findall(rb'(?:href|src)="(/static/[^"]+\?v=[0-9a-f]+)"',body)
        self.assertIn(b'defer blocking="render"',body)
        self.assertTrue(any(b"/static/app.js?" in url for url in resources))
        for url in resources:
            status, headers, data = call(url.decode())
            self.assertEqual(status,200)
            self.assertIn("immutable", headers["Cache-Control"])
            self.assertTrue(hashlib.sha256(data).hexdigest().startswith(url.decode().split("=")[1]))
        self.assertEqual(call("/static/app.js?v=old")[1]["Cache-Control"],"no-store")
        self.archive_post("/archive/trash",kind="doc",item=1)
        self.assertNotIn(b'class="files" data-count="1"',call("/",cookie=self.owner)[2])

    def test_sidebar_toggle_and_folder_link_are_separate(self):
        self.browser_upload("menu.txt", b"one")
        page = call("/?project=1&folder=2", cookie=self.owner)[2].decode()
        tree = page.split('<aside id="drawer"',1)[1].split('</aside>',1)[0]
        self.assertNotIn("<summary",tree)
        self.assertIn('aria-controls="tree-1"',tree)
        self.assertRegex(tree,r'aria-controls="tree-2"[^>]*>\+</button>\s*<a href="/\?project=1&amp;folder=2"[^>]*aria-current="page"[^>]*>.*01 작업 기록</a>')
        self.assertIn('id="tree-2" hidden',tree)
        self.assertNotIn('aria-controls="tree-3"',tree)
        self.assertIn('href="/?project=2"',tree)
        reader = call("/",cookie=self.login("reader")[0])[2].decode()
        self.assertNotIn('aria-controls="tree-2"',reader)
        self.assertNotIn('href="/?project=1&amp;folder=2"',reader)

    def test_nested_folders_tree_breadcrumb_and_destination(self):
        kind = "application/x-www-form-urlencoded"
        data = urlencode({"csrf": self.csrf, "project": 1, "parent": 2, "path": "검증 자료"}).encode()
        status, headers, _ = call("/folder", "POST", data, kind, self.owner)
        self.assertEqual(status, 303)
        self.assertEqual(headers["Location"], "/?project=1&folder=4")
        with database() as con:
            folder = con.execute("SELECT path FROM folders WHERE id=4").fetchone()
            self.assertEqual(folder["path"], "01 작업 기록/검증 자료")
            con.execute("INSERT INTO folders(project_id,path) VALUES(?,?)", (1, "이전 폴더/2026/결과"))
        initialize()
        with database() as con:
            for path in ("이전 폴더", "이전 폴더/2026"):
                self.assertIsNotNone(con.execute("SELECT id FROM folders WHERE project_id=1 AND path=?", (path,)).fetchone())
        body, kind = upload_body("report.html", b"<title>Nested report</title>", self.csrf, 4)
        self.assertEqual(call("/upload", "POST", body, kind, self.owner)[0], 303)
        parent = call("/?project=1&folder=2", cookie=self.owner)[2].decode()
        child = call("/?project=1&folder=4", cookie=self.owner)[2].decode()
        self.assertIn("검증 자료", parent)
        self.assertIn("하위 폴더 만들기", parent)
        self.assertNotIn("Nested report", parent)
        self.assertIn("Nested report", child)
        self.assertIn('value="4" selected', child)
        self.assertIn('href="/?project=1&amp;folder=2">01 작업 기록</a>', child)

    def test_api_project_scope_retry_and_attachment_search(self):
        token = "test-only-token"
        docs = json.loads(call("/api/folders", token=token)[2])
        self.assertEqual([item["id"] for item in docs], [1, 2])
        data = {
            "request_id": "client-request-id", "folder": 2, "filename": "release.html",
            "base64": base64.b64encode(b"<title>Release</title>").decode(),
            "attachments": [{"filename": "changes.diff", "base64": base64.b64encode(b"+ OrderService").decode()}],
        }
        first = call("/api/upload", "POST", json.dumps(data).encode(), "application/json", token=token)
        repeat = call("/api/upload", "POST", json.dumps(data).encode(), "application/json", token=token)
        self.assertEqual((first[0], repeat[0]), (201, 200))
        self.assertEqual(first[2], repeat[2])
        self.assertIn(b"Release", call("/?q=OrderService", cookie=self.owner)[2])
        data.update(folder=3, request_id="second-request-id")
        self.assertEqual(call("/api/upload", "POST", json.dumps(data).encode(), "application/json", token=token)[0], 404)

    def test_zip_relative_assets_and_backup(self):
        package = io.BytesIO()
        with zipfile.ZipFile(package, "w") as archive:
            archive.writestr("document/index.html", '<title>Report</title><script src="chart.js"></script>')
            archive.writestr("document/chart.js", 'document.body.textContent = "chart";')
        self.assertEqual(self.browser_upload("report.zip", package.getvalue())[0], 303)
        page = call("/documents/1", cookie=self.owner)[2]
        preview = re.search(rb'iframe .*? src="([^"]+)"', page)[1].decode()
        status, headers, _ = call(preview.replace("index.html", "chart.js"), viewer=True)
        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Type"], "text/javascript")
        target = Path(self.tmp.name) / "snapshot.sqlite3"
        backup(target)
        self.assertGreater(target.stat().st_size, len(package.getvalue()))

    def test_public_html_view_requires_the_issuing_browser_and_live_session(self):
        self.assertEqual(self.browser_upload("public.html", b"<title>Private document</title>")[0], 303)
        _, _, page = call("/documents/1", cookie=self.owner)
        preview = re.search(rb'iframe .*? src="([^"]+)"', page)[1].decode()
        other_cookie, _ = self.login("owner")
        with patch("app.PUBLIC_HTTPS", True):
            self.assertEqual(call(preview, viewer=True)[0], 403)
            self.assertEqual(call(preview, viewer=True, cookie=other_cookie)[0], 403)
            self.assertEqual(call(preview, viewer=True, cookie=self.owner)[0], 200)
            logout = urlencode({"csrf": self.csrf}).encode()
            self.assertEqual(call("/logout", "POST", logout, "application/x-www-form-urlencoded", self.owner)[0], 303)
            self.assertEqual(call(preview, viewer=True, cookie=self.owner)[0], 403)

    def test_project_order_is_shared_and_validated(self):
        from app import manage_archive, visible_folders
        url = "/settings/project-order"
        def ids():
            with database() as con:
                return [row["id"] for row in manage_archive(con, {"operation":"list_projects"}, "owner")]
        self.assertEqual(ids(), [2,1])
        self.assertIn('id="start-order"',call("/settings",cookie=self.owner)[2].decode())
        for bad in ("1,1","1,3","1"):
            self.assertEqual(self.archive_post(url,before="2,1",order=bad)[0],400)
        self.assertEqual(self.archive_post(url,before="2,1",order="1,2")[0],303)
        self.assertEqual(self.archive_post(url,before="2,1",order="2,1")[0],400)
        self.assertEqual(self.archive_post("/project",name="AAA",settings=1)[0],303)
        initialize()
        self.assertEqual(ids(),[1,2,3])
        for path, pattern in (("/settings", 'class="manage-row project-group" data-pid="(\\d+)"'),
                              ("/", 'href="/\\?project=(\\d+)"')):
            self.assertEqual(re.findall(pattern,call(path,cookie=self.owner)[2].decode())[:3],["1","2","3"])
        self.archive_post("/settings/folder-access",user=2,folder=2,action="grant")
        reader,csrf = self.login("reader")
        with database() as con:
            self.assertEqual([r["project_id"] for r in visible_folders(con,dict(id=2,admin=0))],[1,2])
        body = urlencode(dict(csrf=csrf,before="1,2,3",order="3,2,1")).encode()
        self.assertEqual(call(url,"POST",body,"application/x-www-form-urlencoded",reader)[0],403)
        self.assertEqual(ids(),[1,2,3])

    def test_settings_separate_scopes_and_return_to_reader(self):
        projects = call("/settings",cookie=self.owner)[2].decode()
        self.assertIn('href="/?project=1&amp;folder=2"',projects)
        self.assertNotIn('action="/settings/token"',projects)
        self.assertNotIn('name="password"',projects)
        project = self.archive_post("/project",name="Review",settings=1)
        self.assertEqual(project[1]["Location"],"/settings?project=3")
        folder = self.archive_post("/folder",project=3,path="자료",settings=1)
        self.assertEqual(folder[1]["Location"],"/settings?project=3&folder=5")
        self.assertIn('id="project-3" open',call(folder[1]["Location"],cookie=self.owner)[2].decode())
        result = self.archive_post("/settings/folder-access",user=2,folder=2,action="grant")
        self.assertEqual(result[1]["Location"],"/settings?tab=accounts&reader=2#reader-2")
        accounts = call(result[1]["Location"],cookie=self.owner)[2].decode()
        self.assertIn('id="reader-2" open',accounts)
        self.assertIn('01 작업 기록',accounts)
        self.assertIn('프로젝트 전체',accounts)
        self.assertNotIn('test agent',accounts)
        tokens = call("/settings?tab=tokens",cookie=self.owner)[2].decode()
        self.assertIn('test agent',tokens)
        self.assertNotIn('test-only-token',tokens)
        self.assertEqual(call("/settings?tab=accounts",cookie=self.login("reader")[0])[0],404)

    def test_manage_folder_move_and_bulk_trash(self):
        self.browser_upload("guide.md", b"# hi")
        with database() as con:
            con.executescript("""INSERT INTO folders VALUES(4,1,'01 작업 기록/src'),(5,1,'docs');""")
        def move(parent):
            return self.archive_post("/archive/rename", kind="folder", item=2, name="guide", parent=parent)[0]
        self.assertEqual(move(4), 400)
        self.assertEqual(move(3), 404)
        self.assertEqual(move(5), 303)
        with database() as con:
            self.assertEqual(con.execute("SELECT path FROM folders WHERE id=4").fetchone()[0], "docs/guide/src")
        group = [dict(kind="project", id=2, name="개인"), dict(kind="folder", id=2, name="docs/guide", project=1),
                 dict(kind="folder", id=4, name="docs/guide/src", project=1)]
        def delete(rows):
            return self.archive_post("/archive/trash-selection", items=json.dumps(rows))[0]
        self.assertEqual(delete(group + [dict(kind="project", id=1, name="stale")]), 400)
        self.assertEqual(delete(group + [dict(kind="folder", id=1, name="", project=1)]), 400)
        with database() as con:
            self.assertEqual(con.execute("SELECT count(*) FROM trash").fetchone()[0], 0)
        self.assertEqual(delete(group), 303)
        self.assertEqual(call("/documents/1", cookie=self.owner)[0], 404)
        with database() as con:
            batches = con.execute("SELECT distinct batch FROM trash").fetchall()
            self.assertEqual(len(batches), 2)
        for row in batches:
            self.assertEqual(self.archive_post("/archive/recover", batch=row[0])[0], 303)
        self.assertEqual(call("/documents/1", cookie=self.owner)[0], 200)

    def test_token_dialog_and_scope_changes_preserve_key(self):
        status, headers, body = self.archive_post("/settings/token", inline=1, name="agent", project="create")
        self.assertEqual((status, headers["Cache-Control"]), (200, "no-store"))
        key = json.loads(body)["token"]

        def revision(name):
            html = call("/settings?tab=tokens", cookie=self.owner)[2].decode()
            self.assertNotIn(key, html)
            self.assertNotIn(digest(key), html)
            self.assertIn('id="issued-token"', html)
            self.assertIn('data-dialog="edit-token"', html)
            row = html.split(f'<strong>{name}</strong>', 1)[1].split("</form>", 1)[0]
            return re.search(r'name="revision" value="([^"]+)"', row)[1]

        def api(endpoint, **fields):
            return call("/api/" + endpoint, "POST", json.dumps(fields).encode(), "application/json", token=key)

        def folders():
            return {row["project_id"] for row in json.loads(call("/api/folders", token=key)[2])}

        project = json.loads(api("projects", name="Created", request_id="create-abc")[2])
        self.assertEqual(folders(), {project["project"]})
        route = "/settings/token/edit"
        before = revision("agent")
        self.assertEqual(self.archive_post(route, original="agent", revision=before, name="test agent", project="admin")[0], 409)
        self.assertEqual(self.archive_post(route, original="agent", revision=before, name="agent", project=999)[0], 404)
        self.assertEqual(folders(), {project["project"]})
        self.assertEqual(self.archive_post(route, original="agent", revision=before, name="renamed", project="admin")[0], 303)
        self.assertEqual(api("manage", operation="list_projects")[0], 200)
        self.assertEqual(folders(), {1, 2, project["project"]})
        admin = revision("renamed")
        reader, csrf = self.login("reader")
        fields = dict(original="renamed", revision=admin, name="renamed", project=2)
        self.assertEqual(call(route, "POST", urlencode(dict(fields, csrf=csrf)).encode(),
                              "application/x-www-form-urlencoded", reader)[0], 403)
        self.assertEqual(self.archive_post(route, **fields)[0], 303)
        self.assertEqual(folders(), {2})
        self.assertEqual(api("manage", operation="list_projects")[0], 403)
        self.assertEqual(api("projects", name="Created", request_id="create-abc")[0], 403)
        self.assertEqual(api("folders", project=project["project"], path="x", request_id="denied-abc")[0], 404)
        self.assertEqual(api("upload", folder=project["folder"], filename="x.md", base64="YQ==", request_id="denied-md")[0], 404)
        self.assertEqual(api("folders", project=2, path="x", request_id="allowed-abc")[0], 201)
        self.assertEqual(self.archive_post(route, **{**fields, "project":"admin"})[0], 400)
        self.assertEqual(self.archive_post("/settings/token", name="renamed", revision=admin, revoke=1)[0], 400)
        self.assertEqual(folders(), {2})
        self.assertEqual(self.archive_post(route, **{**fields, "revision":revision("renamed"), "project":"create"})[0], 303)
        self.assertEqual(folders(), {project["project"]})
        self.assertEqual(self.archive_post("/settings/token", name="renamed", revision=revision("renamed"), revoke=1)[0], 303)
        self.assertEqual(call("/api/folders", token=key)[0], 401)

    def test_admin_can_create_reader_and_grant_and_revoke_project_access(self):
        def update(path, **values):
            return call(path, "POST", urlencode({"csrf": self.csrf, **values}).encode(),
                        "application/x-www-form-urlencoded", self.owner)[0]

        self.assertEqual(update("/settings/users", name="colleague", password="test-only-password"), 303)
        self.assertIn("읽기 전용 계정", call("/settings?tab=accounts", cookie=self.owner)[2].decode())
        self.assertEqual(self.browser_upload("private.html", b"<title>Restricted</title>")[0], 303)
        account, _ = self.login("colleague")
        self.assertEqual(call("/documents/1", cookie=account)[0], 404)
        self.assertEqual(update("/settings/access", user=3, project=1, action="grant"), 303)
        self.assertEqual(call("/documents/1", cookie=account)[0], 200)
        self.assertEqual(update("/settings/access", user=3, project=1, action="revoke"), 303)
        self.assertEqual(call("/documents/1", cookie=account)[0], 404)

    def test_standalone_note_can_pin_an_older_version_for_offline_resume(self):
        self.assertEqual(self.browser_upload("old.html", b"<title>Old</title>")[0], 303)
        self.assertEqual(self.browser_upload("new.html", b"<title>New</title>", document=1)[0], 303)
        self.assertIn("관련 문서 버전", call("/?project=1", cookie=self.owner)[2].decode())
        data = urlencode({"csrf": self.csrf, "project": 1, "version": 1, "done": "검증 기록"}).encode()
        self.assertEqual(call("/note", "POST", data, "application/x-www-form-urlencoded", self.owner)[0], 303)
        self.assertIn("검증 기록", call("/documents/1?version=1", cookie=self.owner)[2].decode())
        with zipfile.ZipFile(io.BytesIO(call("/projects/1/resume", cookie=self.owner)[2])) as archive:
            self.assertIn("files/old.html", archive.namelist())
            self.assertNotIn("files/new.html", archive.namelist())

    def archive_post(self, route, **fields):
        return call(route, "POST", urlencode({"csrf":self.csrf,**fields}).encode(),
                    "application/x-www-form-urlencoded",self.owner)

    def test_workspace_list(self):
        self.browser_upload("Report.html",b"<title>Report</title>")
        self.archive_post("/favorite",document=1)
        page = call("/",cookie=self.owner)[2].decode()
        self.assertIn('data-type="html"',page)
        self.assertIn('aria-pressed="true"',page)
        self.assertIn('href="/archive/editor?version=1"',page)
        self.assertIn('class="new-window" href="/documents/1?version=1&amp;standalone=1"', page)
        self.assertIn('id="density"',page)
        self.assertIn("Report.html",call("/?q=01",cookie=self.owner)[2].decode())
        result = self.archive_post("/favorite",document=1,remove="1",inline=1)
        self.assertEqual(json.loads(result[2]),{"starred":False})
        self.assertNotIn("Report.html",call("/?favorites=1",cookie=self.owner)[2].decode())
        self.assertNotIn("Report.html",call("/",cookie=self.login("reader")[0])[2].decode())

    def test_workspace_reader(self):
        self.browser_upload("Report.html",b"<title>Report</title><script>unsafe()</script>")
        self.browser_upload("Test.java",b"class A { /* <script>bad()</script> */ }")
        url = "/documents/1?pane=1"
        self.assertEqual(call(url,cookie=self.login("reader")[0])[0],404)
        pane = call(url,cookie=self.owner)[2].decode()
        self.assertNotIn("<script>unsafe()",pane)
        self.assertIn('sandbox="allow-scripts"',pane)
        self.assertIn('data-panel="versions"',pane)
        self.assertNotIn('id="drawer"',pane)
        code = call("/documents/2?pane=1",cookie=self.owner)[2].decode()
        self.assertIn("&lt;script&gt;bad()",code)
        self.assertIn('class="new-window" href="/documents/2?version=2&amp;standalone=1"', code)
        self.assertNotIn("<iframe",code)
        self.assertEqual(call(url+"&version=2",cookie=self.owner)[0],404)

    def test_document_panels_show_selected_version_files(self):
        self.browser_upload("Old.html",b"before")
        self.browser_upload("New.html",b"after",document=1)
        for suffix in ("","&pane=1"):
            page = call("/documents/1?version=1"+suffix,cookie=self.owner)[2].decode()
            self.assertIn('href="/documents/1?version=1" aria-current="true"',page)
            self.assertEqual(page.count('class="new-window" href="/documents/1?version=1&amp;standalone=1"'), 1)
            self.assertIn('target="_blank" rel="noopener noreferrer"', page)
            self.assertIn('href="/documents/1?version=2"',page)
            self.assertIn('href="/versions/1/file?name=Old.html"',page)
            self.assertIn('6 B',page)
            self.assertNotIn('file?name=New.html',page)

    def test_standalone_document_shows_only_the_selected_body(self):
        self.browser_upload("Old.html", b"before")
        self.browser_upload("New.html", b"after", document=1)
        self.browser_upload("code.py", b"print('<tag>')")
        url = "/documents/1?version=1&standalone=1"
        self.assertEqual(call(url, cookie=self.login("reader")[0])[0], 404)
        page = call(url, cookie=self.owner)[2].decode()
        self.assertIn('sandbox="allow-scripts"', page)
        self.assertIn('/Old.html"', page)
        for control in ('<header', '<aside', '<dialog', 'class="doc-tabs"', 'id="palette"', 'class="new-window"'):
            self.assertNotIn(control, page)
        code = call("/documents/2?version=3&standalone=1", cookie=self.owner)[2].decode()
        self.assertIn('&lt;tag&gt;', code)
        self.assertNotIn('<iframe', code)

    def test_web_handoff_links_latest_files_in_project_only(self):
        self.browser_upload("guide.md", b"# Start")
        self.browser_upload("app.py", b"old")
        self.browser_upload("app.py", b"new", document=2)
        route = "/archive/link-files"
        self.assertIn(b'data-dialog="link-files"', call("/?project=1",cookie=self.owner)[2])
        self.assertIn(b"guide.md", call(route+"?project=1",cookie=self.owner)[2])
        self.assertEqual(self.archive_post(route,project=1,title="stale",versions="[2]")[0],400)
        self.assertEqual(self.archive_post(route,project=2,title="wrong",versions="[1]")[0],400)
        created = self.archive_post(route,project=1,title="Batch",versions="[1,3,1]")
        self.assertEqual(created[1]["Location"],"/archive/tasks?task=1")
        self.assertEqual(self.archive_post(route,project=2,task=1,versions="[1]")[0],404)
        self.assertEqual(self.archive_post("/archive/progress", task=1, status="작업 중",done="test",next="next <step>")[0],303)
        self.assertIn(b"next &lt;step&gt;", call("/?project=1",cookie=self.owner)[2])
        self.assertIn(b'id="copy-prompt"',call(created[1]["Location"],cookie=self.owner)[2])
        self.assertIn(b'"/archive/tasks?task=1"',call("/documents/1",cookie=self.owner)[2])
        self.assertNotIn(b"Batch",call("/archive/tasks?project=2",cookie=self.owner)[2])
        with database() as con:
            con.execute("INSERT INTO folder_grants VALUES(2,2)")
            self.assertEqual([r[0] for r in con.execute("SELECT version FROM task_versions ORDER BY version")],[1,3])
        reader = self.login("reader")[0]
        self.assertNotIn(b"Batch",call("/?project=1&folder=2",cookie=reader)[2])
        self.assertNotIn(b"Batch",call("/documents/1",cookie=reader)[2])
        self.assertEqual(call("/archive/tasks?project=1",cookie=reader)[0],404)
        self.assertNotEqual(call(route+"?project=1",cookie=reader)[0],200)

    def test_task_trash_keeps_documents_and_restores_selected_versions(self):
        from storage import purge_trash
        from archive import project_tasks
        self.browser_upload("a.md",b"guide")
        self.browser_upload("b.md",b"other")
        for name in ("First","Second"):
            self.assertEqual(self.archive_post("/archive/link-files",project=1,title=name,versions="[1]")[0],303)
        self.archive_post("/archive/progress",task=1,status="작업 중",done="verified")
        task = "/archive/tasks?task=1"
        page = call(task,cookie=self.owner)[2]
        self.assertIn(b"verified",page)
        with zipfile.ZipFile(io.BytesIO(call(task+"&export=1",cookie=self.owner)[2])) as package:
            self.assertEqual([name for name in package.namelist() if name.startswith("source/")],["source/01 작업 기록/a.md"])
        with database() as con:
            fields = {"job-"+str(r["id"]):r["updated"] for r in project_tasks(con,1)}
        route = "/archive/trash-tasks"
        reader,csrf = self.login("reader")
        self.assertEqual(call(route,"POST",urlencode(dict(csrf=csrf,**fields)).encode(),
                              "application/x-www-form-urlencoded",reader)[0],403)
        self.assertEqual(self.archive_post(route,**{**fields,"job-1":"stale"})[0],400)
        self.assertEqual(self.archive_post(route,**fields)[0],303)
        self.assertEqual(call(task,cookie=self.owner)[0],404)
        self.assertEqual(self.archive_post("/archive/task",project=1,task=1,title="gone")[0],404)
        self.assertNotIn(b"First",call("/archive/tasks",cookie=self.owner)[2])
        self.assertNotIn(b"First",call("/documents/1",cookie=self.owner)[2])
        self.assertIn(b"First",call("/archive/trash",cookie=self.owner)[2])
        with database() as con:
            self.assertFalse(project_tasks(con,1))
            batch = con.execute("SELECT batch FROM trash WHERE kind='task' AND item=1").fetchone()[0]
        self.assertEqual(self.archive_post("/archive/recover",batch=batch)[0],303)
        self.assertIn(b"verified",call(task,cookie=self.owner)[2])
        with database() as con:
            con.execute("UPDATE trash SET deleted='2000-01-01' WHERE kind='task'")
            purge_trash(con)
            self.assertEqual([tuple(r) for r in con.execute("SELECT * FROM task_versions")],[(1,1)])
            self.assertFalse(con.execute("PRAGMA foreign_key_check").fetchall())
        self.assertEqual(call("/versions/1/original",cookie=self.owner)[2],b"guide")

    def test_agent_handoff_and_pinned_source(self):
        body = self.archive_post("/settings/token",name="agent",inline=1,project="admin")[2]
        token = json.loads(body)["token"]

        def tool(op, fail=False, auth=token, **args):
            msg = {"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":op,"arguments":args}}
            result = json.loads(call("/mcp","POST",json.dumps(msg).encode(),"application/json",token=auth)[2])["result"]
            self.assertEqual(bool(result.get("isError")),fail,result)
            if not fail:
                return json.loads(result["content"][0]["text"])

        self.browser_upload("guide.md",b"# First")
        self.browser_upload("app.py",b"code")
        tool("create_task",project=1,title="Invalid",folders=[3],fail=True)
        tool("create_task",project=1,title="Invalid",documents=[True],fail=True)
        self.assertFalse(tool("list_tasks",project=1))
        task = tool("create_task",project=1,title="Session",documents=[1],instructions="Run local",checklist="Test")
        tid = task["task"]
        tool("get_task",task=tid,auth="test-only-token",fail=True)
        tool("get_task",project=2,task=tid,fail=True)
        tool("get_task_file",task=tid,version_id=2,fail=True)
        self.assertEqual(tool("link_task_files",task=tid,folders=[1,2],documents=[2])["linked"],1)
        self.browser_upload("guide.md",b"# Second",document=1)
        self.assertEqual(tool("link_task_files",task=tid,folders=[2])["linked"],0)
        self.assertEqual(tool("get_task_file",task=tid,version_id=1)["content"],"# First")
        tool("get_task_file",task=tid,version_id=3,fail=True)
        for _ in range(2):
            tool("update_task",task=tid,request_id="progress-100",done="Reproduced",next="Apply fix",status="작업 중")
        data = tool("get_task",project=1)
        self.assertEqual((data["file_count"],len(data["logs"]),data["title"]),(2,1,"Session"))
        self.assertIn("Apply fix",data["prompt"])
        self.assertIn("Run local",data["prompt"])
        self.assertEqual(data["logs"][0]["author"],"agent")
        tool("update_task",task=tid,status="wrong",fail=True)
        self.assertEqual(tool("complete_task",task=tid,done="Verified")["status"],"완료")
        self.assertEqual(tool("list_tasks",project=1,status="완료")[0]["id"],tid)
        self.archive_post("/archive/trash",kind="doc",item=1)
        tool("get_task_file",task=tid,version_id=1,fail=True)
        self.archive_post("/archive/trash",kind="project",item=1)
        tool("get_task",task=tid,fail=True)

    def test_reorder_only_in_project_settings(self):
        self.archive_post("/archive/task",project=1,title="Long title")
        page = call("/archive/tasks",cookie=self.owner)[2].decode()
        settings = call("/settings",cookie=self.owner)[2].decode()
        self.assertNotIn("project-order",settings.split("</aside>")[0])
        self.assertNotIn('data-dialog="project-order"',settings)
        self.assertNotIn('<dialog id="project-order"',settings)
        self.assertEqual(settings.count('<form id="project-order"'),1)
        self.assertIn('id="cancel-order"',settings)
        self.assertEqual(settings.count('class="order-moves"'),2)
        self.assertIn('id="project-rows"',settings)
        for url in ("/","/worklog","/trending","/archive/tasks","/settings?tab=accounts","/settings?tab=tokens"):
            self.assertNotIn("project-order",call(url,cookie=self.owner)[2].decode(),url)
        self.assertIn('class="job-status"',page)
        self.assertIn('class="job-edit"',page)
        result = self.archive_post("/settings/project-order",before="2,1",order="1,2",inline=1)
        self.assertEqual((result[0],json.loads(result[2])),(200,{"saved":True}))
        page = call("/archive/tasks",cookie=self.owner)[2].decode()
        self.assertLess(page.index('href="/?project=1"'),page.index('href="/?project=2"'))
        with database() as con:
            con.execute("INSERT INTO grants VALUES(2,1)")
        reader = call("/archive/tasks",cookie=self.login("reader")[0])[2].decode()
        self.assertNotIn("project-order",reader)
        self.assertNotIn('class="job-edit"',reader)

    def test_task_detail_actions(self):
        self.archive_post("/archive/task",project=1,title="Masking",instructions="check <tag>")
        page = call("/archive/tasks?task=1",cookie=self.owner)[2].decode()
        self.assertIn('id="task-settings"',page)
        self.assertIn('id="task-log"',page)
        self.assertIn('파일 연결',page)
        self.assertIn("check &lt;tag&gt;",page)
        self.assertNotIn("연결 버전 이후 변경 · 0건",page)
        download = call("/archive/tasks?task=1&export=1",cookie=self.owner)
        with zipfile.ZipFile(io.BytesIO(download[2])) as package:
            guide = package.read("guide.html").decode()
            self.assertIn('name="viewport"',guide)
            self.assertIn("check &lt;tag&gt;",guide)
        with database() as con:
            con.execute("INSERT INTO grants VALUES(2,1)")
        page = call("/archive/tasks?task=1",cookie=self.login("reader")[0])[2].decode()
        self.assertIn("check &lt;tag&gt;",page)
        self.assertNotIn('id="task-settings"',page)
        self.assertNotIn('action="/archive/progress"',page)

    def test_editor_save_options(self):
        self.browser_upload("Review.html",b"<p>before</p>")
        self.browser_upload("Review.html",b"<p>after</p>",document=1)
        page = call("/archive/editor?version=1",cookie=self.owner)[2].decode()
        self.assertEqual(page.count('data-dialog="save-options"'),1)
        self.assertIn('id="save-options"',page)
        self.assertIn('name="restore"',page)
        self.assertEqual(page.count('name="done" maxlength="500" form="edit-source"'),1)

    def test_viewer_file_tabs_keep_original(self):
        data = b'<nav data-file-tabs><button>One.java</button><button>Two.jsp</button></nav>'
        self.browser_upload("Review.html",data)
        page = call("/documents/1",cookie=self.owner)[2]
        url = re.search(rb'iframe .*? src="([^"]+)"',page)[1].decode()
        rendered = call(url,viewer=True)[2]
        self.assertIn(b"file-tabs-mode",rendered)
        self.assertIn(b"data-file-tabs",rendered)
        for item in ("source","original"):
            self.assertEqual(call("/versions/1/"+item,cookie=self.owner)[2],data)

    def test_workspace_tasks(self):
        self.task_pair()
        self.assertNotIn(b"/archive/offline",call("/archive/tasks",cookie=self.owner)[2])
        url = "/archive/tasks?review=1"
        self.assertNotIn("Two files",call(url,cookie=self.owner)[2].decode())
        self.archive_post("/archive/task",project=1,title="Waiting",status="검증 대기")
        self.assertIn("Waiting",call(url,cookie=self.owner)[2].decode())
        self.browser_upload("One.java",b"new content",document=1)
        self.assertIn("Two files",call(url,cookie=self.owner)[2].decode())
        self.assertNotIn("Two files",call(url,cookie=self.login("reader")[0])[2].decode())

    def test_source_edit_tags_restore_and_trash(self):
        self.assertEqual(self.browser_upload("App.java", b"class App {}")[0],303)
        self.assertIn(b"class App",call("/archive/editor?version=1",cookie=self.owner)[2])
        self.assertEqual(self.archive_post("/archive/save",version=1,head=1,content="class App { int i; }")[0],303)
        self.assertEqual(self.archive_post("/archive/save",version=1,head=1,content="stale")[0],400)
        self.assertEqual(self.archive_post("/archive/save",version=1,head=2,restore=1)[0],303)
        self.assertEqual(call("/versions/3/original",cookie=self.owner)[2],b"class App {}")
        self.archive_post("/archive/tags",document=1,tags="#accounting")
        self.assertIn(b"App.java",call("/?q=accounting",cookie=self.owner)[2])
        self.archive_post("/favorite",document=1)
        self.assertIn(b"App.java",call("/?favorites=1",cookie=self.owner)[2])
        self.archive_post("/archive/trash",kind="folder",item=2)
        self.assertEqual(call("/documents/1",cookie=self.owner)[0],404)
        with database() as con:
            batch = con.execute("SELECT batch FROM trash LIMIT 1").fetchone()[0]
        self.archive_post("/archive/recover",batch=batch)
        self.assertEqual(call("/versions/3/original",cookie=self.owner)[2],b"class App {}")
        self.archive_post("/archive/trash",kind="doc",item=1)
        with database() as con:
            con.execute("UPDATE trash SET deleted=datetime('now','-31 days')")
        initialize()
        with database() as con:
            self.assertEqual(con.execute("SELECT count(*) FROM versions").fetchone()[0],0)

    def test_task_delta_tracks_pinned_version_and_rejects_stale_download(self):
        import hashlib
        self.browser_upload("App.java", b"original")
        self.browser_upload("Keep.java", b"unchanged")
        self.archive_post("/archive/task", project=1, title="Switch", version=1)
        self.archive_post("/archive/task", project=1, task=1, title="Switch", version=2)
        for version, content in [(1, "middle"), (3, "latest")]:
            self.assertEqual(self.archive_post("/archive/save", version=version, head=version, content=content)[0], 303)
        page = call("/archive/tasks?task=1", cookie=self.owner)[2]
        self.assertIn(b"version=4&amp;base=1", page)
        revision = re.search(rb"revision=([0-9a-f]{64})",page)[1].decode()
        path = "/archive/tasks?task=1&export=changes&revision=" + revision
        self.assertEqual(call(path,cookie=self.login("reader")[0])[0],404)
        with zipfile.ZipFile(io.BytesIO(call(path,cookie=self.owner)[2])) as package:
            self.assertNotIn("viewer.html",package.namelist())
            self.assertEqual([p for p in package.namelist() if p.startswith("source/")], ["source/01 작업 기록/App.java"])
            self.assertEqual(package.read("source/01 작업 기록/App.java"), b"latest")
            self.assertIn(b"-original", package.read("changes.diff"))
            self.assertNotIn(b"middle", package.read("changes.diff"))
            item = json.loads(package.read("manifest.json"))["files"][0]
            self.assertEqual(item["baseSha256"], hashlib.sha256(b"original").hexdigest())
            self.assertEqual(item["sha256"], hashlib.sha256(b"latest").hexdigest())
        follow = self.archive_post("/archive/continue", task=1, revision=revision)
        self.assertEqual(follow[1]["Location"], "/archive/tasks?task=2")
        with zipfile.ZipFile(io.BytesIO(call("/archive/tasks?task=2&export=1",cookie=self.owner)[2])) as package:
            self.assertEqual(package.read("source/01 작업 기록/App.java"), b"latest")
            self.assertEqual(package.read("source/01 작업 기록/Keep.java"), b"unchanged")
        self.archive_post("/archive/save",version=4,head=4,content="original")
        self.assertEqual(self.archive_post("/archive/continue",task=1,revision=revision)[0],400)
        self.assertEqual(call(path,cookie=self.owner)[0],400)
        self.assertNotIn(b"export=changes", call("/archive/tasks?task=1",cookie=self.owner)[2])
        with zipfile.ZipFile(io.BytesIO(call("/archive/tasks?task=1&export=1",cookie=self.owner)[2])) as package:
            self.assertEqual(package.read("source/01 작업 기록/App.java"), b"original")

    def test_edit_task_files_and_rebuild_zip(self):
        self.task_pair()
        self.archive_post("/archive/save", version=1, head=1, content="release")
        path = "/archive/tasks?task=1"
        page = call(path,cookie=self.owner)[2].decode()
        self.assertIn('data-dialog="task-files"',page)
        self.assertIn('name="pin_1"',page)
        self.assertIn('value="3"',page)
        route = "/archive/task-files"
        with database() as con:
            con.execute("INSERT INTO grants VALUES(2,1)")
        reader, csrf = self.login("reader")
        self.assertNotIn(b'data-dialog="task-files"',call(path,cookie=reader)[2])
        fields = dict(task=1,pin_1=3,pin_2=0)
        self.assertEqual(call(route,"POST",urlencode(dict(fields,csrf=csrf)).encode(),
                              "application/x-www-form-urlencoded",reader)[0],403)
        self.assertEqual(self.archive_post(route,task=1,pin_1=2,pin_2=0)[0],400)
        self.assertEqual(self.archive_post(route,task=1,pin_1=3)[0],400)
        self.assertEqual(self.archive_post(route,**fields)[0],303)
        self.assertEqual(self.archive_post(route,**fields)[0],400)
        with zipfile.ZipFile(io.BytesIO(call(path+"&export=1",cookie=self.owner)[2])) as package:
            self.assertEqual(package.read("source/01 작업 기록/One.java"),b"release")
            self.assertNotIn("source/01 작업 기록/Two.java",package.namelist())
        self.assertEqual(call("/versions/2/original",cookie=self.owner)[0],200)
        self.assertEqual(self.archive_post(route,task=1,pin_3=1)[0],303)
        self.assertIn(b"version=3&amp;base=1",call(path,cookie=self.owner)[2])

    def test_task_log_persists_and_escapes_progress(self):
        self.archive_post("/archive/task", project=1, title="Switch")
        self.assertEqual(self.archive_post("/archive/progress",task=1,done="   ")[0],400)
        for msg in ["first", "<script>last</script>"]:
            self.assertEqual(self.archive_post("/archive/progress",task=1,done=msg,next="verify")[0],303)
        initialize()
        page = call("/archive/tasks?task=1",cookie=self.owner)[2]
        self.assertLess(page.index(b"&lt;script&gt;last"),page.index(b"first"))
        self.assertNotIn(b"<script>last", page)
        self.assertEqual(call("/archive/tasks?task=1",cookie=self.login("reader")[0])[0],404)
        with zipfile.ZipFile(io.BytesIO(call("/archive/tasks?task=1&export=1",cookie=self.owner)[2])) as package:
            resume = package.read("resume.txt")
            self.assertIn(b"verify",resume)
            self.assertNotIn(b"first",resume)

    def task_pair(self):
        for i,name in enumerate(["One.java","Two.java"],1):
            self.assertEqual(self.browser_upload(name,b"package demo.src;\n// src/main\n")[0],303)
            self.assertEqual(self.archive_post("/archive/task", project=1, task=1 if i>1 else "",title="Two files",version=i)[0],303)

    def proposed(self, data=b"", **args):
        import html
        body, kind = upload_body("changes.diff",data,self.csrf,2,task=args.pop("task",1),**args)
        status,_,page = call("/archive/review","POST",body.replace(b'name="file"',b'name="bundle"'),kind,self.owner)
        self.assertEqual(status,200,page[:900])
        self.review_page = page.decode()
        return {k:html.unescape(v) for k,v in re.findall(r'<input type="hidden" name="([^"]+)" value="([^"]*)"',page.decode())}

    def test_batch_tools_show_requirements_and_review_selection(self):
        self.task_pair()
        self.archive_post("/archive/task",project=1,title="Empty")
        empty = call("/archive/tasks?task=2",cookie=self.owner)[2].decode()
        self.assertIn("새 파일을 추가하는 패치",empty)
        self.assertIn('name="bundle" required',empty)
        page = call("/archive/tasks?task=1",cookie=self.owner)[2].decode()
        self.assertIn('name="bundle" accept=',page)
        self.assertIn('name="java_only"',page)
        self.proposed(old="src/main",new="src/next")
        self.assertIn('id="picked-count"',self.review_page)
        self.assertIn('name="pick_1"',self.review_page)

        self.archive_post("/archive/trash",kind="doc",item=1)
        partial = call("/archive/tasks?task=1",cookie=self.owner)[2].decode()
        self.assertIn("휴지통에서 연결 파일을 복원",partial)
        self.assertNotIn('id="batch-edit"',partial)

    def test_patch_review_selective_save_and_conflict(self):
        self.task_pair()
        change = b"--- a/One.java\n+++ b/One.java\n@@ -1,2 +1,2 @@\n package demo.src;\n-// src/main\n+// changed\n"
        fields = self.proposed(change,package="demo.src",replacement="new.app")
        self.assertIn("signature",fields)
        self.assertEqual(self.archive_post("/archive/review",**fields,pick_1="1")[0],303)
        self.assertEqual(call("/versions/3/original",cookie=self.owner)[2],b"package new.app;\n// changed\n")
        self.assertEqual(self.archive_post("/archive/review",**fields,pick_2="1",pick_1="1")[0],400)
        with database() as con:
            self.assertEqual(con.execute("SELECT count(*) FROM versions").fetchone()[0],3)
            self.assertEqual(set(r[0] for r in con.execute("SELECT version FROM task_versions WHERE task=2")),{2,3})

    def test_review_resolves_each_conflict_and_rechecks_server(self):
        self.task_pair()
        for doc, name in enumerate(("One.java","Two.java"),1):
            self.assertEqual(self.browser_upload(name,b"// server <new>",document=doc)[0],303)
        fields = self.proposed(package="demo.src",replacement="new.app")
        self.assertIn("서버 최신본 v2", self.review_page)
        self.assertIn("server &lt;new&gt;", self.review_page)
        self.assertNotIn("server <new>", self.review_page)
        self.assertEqual(self.archive_post("/archive/review",**fields,pick_1="1")[0],400)
        self.assertEqual(self.browser_upload("Two.java",b"// server v3",document=2)[0],303)
        self.assertEqual(self.archive_post("/archive/review",**fields,pick_1="incoming",pick_2="server")[0],400)
        fields = self.proposed(package="demo.src",replacement="new.app")
        self.assertEqual(self.archive_post("/archive/review",**fields,pick_1="incoming",pick_2="server")[0],303)
        with database() as con:
            self.assertEqual({r[0] for r in con.execute("SELECT version FROM task_versions WHERE task=2")},{5,6})
            self.assertEqual(con.execute("SELECT count(*) FROM versions").fetchone()[0],6)
        self.assertEqual(call("/versions/3/original",cookie=self.owner)[2],b"// server <new>")
        self.assertIn(b"package new.app",call("/versions/6/original",cookie=self.owner)[2])

    def test_review_can_skip_conflict_and_reuse_identical_head(self):
        self.task_pair()
        fields = self.proposed(package="demo.src",replacement="new.app")
        self.browser_upload("One.java",b"package new.app;\n// src/main\n",document=1)
        self.assertEqual(self.archive_post("/archive/review",**fields,pick_2="1")[0],303)
        fields = self.proposed(package="demo.src",replacement="new.app")
        self.assertEqual(self.archive_post("/archive/review",**fields,pick_1="server")[0],303)
        with database() as con:
            self.assertEqual({r[0] for r in con.execute("SELECT version FROM task_versions WHERE task=3")},{2,3})
            self.assertEqual(con.execute("SELECT count(*) FROM versions").fetchone()[0],4)

    def test_path_copy_and_invalid_hunks(self):
        from workbench import apply_patch, patches
        self.task_pair()
        fields = self.proposed(old="01 작업 기록",new="app/src")
        self.assertEqual(self.archive_post("/archive/review",**fields,pick_1="1")[0],303)
        with zipfile.ZipFile(io.BytesIO(call("/archive/tasks?task=2&export=1",cookie=self.owner)[2])) as z:
            self.assertIn("source/app/src/One.java",z.namelist())
            self.assertIn("source/01 작업 기록/Two.java",z.namelist())
        with self.assertRaises(ValueError):
            patches("--- a/../file\n+++ b/../file\n@@ -1 +1 @@\n-x\n+y")
        with self.assertRaises(ValueError):
            apply_patch("changed\n",patches("--- a/file\n+++ b/file\n@@ -1 +1 @@\n-x\n+y")["file"])
        self.assertEqual(apply_patch("old",patches("--- a/file\n+++ b/file\n@@ -1 +1 @@\n-old\n\\ No newline at end of file\n+new\n\\ No newline at end of file")["file"]),"new")

    def test_import_modified_bundle_with_hash(self):
        self.task_pair()
        out = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(call("/archive/tasks?task=1&export=1",cookie=self.owner)[2])) as z, zipfile.ZipFile(out,"w") as result:
            for name in z.namelist():
                result.writestr(name,b"class One {}" if name.endswith("One.java") else z.read(name))
        fields = self.proposed(out.getvalue())
        self.assertEqual(self.archive_post("/archive/review",**fields,pick_1="1")[0],303)
        self.assertEqual(call("/versions/3/original",cookie=self.owner)[2],b"class One {}")

    def test_git_patch_add_delete_rename_keeps_base(self):
        self.task_pair()
        diff = (b"diff --git a/One.java b/New.java\nsimilarity index 100%\nrename from One.java\nrename to New.java\n"
                b"diff --git a/Two.java b/Two.java\ndeleted file mode 100644\nindex aaa..000\n"
                b"--- a/Two.java\n+++ /dev/null\n@@ -1,2 +0,0 @@\n-package demo.src;\n-// src/main\n"
                b"diff --git a/src/Added.java b/src/Added.java\nnew file mode 100644\n"
                b"--- /dev/null\n+++ b/src/Added.java\n@@ -0,0 +1 @@\n+class Added {}\n")
        fields = self.proposed(diff)
        for label in ("추가", "삭제", "이름 변경"):
            self.assertIn(label,self.review_page)
        self.assertEqual(self.archive_post("/archive/review",**fields,pick_1="1",pick_2="1",pick_add_0="1")[0],303)
        for tid, expected in [(1,{"01 작업 기록/One.java","01 작업 기록/Two.java"}),(2,{"01 작업 기록/New.java","src/Added.java"})]:
            with zipfile.ZipFile(io.BytesIO(call(f"/archive/tasks?task={tid}&export=1",cookie=self.owner)[2])) as z:
                self.assertEqual({f[7:] for f in z.namelist() if f.startswith("source/")},expected)

    def test_large_review_preserves_picks_across_parts(self):
        for i,name in enumerate(("One.java","Two.java"),1):
            self.browser_upload(name,b"package demo.src;\n" + b"// padding\n"*4 + b"x"*(2*1024*1024))
            self.archive_post("/archive/task",project=1,task="" if i==1 else 1,title="Split",version=i)
        fields = self.proposed(package="demo.src",replacement="new.app",java_only="1")
        self.assertIn("묶음 1 / 2",self.review_page)
        self.assertNotIn("pick_2",self.review_page)
        status,_,page = self.archive_post("/archive/review",**fields,part="2",pick_1="1")
        self.assertEqual(status,200)
        self.assertIn("묶음 2 / 2",page.decode())
        self.assertIn(b'type="hidden" name="pick_1" value="1"',page)
        self.assertIn(b'name="pick_2"',page)
        self.assertEqual(self.archive_post("/archive/review",**fields,pick_1="1",pick_2="1")[0],303)
        with database() as con:
            self.assertEqual(con.execute("SELECT count(*) FROM versions WHERE n=2").fetchone()[0],2)

    def test_git_empty_file_add_and_delete(self):
        self.task_pair()
        fields = self.proposed(b"diff --git a/empty.java b/empty.java\nnew file mode 100644\nindex 0000000..e69de29\n")
        self.assertEqual(self.archive_post("/archive/review",**fields,pick_add_0="1")[0],303)
        self.assertEqual(call("/versions/3/original",cookie=self.owner)[2],b"")
        fields = self.proposed(b"diff --git a/empty.java b/empty.java\ndeleted file mode 100644\nindex e69de29..0000000\n",task=2)
        self.assertEqual(self.archive_post("/archive/review",**fields,pick_3="1")[0],303)
        with database() as con:
            self.assertEqual([r[0] for r in con.execute("SELECT task FROM task_versions WHERE version=3")],[2])
        from workbench import patches
        with self.assertRaises(ValueError):
            patches("diff --git a/b.java b/b.java\nnew file mode 100644\nindex 0000000..1234567\n")

    def test_git_quoted_rename_preserves_exact_bytes(self):
        original = b"line1\r\nline2\n"
        self.browser_upload("One.java",original)
        self.archive_post("/archive/task",project=1,title="Rename",version=1)
        fields = self.proposed(b'diff --git a/One.java "b/\\355\\225\\234.java"\n'
                               b'rename from One.java\nrename to "\\355\\225\\234.java"\n')
        self.assertIn("한.java", self.review_page)
        self.assertEqual(self.archive_post("/archive/review",**fields,pick_1="1")[0],303)
        self.assertEqual(call("/versions/2/original",cookie=self.owner)[2],original)

    def test_partial_delete_and_stale_delete_rejected(self):
        self.task_pair()
        partial = b"--- a/One.java\n+++ /dev/null\n@@ -1 +0,0 @@\n-package demo.src;\n"
        body, kind = upload_body("bad.diff",partial,self.csrf,2,task=1)
        self.assertEqual(call("/archive/review","POST",body.replace(b'name="file"',b'name="bundle"'),kind,self.owner)[0],400)
        self.browser_upload("One.java",b"changed",document=1)
        fields = self.proposed(partial.replace(b"-1 ",b"-1,2 ")+b"-// src/main\n")
        self.assertNotIn('value="incoming"',self.review_page)
        self.assertEqual(self.archive_post("/archive/review",**fields,pick_1="incoming")[0],400)

    def test_diff_conflicting_destination_rolls_back(self):
        self.task_pair()
        fields = self.proposed(b"--- a/Two.java\n+++ b/Taken.java\n@@ -1 +1 @@\n-package demo.src;\n+package x;\n",
                               package="demo.src",replacement="new.app")
        self.browser_upload("taken.java",b"class Taken {}")
        self.assertEqual(self.archive_post("/archive/review",**fields,pick_1="1",pick_2="1")[0],400)
        with database() as con:
            self.assertEqual(con.execute("SELECT count(*) FROM versions").fetchone()[0],3)
            self.assertEqual(con.execute("SELECT count(*) FROM tasks").fetchone()[0],1)

    def test_java_declarations_preserve_comments_literals_and_other_files(self):
        raw = (b"/*\nimport demo.src.Ignore;\n*/\npackage demo.src.sub;\nimport static demo.src.Foo.*;\n"
               b"import /* demo.src */ demo.src.Other;\nimport demo.src2.Foo;\n// import demo.src.No;\nString s=\"demo.src\";\n"
               b'String t="""\nimport demo.src.No;\n""";\n')
        for i,name in enumerate(("App.java","Info.txt"),1):
            self.browser_upload(name,raw)
            self.archive_post("/archive/task",project=1,task="" if i==1 else 1,title="Java",version=i)
        fields = self.proposed(package="demo.src",replacement="new.app",java_only="1")
        self.assertNotIn("pick_2",self.review_page)
        self.assertEqual(self.archive_post("/archive/review",**fields,pick_1="1")[0],303)
        self.assertEqual(call("/versions/3/original",cookie=self.owner)[2],
                         raw.replace(b"package demo.src.",b"package new.app.").replace(b"static demo.src.",b"static new.app.")
                         .replace(b"*/ demo.src.",b"*/ new.app."))

    def test_old_screen_writer_after_upgrade(self):
        self.browser_upload("Page.html",b"<p>first</p>")
        self.archive_post("/archive/screen",version=1,content="FreshContent")
        with database() as con:
            con.execute("INSERT OR REPLACE INTO screen_text VALUES(?,?)",(1,"RollbackContent"))
        self.assertRegex(call("/?q=RollbackContent",cookie=self.owner)[2].decode(),r"색인 갱신 · v1 · <time")
        self.archive_post("/archive/screen",version=1,content="")
        self.assertNotIn("색인 갱신",call("/",cookie=self.owner)[2].decode())

    def test_screen_index_timestamp_stale_and_upgrade(self):
        self.browser_upload("Page.html",b"<p>first</p>")
        with database() as con:
            con.execute("DROP TABLE screen_text")
            con.execute("CREATE TABLE screen_text(version_id INTEGER PRIMARY KEY,content TEXT NOT NULL)")
            con.execute("INSERT INTO screen_text VALUES(1,'LegacyContent')")
        initialize()
        self.assertIn("시각 미상",call("/?q=LegacyContent",cookie=self.owner)[2].decode())
        self.archive_post("/archive/screen",version=1,content="FreshContent")
        self.assertRegex(call("/documents/1",cookie=self.owner)[2].decode(),r"색인 갱신.*\d{4}-\d\d-\d\d")
        self.browser_upload("Page.html",b"<p>second</p>",document=1)
        self.assertIn("색인 갱신 필요",call("/",cookie=self.owner)[2].decode())
        self.assertNotIn("Page.html",call("/?q=FreshContent",cookie=self.owner)[2].decode())
        self.archive_post("/archive/screen",version=2,content="UpdatedContent")
        self.assertNotIn("색인 갱신 필요",call("/",cookie=self.owner)[2].decode())

    def test_folder_scope_screen_search_and_revocation(self):
        self.browser_upload("allowed.html",b"<p>Allowed</p>")
        self.archive_post("/archive/screen",version=1,content="DynamicOnly")
        with database() as con:
            con.execute("INSERT INTO folders VALUES(4,1,'01 작업 기록/child')")
        for fid,title in [(1,"Private"),(4,"Child")]:
            data,kind=upload_body(title+".html",f"<p>{title}</p>".encode(),self.csrf,fid)
            self.assertEqual(call("/upload","POST",data,kind,self.owner)[0],303)
        self.archive_post("/archive/task",project=1,title="HiddenTask",version=2)
        self.archive_post("/settings/folder-access",user=2,folder=2,action="grant")
        reader,csrf=self.login("reader")
        home=call("/?project=1",cookie=reader)[2]
        self.assertIn(b"allowed.html",home)
        self.assertIn(b"Child.html",home)
        self.assertNotIn(b"Private.html",home)
        self.assertIn(b"allowed.html",call("/?q=DynamicOnly",cookie=reader)[2])
        for path in ["/documents/2","/archive/editor?version=2","/versions/2/original","/archive/tasks?task=1&export=1","/projects/1/resume"]:
            self.assertEqual(call(path,cookie=reader)[0],404,path)
        self.assertIn(b"allowed.html",call("/archive/editor?version=1",cookie=reader)[2])
        page=call("/documents/1",cookie=reader)[2]
        preview=re.search(rb'iframe .*? src="([^"]+)"',page)[1].decode()
        self.assertEqual(call(preview,viewer=True,cookie=reader)[0],200)
        self.archive_post("/settings/folder-access",user=2,folder=2,action="revoke")
        self.assertEqual(call(preview,viewer=True,cookie=reader)[0],404)
        self.assertNotIn(b"allowed.html",call("/?q=DynamicOnly",cookie=reader)[2])

    @unittest.skipUnless(__import__("shutil").which("tesseract"),"NAS container OCR engine required")
    def test_real_ocr(self):
        self.browser_upload("Demo.java", b"class Demo {}")
        sample = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAhcAAABpAQAAAAChFTx9AAADYUlEQVR4nO1XO3LbMBB9IJmIhSdkqSrUEXQCi5OLxMdIkYmQTIocw7kJnaRw6SPQTuMS9riAZyBsZkGCBCA7jRsXfIUE4fOweLvYhQThpaDsxRTAwhFj0SPGokeMRY/XqwcJABeboPexSKYd/rsXESnsyCInvSdFQEXUgQyQEyfsU0BQj71yHfSXCET9jiZY5le4goX1rPdAizbeqcf51DqgxfllcpZzaDyApLcMxFMjtFBT+wFXJE3CIayBarrO90m70vMSh9zosdVBQQdWj3qs6Ct1e904PSrqd7qxKzOc+JpsQ2Qryl2DKKf+S26qLtCDHVDiDBfy4LdeQ5+xp0LUGK08ANdf35ht6MUMoBqEbI6UoofE54jCbrzxhpe0aGuZxliN7xD+xBnrl/gFGDe+ZUWsRployiiBmVkg1ixA36LAJpg7cVQcTGbqvJm2nfF++Orc6pNoyNtRJ+a/f8aOHDhznwlHEgv2qSP4xgn7DYCONRUPwzo7df5JKbJb39qO3yqx4yDd+TdjlznSAnj0DXfgG+BnwiF/RPMvjykE6zWjw+O3hKOddgFwJ9pB3AsxxsC1KCDvQ44i9gxzbBJPymNDWgq9Jl2CiDjWHH0z8mMKbHE1/6CSE0TMsYqyAeIAGlDB3wR2YI2VSu/LpyAkKj26b0fjsobzogq2YceVXcKxCi0rkhQ24F2wjW6drDGHTw4OWRK2A0RguztHn3JsufdmnK2D2zfj49y8TurS2M4CWsnB+IDn8SH5nQGHNsoocFYcolmPMghUKpJRb5OaRTnl2/ekKANsmVjJHL3LXCjQ4Y59yWGbJOVQdLNNQjkbTdGAnPx1VKOi8suu5Swd2aGg8dlFsEMta+AXIvTB4ZRE2aV1jm1wlat325ecJZJ7p4LDsWt7Z8zMIQyusIOpMzVs35U9xY+HTE8125lYqEhzIpJ7QX3T7awwK6rINCbXleEng6uVTiDra+VvkhDWrfO1ktsdclLA3r09KrKNBZqYQ2I1cfCAGwvfHxsUOOEbIYdIUuKoviRhCPk20XSNNTK85crBSwWHQ5fmIJ/QB5ytEz2GAzVExluo+dUUYhp5AlYs/5Ff7Vv7pchezICFI8GiaYxFjxiLHjEWPWIsesRY9Iix6BFj0SPGogci/ANRd7rfFBEaZgAAAABJRU5ErkJggg==")
        body,kind = upload_body("sample.png",sample,self.csrf,2,version=1,op="recognize")
        status,_,raw = call("/archive/capture","POST",body.replace(b'name="file"',b'name="image"'),kind,self.owner)
        self.assertEqual(status,200,raw)
        self.assertIn("SOURCE",json.loads(raw)["text"])
        with database() as con:
            self.assertEqual(con.execute("SELECT count(*) FROM captures").fetchone()[0],0)

    def test_capture_storage_and_ocr(self):
        self.browser_upload("Test.java", b"class A{}")
        png=base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=")
        body,kind=upload_body("photo.png",png,self.csrf,2,version=1,op="save")
        self.assertEqual(call("/archive/capture","POST",body.replace(b'name="file"',b'name="image"'),kind,self.owner)[0],200)
        self.assertEqual(call("/archive/photo?id=1",cookie=self.owner)[2],png)
        self.assertNotEqual(call("/archive/photo?id=1",cookie=self.login("reader")[0])[0],200)
        with patch("subprocess.run",return_value=subprocess.CompletedProcess([],0,stdout=b"class Example")):
            self.assertIn(b"class Example",self.archive_post("/archive/capture",version=1,photo=1,op="recognize")[2])
        self.archive_post("/archive/capture",version=1,photo=1,op="remove")
        self.assertEqual(call("/archive/photo?id=1",cookie=self.owner)[0],404)

    def test_upload_check_and_concurrent_change(self):
        from archive import file_info
        self.assertEqual(self.browser_upload("A.java",b"class A {}")[0],303)
        def check(item):
            result = self.archive_post("/upload/check",folder=2,items=json.dumps([item]))
            self.assertEqual(result[0],200)
            return json.loads(result[2])[0]
        same = file_info("A.java",b"class A {}")
        self.assertTrue(check(same)["same"])
        self.assertFalse(check(file_info("A.java",b"class A {}",[("log.txt",b"note")]))["same"])
        self.assertEqual(check(file_info("B.java",b"class A {}"))["other"],"A.java")
        self.assertEqual(self.browser_upload("A.java",b"class A {}",expected=1)[0],400)
        changed = check(file_info("A.java",b"class A {int x;}"))
        self.assertFalse(changed["same"])
        self.assertEqual(self.browser_upload("A.java",b"class A {int x;}",expected=changed["head"])[0],303)
        self.assertEqual(check(same)["old"],1)
        self.assertEqual(self.browser_upload("A.java",b"stale",expected=changed["head"])[0],400)
        with database() as con:
            self.assertEqual(con.execute("SELECT count(*) FROM versions").fetchone()[0],2)
        reader,csrf = self.login("reader")
        self.assertEqual(call("/folder-files?folder=2",cookie=reader)[0],404)
        self.assertEqual(call("/upload/check","POST",urlencode(dict(csrf=csrf,folder=2,items=json.dumps([same]))).encode(),
                              "application/x-www-form-urlencoded",reader)[0],403)
        self.assertEqual(json.loads(call("/folder-files?folder=2",cookie=self.owner)[2])[0]["filename"],"A.java")

    def test_zip_attachment_directory_is_part_of_original(self):
        from archive import file_info
        out = io.BytesIO()
        with zipfile.ZipFile(out,"w") as z:
            z.writestr("index.html", b"hello")
            z.writestr("attachments/readme.txt", b"internal")
        self.assertEqual(self.browser_upload("demo.zip",out.getvalue())[0],303)
        for extras in ([], [("note.txt",b"external")]):
            info = file_info("demo.zip",out.getvalue(),extras)
            status,_,raw = self.archive_post("/upload/check",folder=2,items=json.dumps([info]))
            self.assertEqual(status,200)
            self.assertEqual(json.loads(raw)[0]["same"],not extras)

    def test_same_name_documents_require_explicit_choice(self):
        from archive import file_info
        self.browser_upload("demo.html",b"one")
        self.assertEqual(self.browser_upload("demo.html",b"two",separate=1,expected=1)[0],303)
        def check(data):
            info = file_info("demo.html",data)
            status,_,raw = self.archive_post("/upload/check",folder=2,items=json.dumps([info]))
            self.assertEqual(status,200)
            return json.loads(raw)[0]
        self.assertTrue(check(b"one")["same"])
        self.assertTrue(check(b"two")["same"])
        options = check(b"three")["choices"]
        self.assertEqual({r["doc"] for r in options},{1,2})
        self.assertEqual(self.browser_upload("demo.html",b"three",expected=0)[0],400)
        self.assertEqual(self.browser_upload("demo.html",b"three",document=2,expected=2)[0],303)
        self.assertEqual(check(b"three")["doc"],2)

    def test_batch_review_keeps_only_chosen_changes(self):
        from archive import import_files
        with database() as con:
            folder = con.execute("SELECT * FROM folders WHERE id=2").fetchone()
            owner = {"name":"owner"}
            import_files(con,folder,[("Demo/A.java",b"a"),("Demo/B.java",b"b")],owner)
            with self.assertRaises(ValueError):
                import_files(con,folder,[("Demo/B.java",b"b")],owner,{"Demo/B.java":2})
            with self.assertRaises(ValueError):
                import_files(con,folder,[("Demo/B.java",b"new")],owner,{"Demo/B.java":0})
            import_files(con,folder,[("Demo/B.java",b"new")],owner,{"Demo/B.java":2})
            self.assertEqual(con.execute("SELECT count(*) FROM versions").fetchone()[0],3)
            self.assertEqual(con.execute("SELECT count(*) FROM tasks").fetchone()[0],0)

    def test_markdown_preview_and_source(self):
        raw = b"# Heading\n\n| A | B |\n|---|---|\n| 1 | 2 |\n\n<script>bad()</script>\n\n[x](javascript:alert(1))"
        for did, ext in enumerate(("MD", "markdown"), 1):
            self.assertEqual(self.browser_upload("guide." + ext, raw)[0], 303)
            page = call(f"/documents/{did}", cookie=self.owner)[2]
            self.assertIn(b'<article class="markdown"><h1>Heading</h1>', page)
            self.assertIn(b"<table>", page)
            self.assertNotIn(b"<script>bad()", page)
            self.assertNotIn(b'href="javascript:', page)
            self.assertEqual(call(f"/versions/{did}/source", cookie=self.owner)[2], raw)

    def test_encrypted_zip_is_kept_locked(self):
        # ZipCrypto fixture containing src/app.py, password demo.
        raw = base64.b64decode(
            "UEsDBBQACQAIAAFalV0AAAAAAAAAAAAAAAAKAAkAc3JjL2FwcC5weVVUBQAB4YsoawGcwTGlQal3"
            "FvDBDeeIEOfCee9uMs3SUEsHCAVmezEXAAAACQAAAFBLAQIAAxQACQAIAAFalV0FZnsxFwAAAAkA"
            "AAAKAAkAAAAAAAAAAACkgQAAAABzcmMvYXBwLnB5VVQFAAHhiyhrUEsFBgAAAAABAAEAQQAAAFgA"
            "AAAAAA==")
        self.assertEqual(self.browser_upload("private.zip", raw)[0], 303)
        self.assertNotIn(b'/archive/tasks?task=1',call("/documents/1",cookie=self.owner)[2])
        self.assertEqual(self.archive_post("/archive/task",project=1,title="Review",version=1)[0],303)
        self.assertIn(b'/archive/tasks?task=1',call("/documents/1",cookie=self.owner)[2])
        self.assertIn(b'/documents/1?version=1',call("/archive/tasks?task=1",cookie=self.owner)[2])
        export = call("/archive/tasks?task=1&export=1", cookie=self.owner)[2]
        with zipfile.ZipFile(io.BytesIO(export)) as package:
            self.assertEqual(package.read("source/01 작업 기록/private.zip"), raw)
            self.assertNotIn(b"private.zip",package.read("changes.diff"))
        for path in ("/documents/1", "/documents/1?pane=1"):
            status, _, html = call(path, cookie=self.owner)
            self.assertEqual(status, 200)
            self.assertIn(b'class="zip-reader"', html)
            self.assertNotIn(b"src/app.py", html)
            self.assertNotIn(b'data-tab="source"', html)
        self.assertEqual(call("/archive/editor?version=1", cookie=self.owner)[0], 400)
        self.assertEqual(call("/versions/1/original", cookie=self.owner)[2], raw)
        self.assertEqual(call("/versions/1/original", cookie=self.login("reader")[0])[0], 404)
        self.assertEqual(call("/static/zip-native.min.js")[0], 200)
        payload = {"request_id":"locked-source", "folder":2,
                   "sources":[{"filename":"dir/source.zip", "base64":base64.b64encode(raw).decode()}]}
        self.assertEqual(call("/api/import","POST",json.dumps(payload).encode(),"application/json",token="test-only-token")[0], 201)
        with database() as con:
            self.assertEqual([row[0] for row in con.execute("SELECT body FROM versions")], ["",""])
            self.assertEqual([row[0] for row in con.execute("SELECT data FROM assets")], [raw,raw])
        token = json.loads(self.archive_post("/settings/token",name="manager",inline=1,project="admin")[2])["token"]
        data = dict(filename="locked.zip",folder=2,base64=base64.b64encode(raw).decode(),request_id="locked-upload",done="ZIP ready")
        for code in (201,200):
            status, _, body = call("/api/upload","POST",json.dumps(data).encode(),"application/json",token=token)
            self.assertEqual(status,code)
            self.assertNotIn("task",json.loads(body))
        with database() as con:
            self.assertEqual(con.execute("SELECT count(*) FROM tasks").fetchone()[0],1)
            self.assertEqual(con.execute("SELECT done FROM notes WHERE version_id=3").fetchone()[0],"ZIP ready")
        self.assertEqual(self.archive_post("/archive/task",project=1,title="Locked",version=3)[0],303)
        for operation in (dict(operation="get_task",task=2),dict(operation="get_task_file",task=2,version_id=3)):
            status, _, body = call("/api/manage","POST",json.dumps(operation).encode(),"application/json",token=token)
            self.assertEqual(status,200)
            result = json.loads(body)
            self.assertNotIn(b"src/app.py",body)
            if "files" in result:
                self.assertTrue(result["files"][0]["locked"])
                self.assertNotIn("ZIP ready",result["prompt"])
            else:
                self.assertTrue(result["locked"])
                self.assertNotIn("content",result)

    @patch("storage.ZIP_CHUNK", 256)
    @patch("storage.LIMIT", 1024)
    @patch("app.ZIP_CHUNK", 256)
    def test_chunked_zip(self):
        out = io.BytesIO()
        with zipfile.ZipFile(out,"w") as package:
            package.writestr("first.py", b"x"*700)
            package.writestr("second.py", b"y"*700)
        raw = out.getvalue()
        def stage():
            key = ""
            fingerprint = hashlib.sha256()
            for pos in range(0,len(raw),256):
                part = raw[pos:pos+256]
                fingerprint.update(hashlib.sha256(part).digest())
                url = f"/upload/zip-chunk?pos={pos}&upload={key}"
                result = call(url,"POST",part,cookie=self.owner,HTTP_X_CSRF=self.csrf)
                self.assertEqual(result[0],200)
                key = json.loads(result[2])["upload"]
            return dict(upload=key, hash=fingerprint.hexdigest(), size=len(raw), filename="big.ZIP")

        self.assertEqual(call("/upload/zip-chunk?pos=0","POST",raw[:256],cookie=self.owner)[0],403)
        item = stage()
        check = dict(name="big.ZIP", size=len(raw), hash=item["hash"], extras={})
        def resume(info):
            reply = self.archive_post("/upload/check",folder=2,items=json.dumps([info]))
            return json.loads(reply[2])[0].get("resume")
        self.assertEqual(resume(check),dict(upload=item["upload"],pos=len(raw)))
        self.assertIsNone(resume(dict(check,hash="0"*64)))
        self.assertEqual(call("/api/zip-chunk?pos=256&upload="+item["upload"],"POST",b"x",token="test-only-token")[0],400)
        self.assertEqual(self.archive_post("/upload",folder=2,zips=json.dumps([dict(item,hash="0"*64)]))[0],400)
        self.assertEqual(self.archive_post("/upload",folder=2,zips=json.dumps([item]),expected=0)[0],303)
        self.assertEqual(self.archive_post("/upload",folder=2,zips=json.dumps([item]))[0],400)
        url = "/versions/1/original"
        self.assertEqual(call(url,cookie=self.owner)[2],raw)
        self.assertEqual(call(url,cookie=self.login("reader")[0],HTTP_RANGE="bytes=1-10")[0],404)
        status, headers, data = call(url,cookie=self.owner,HTTP_RANGE="bytes=250-260")
        self.assertEqual((status,headers["Content-Range"],data),(206,f"bytes 250-260/{len(raw)}",raw[250:261]))
        self.assertEqual(call(url,cookie=self.owner,HTTP_RANGE="bytes=-7")[2],raw[-7:])
        self.assertEqual(call(url,cookie=self.owner,HTTP_RANGE="bytes=9999-")[0],416)
        self.assertIn(b'data-range="1"',call("/documents/1",cookie=self.owner)[2])
        self.assertEqual(self.archive_post("/archive/task",project=1,title="Large ZIP",version=1)[0],303)
        self.assertIn(b'class="task-download" href="/versions/1/original"',call("/archive/tasks?task=1",cookie=self.owner)[2])
        check = dict(name="big.ZIP",size=len(raw),hash=item["hash"],extras={})
        self.assertTrue(json.loads(self.archive_post("/upload/check",folder=2,items=json.dumps([check]))[2])[0]["same"])
        self.assertEqual(self.archive_post("/archive/save",version=1,head=1,restore=1)[0],303)
        self.assertEqual(call("/versions/2/original",cookie=self.owner)[2],raw)
        self.assertEqual(self.archive_post("/archive/import",folder=2,zips=json.dumps([stage()]),extract=1)[0],303)
        self.assertEqual(call("/versions/3/original",cookie=self.owner)[2],b"x"*700)
        with database() as con:
            self.assertEqual(con.execute("SELECT count(*) FROM zip_uploads").fetchone()[0],1)
            from storage import purge_trash
            con.execute("INSERT INTO trash VALUES('doc',1,'test',datetime('now','-31 days'))")
            purge_trash(con)
            self.assertEqual(con.execute("SELECT count(*) FROM zip_parts").fetchone()[0],0)

    def test_registered_zip_original_and_current_files(self):
        from storage import upload
        out = io.BytesIO()
        with zipfile.ZipFile(out,"w") as package:
            package.writestr("src/hello.md", b"before")
            package.writestr("bin/app.exe", b"binary")
        raw = out.getvalue()
        data, kind = upload_body("demo.zip",raw,self.csrf,2,extract=1)
        data = data.replace(b'name="file"',b'name="sources"')
        self.assertEqual(call("/archive/import","POST",data,kind,self.owner)[0],303)
        self.assertEqual(call("/archive/import","POST",data,kind,self.owner)[0],400)
        with database() as con:
            root,vid = con.execute("SELECT folder_id,version_id FROM zip_folders").fetchone()
            folder = con.execute("SELECT * FROM folders WHERE path='01 작업 기록/demo/src'").fetchone()
            child = folder["id"]
            upload(con,folder,"hello.md",b"after",[],{},"owner",1)
            con.execute("INSERT INTO folder_grants VALUES(2,?)",(root,))
        def page(path):
            status,_,body = call(path,cookie=self.owner)
            self.assertEqual(status,200)
            return body.decode()
        self.assertNotIn("hello.md",page("/"))
        self.assertIn("hello.md",page("/?q=after"))
        self.assertIn("hello.md",page(f"/?project=1&folder={child}"))
        self.assertIn("등록 폴더 열기",page(f"/documents/{vid}"))
        self.assertIn("등록 폴더 열기",page("/?project=1&folder=2"))
        url = f"/folders/{root}/documents.zip"
        self.assertIn(url,page(f"/?project=1&folder={root}"))
        status, headers, payload = call(url,cookie=self.owner)
        self.assertEqual((status, headers["Content-Length"]), (200, str(len(payload))))
        with zipfile.ZipFile(io.BytesIO(payload)) as package:
            self.assertEqual(package.namelist(), ["src/hello.md"])
            self.assertEqual(package.read("src/hello.md"), b"after")
        self.assertEqual(call(f"/versions/{vid}/original",cookie=self.owner)[2],raw)
        reader,_ = self.login("reader")
        self.assertEqual(call(url,cookie=reader)[0],404)
        self.assertNotIn(url,call(f"/?project=1&folder={root}",cookie=reader)[2].decode())
        with database() as con:
            upload(con,folder,"hello.md",b"duplicate",[],{},"owner")
        self.assertEqual(call(url,cookie=self.owner)[0],409)

    def test_archive_only_zip_and_extract_limits(self):
        out = io.BytesIO()
        with zipfile.ZipFile(out,"w",zipfile.ZIP_DEFLATED) as package:
            for i in range(2001):
                package.writestr(f"src/{i}.txt", "abc"*500)
        raw = out.getvalue()
        self.assertEqual(self.browser_upload("many.zip", raw)[0],303)
        self.assertEqual(call("/versions/1/original",cookie=self.owner)[2],raw)
        body,kind = upload_body("many.zip", raw, self.csrf, 2, extract=1)
        result = call("/archive/import","POST",body.replace(b'name="file"',b'name="sources"'),kind,self.owner)
        self.assertEqual(result[0],400)
        self.assertIn("폴더로 풀면 2,001개",result[2].decode())

    @patch("storage.LIMIT", 1024)
    @patch("storage.ZIP_CHUNK", 256)
    def test_resume_only_matching_chunks_in_same_session(self):
        part = b"a"*256
        key = json.loads(call("/upload/zip-chunk?pos=0","POST",part,cookie=self.owner,HTTP_X_CSRF=self.csrf)[2])["upload"]
        info = dict(name="demo.zip",size=2048,hash="0"*64,extras={},parts=hashlib.sha256(part).hexdigest()*8)
        def lookup():
            return json.loads(self.archive_post("/upload/check",folder=2,items=json.dumps([info]))[2])[0].get("resume")
        self.assertEqual(lookup(),dict(upload=key,pos=256))
        info["parts"] = "0"*512
        self.assertIsNone(lookup())
        info["parts"] = hashlib.sha256(part).hexdigest()*8
        self.owner,self.csrf = self.login("owner")
        self.assertIsNone(lookup())

    def test_zip_folder_safe_paths_limits_and_conflicts(self):
        def package(entries):
            out = io.BytesIO()
            with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
                for name, data in entries.items():
                    z.writestr(name, data)
            return out.getvalue()

        self.assertEqual(self.browser_upload("root.zip", package({"../bad.md": "bad"}))[0], 400)
        raw = package({"src/README.md": "# Hello", "src/img.png": b"image", ".env.txt": "secret",
                       "build/index.js": "skip", "lib/data.bin": "skip"})
        self.assertEqual(self.browser_upload("root.zip", raw)[0], 303)
        self.assertEqual(call("/versions/2/image", cookie=self.owner)[2], b"image")
        self.assertEqual(call("/versions/2/image", cookie=self.login("reader")[0])[0], 404)
        conflict = package({"new.py": "new", "src/README.md": "changed"})
        self.assertEqual(self.browser_upload("root.zip", conflict)[0], 400)
        with patch("archive.ZIP_LIMIT", 1000):
            self.assertEqual(self.browser_upload("big.zip", package({"a.txt": "a"*1001}))[0], 400)
        with patch("archive.MAX_FILES", 1):
            self.assertEqual(self.browser_upload("two.zip", package({"a.md": "a", "b.md": "b"}))[0], 400)
        with database() as con:
            self.assertEqual(con.execute("SELECT count(*) FROM versions").fetchone()[0], 2)
            self.assertEqual(con.execute("SELECT path FROM folders ORDER BY id DESC LIMIT 1").fetchone()[0],
                             "01 작업 기록/root/src")
        data, kind = upload_body("site.zip", package({"index.html": "page", "readme.md": "text"}),
                                 self.csrf, 2, extract=1)
        result = call("/archive/import", "POST", data.replace(b'name="file"', b'name="sources"'), kind, self.owner)
        self.assertEqual(result[0], 303)
        with database() as con:
            self.assertEqual(con.execute("SELECT count(*) FROM versions").fetchone()[0], 5)

    def test_admin_mcp_and_web_share_trash_and_permissions(self):
        html = self.archive_post("/settings/token", name="manager", project="admin")[2]
        token = re.search(rb'<pre class="source">([^<]+)', html)[1].decode()

        def tool(op, auth=token, fail=False, **args):
            msg = {"jsonrpc":"2.0", "id":1, "method":"tools/call", "params":{"name":op, "arguments":args}}
            status, _, raw = call("/mcp", "POST", json.dumps(msg).encode(), "application/json", token=auth)
            self.assertEqual(status, 200)
            result = json.loads(raw)["result"]
            self.assertEqual(result.get("isError", False), fail, result)
            if not fail:
                return json.loads(result["content"][0]["text"])

        tool("delete_project", auth="test-only-token", project=1, fail=True)
        self.assertEqual(len(tool("list_projects")), 2)
        pid = tool("create_project", name="New")["project"]
        tool("update_project", project=pid, name="Renamed")
        fid = tool("create_folder", project=pid, path="guides")["folder"]
        tool("upload_source_folder", folder=fid, sources=[{"filename":"more/guide.md", "content":"# Hi"},
              {"filename":"more/sample.png", "base64":"YWJj"}])
        self.assertEqual(self.archive_post("/archive/rename", kind="folder", item=fid, name="docs")[0], 303)
        doc = tool("get_document", document=1)
        self.assertEqual((doc["path"], doc["content"]), ("docs/more", "# Hi"))
        self.assertEqual(len(tool("list_documents", folder=doc["folder_id"])), 2)
        tool("update_document", document=1, folder=fid, title="Title")
        self.assertEqual(tool("get_document", document=1)["title"], "Title")
        tool("update_folder", folder=fid, name="manual")
        batch = tool("delete_document", document=1)["batch"]
        deleted = tool("delete_project", project=pid, request_id="delete-admin")
        self.assertEqual(deleted, tool("delete_project", project=pid, request_id="delete-admin"))
        self.assertEqual(len(tool("list_projects")), 2)
        self.assertEqual(len(tool("list_trash")), 2)
        self.assertEqual(call("/archive/tasks?task=1", cookie=self.owner)[0], 404)
        tool("restore_item", batch=batch, fail=True)
        self.assertEqual(self.archive_post("/archive/recover", batch=deleted["batch"])[0], 303)
        tool("get_document", document=1, fail=True)
        tool("restore_item", batch=batch)
        self.assertEqual(tool("get_document", document=1)["path"], "manual")
        tool("restore_item", batch=tool("delete_folder", folder=fid)["batch"])
        self.assertEqual(self.archive_post("/archive/trash", kind="project", item=pid)[0], 303)
        with database() as con:
            con.execute("UPDATE trash SET deleted=datetime('now','-31 days')")
        initialize()
        with database() as con:
            self.assertFalse(con.execute("SELECT 1 FROM projects WHERE id=?", (pid,)).fetchone())
            self.assertEqual(con.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_folder_source_task_and_export(self):
        data, kind = upload_body("Demo/src/Main.java", b"class Main {}", self.csrf, 2)
        data = data.replace(b'name="file"',b'name="sources"')
        result = call("/archive/import","POST",data,kind,self.owner)
        self.assertEqual(result[0],303)
        page = call(result[1]["Location"],cookie=self.owner)
        self.assertIn(b"Main.java",page[2])
        self.assertIn(b"Demo/src",page[2])
        self.assertEqual(self.archive_post("/archive/link-files",project=1,title="Work",versions="[1]")[1]["Location"],"/archive/tasks?task=1")
        self.assertEqual(self.archive_post("/archive/task",task=1,project=1,title="Test",status="작업 중",
                                           instructions="Run locally",checklist="Verify")[0],303)
        package = call("/archive/tasks?task=1&export=1",cookie=self.owner)
        with zipfile.ZipFile(io.BytesIO(package[2])) as archive:
            self.assertNotIn("viewer.html",archive.namelist())
            self.assertIn("source/01 작업 기록/Demo/src/Main.java",archive.namelist())
            self.assertIn(b"+class Main",archive.read("changes.diff"))
            self.assertIn(b"Run locally",archive.read("guide.html"))
            self.assertIn(b"sha256",archive.read("manifest.json"))

    def test_same_name_paths_and_content_comparison(self):
        from storage import ensure_folder, upload
        with database() as con:
            files = []
            for folder, name, data in [("src","common.jsp",b"<script>unsafe</script>"),
                                       ("release","common.jsp",b"release"),
                                       ("release/debug","common.jsp",b"release"),
                                       ("other","other.jsp",b"release")]:
                fid = ensure_folder(con,1,folder)
                row = con.execute("SELECT * FROM folders WHERE id=?", (fid,)).fetchone()
                files.append(upload(con,row,name,data,[],{},"test"))
            (a,x),(b,y),(c,z),(_,w) = files
            con.execute("INSERT INTO folder_grants(user_id,folder_id) SELECT 2,folder_id FROM documents WHERE id=?", (a,))
        reader,_ = self.login("reader")
        home = call("/?project=1",cookie=self.owner)[2]
        self.assertIn(b'id="group-mode"',home)
        self.assertEqual(home.count(b'data-filename="common.jsp"'),3)
        hashes = f"/archive/contents?versions={x},{y},{z}"
        diff = f"/archive/compare?left={x}&right={y}"
        values = json.loads(call(hashes,cookie=self.owner)[2])
        self.assertEqual(values[1],values[2])
        self.assertNotEqual(values[0],values[1])
        page = call(diff,cookie=self.owner)[2]
        self.assertIn(b'&lt;script&gt;unsafe',page)
        self.assertNotIn(b'<script>unsafe',page)
        self.assertIn(b'+release',page)
        self.assertIn(b'src/common.jsp',page)
        self.assertEqual(call(f"/archive/compare?left={x}&right={w}",cookie=self.owner)[0],400)
        for url in (hashes,diff):
            self.assertEqual(call(url,cookie=reader)[0],404)
        with database() as con:
            con.execute("INSERT INTO trash(kind,item,batch) VALUES('doc',?,'batch')",(b,))
        for url in (hashes,diff):
            self.assertEqual(call(url,cookie=self.owner)[0],404)

    def test_agent_identical_folder_upload_skips_versions_and_tasks(self):
        def send(key, second="B"):
            sources = [{"filename":name+"/common.jsp","base64":base64.b64encode(body.encode()).decode()}
                       for name,body in (("src","A"),("release",second))]
            payload = {"folder":2,"request_id":key,"sources":sources}
            status,_,body = call("/api/import","POST",json.dumps(payload).encode(),"application/json",token="test-only-token")
            self.assertIn(status,(200,201))
            return json.loads(body)
        self.assertIsNone(send("initial-1")["task"])
        same = send("unchanged-1")
        self.assertIsNone(same["task"])
        self.assertTrue(same["unchanged"])
        self.assertFalse(send("changed-1","C")["unchanged"])
        self.assertEqual(same,send("unchanged-1"))
        with database() as con:
            for table,count in [("documents",2),("versions",3),("tasks",0),("task_versions",0)]:
                self.assertEqual(con.execute(f"SELECT count(*) FROM {table}").fetchone()[0],count)

    def test_agent_same_file_preserves_notes_and_checks_attachments(self):
        def send(key, **kwargs):
            data = dict(folder=2,filename="run.txt",base64="YQ==",request_id=key,**kwargs)
            code,_,body = call("/api/upload","POST",json.dumps(data).encode(),"application/json",token="test-only-token")
            self.assertIn(code,(200,201))
            return json.loads(body)
        first = send("original-1")
        doc = first["document"]
        self.assertEqual(send("again-file")["document"],doc)
        for _ in range(2):
            self.assertEqual(send("again-version",document=doc,done="checked")["version"],1)
        self.assertEqual(send("with-extra",document=doc,attachments=[{"filename":"a.txt","base64":"Yg=="}])["version"],2)
        with database() as con:
            self.assertEqual(con.execute("SELECT count(*) FROM notes WHERE done='checked'").fetchone()[0],1)
            self.assertEqual(con.execute("SELECT count(*) FROM documents").fetchone()[0],1)

    def test_agent_folder_import_is_idempotent_and_supports_group_restore(self):
        data = {"folder":2,"request_id":"batch-file-test","sources":[
            {"filename":name,"base64":base64.b64encode(b"original").decode()}
            for name in ("app/a.py","app/sub/b.java","app/.env","app/build/ignore.ts")]}
        for expected in (201,200):
            status,_,body = call("/api/import","POST",json.dumps(data).encode(),"application/json",token="test-only-token")
            self.assertEqual(status,expected)
            self.assertIsNone(json.loads(body)["task"])
        self.assertEqual(self.archive_post("/archive/link-files",project=1,title="Work",versions="[1,2]")[0],303)
        self.assertEqual(self.archive_post("/archive/restore-task",task=1)[0],303)
        with database() as con:
            self.assertEqual(con.execute("SELECT count(*) FROM versions").fetchone()[0],4)
            self.assertEqual(con.execute("SELECT count(*) FROM task_versions WHERE task=2").fetchone()[0],2)

    def test_mcp_project_creation_and_document_previews(self):
        from mcp_upload import call_tool

        with database() as con:
            con.execute("INSERT INTO tokens VALUES(?, 'builder', NULL)", (digest("builder-token"),))

        def request(path, data=None, token="builder-token"):
            method = "GET" if data is None else "POST"
            raw = b"" if data is None else json.dumps(data).encode()
            status, _, response = call(path, method, raw, "application/json", token=token)
            return status, json.loads(response)

        project_data = {"name": "Release", "request_id": "create-release"}
        self.assertEqual(request("/api/projects", project_data, "test-only-token")[0], 403)
        status, project = request("/api/projects", project_data)
        self.assertEqual(status, 201)
        self.assertEqual(request("/api/projects", project_data), (200, project))
        self.assertEqual(request("/api/projects", {**project_data, "name": "Other"})[0], 409)
        self.assertEqual(request("/api/folders", {"project": 1, "path": "Private", "request_id": "denied-folder"})[0], 404)

        def mcp_request(path, data=None):
            status, result = request(path, data)
            self.assertIn(status, {200, 201}, result)
            return result

        with patch("mcp_upload.request", side_effect=mcp_request):
            folder = call_tool("create_folder", {"project": project["project"], "path": "Release/Guide"})["folder"]
            folders = call_tool("list_folders", {})
            self.assertEqual({row["project_id"] for row in folders}, {project["project"]})
            self.assertIn("viewport", call_tool("get_authoring_guide", {})["guide"])
            html = call_tool("create_text_document", {"folder": folder, "filename": "guide.html",
                                                    "content": "<h1>Release guide</h1>"})
            self.assertEqual(call(html["url"], cookie=self.owner)[0], 200)

        reader, _ = self.login("reader")
        pdf = b"%PDF-1.4\n%%EOF\n"
        for index, (filename, content) in enumerate((("guide.pdf", pdf), ("guide.docx", b"word"),
                                                     ("guide.xlsx", b"excel"))):
            def convert(command, **kwargs):
                (Path(command[-2]) / "original.pdf").write_bytes(pdf)

            with patch("storage.subprocess.run", side_effect=convert):
                status, document = request("/api/upload", {"folder": folder, "filename": filename,
                    "base64": base64.b64encode(content).decode(), "request_id": f"preview-test-{index}"})
            self.assertEqual(status, 201, document)
            status, _, page = call(document["url"], cookie=self.owner)
            self.assertEqual(status, 200)
            link = re.search(rb'src="([^"]+/view/[^"]+\.pdf)"', page)[1].decode()
            status, headers, payload = call(link, viewer=True, cookie=self.owner)
            self.assertEqual((status, headers["Content-Type"], payload), (200, "application/pdf", pdf))
            self.assertEqual(call(document["url"], cookie=reader)[0], 404)
            ver_id = document["url"].rsplit("=", 1)[1]
            self.assertEqual(call(f"/versions/{ver_id}/original", cookie=self.owner)[2], content)

    def test_remote_mcp_uses_token_scope_and_inline_content(self):
        def rpc(method, params, token="test-only-token"):
            request = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
            return call("/mcp", "POST", json.dumps(request).encode(), "application/json", token=token)

        def tool(tool_name, **arguments):
            status, _, body = rpc("tools/call", {"name": tool_name, "arguments": arguments})
            self.assertEqual(status, 200)
            return json.loads(body)["result"]

        self.assertEqual(rpc("initialize", {}, token="")[0], 401)
        self.assertEqual(call("/mcp", token="test-only-token")[0], 405)
        self.assertIn(b"/mcp", call("/settings?tab=tokens", cookie=self.owner)[2])
        self.assertTrue(tool("create_project", name="blocked")["isError"])
        self.assertTrue(tool("create_folder", project=2, path="blocked")["isError"])
        self.assertTrue(tool("upload_document", folder=2, file="storage.py")["isError"])
        self.assertTrue(tool("upload_source_folder", folder=2, directory=".")["isError"])
        result = tool("create_text_document", folder=2, filename="guide.md", content="Remote guide")
        doc = json.loads(result["content"][0]["text"])
        self.assertIn(b"Remote guide", call(doc["url"], cookie=self.owner)[2])
        sources = [{"filename": "src/main.py", "content": "print(1)"}]
        invalid = sources + [{"filename": "../invalid.py", "content": "print(2)"}]
        self.assertTrue(tool("upload_source_folder", folder=2, sources=invalid)["isError"])
        with database() as con:
            self.assertEqual(con.execute("SELECT count(*) FROM tasks").fetchone()[0], 0)
        task = tool("upload_source_folder", folder=2, sources=sources, request_id="remote-sources")
        self.assertEqual(task, tool("upload_source_folder", folder=2, sources=sources, request_id="remote-sources"))
        self.assertIsNone(json.loads(task["content"][0]["text"])["task"])
        same = tool("upload_source_folder", folder=2, sources=sources)
        self.assertTrue(json.loads(same["content"][0]["text"])["unchanged"])
        with database() as con:
            self.assertEqual(con.execute("SELECT count(*) FROM tasks").fetchone()[0],0)
            self.assertEqual(con.execute("SELECT count(*) FROM versions").fetchone()[0],2)
        self.assertIn("사용자 확인",tool("get_authoring_guide")["content"][0]["text"])
        url = json.loads(task["content"][0]["text"])["url"]
        self.assertIn(b"main.py", call(url, cookie=self.owner)[2])

    def test_mcp_module_guides(self):
        import mcp_upload
        def remote(method, **params):
            msg = dict(jsonrpc="2.0",id=1,method=method,params=params)
            status, _, body = call("/mcp","POST",json.dumps(msg).encode(),"application/json",token="test-only-token")
            self.assertEqual(status,200)
            return json.loads(body)["result"]

        instructions = remote("initialize")["instructions"]
        tools = {t["name"]: t["inputSchema"] for t in remote("tools/list")["tools"]}
        for name, expected, excluded in (("get_worklog_guide","append_worklog","/trending"),
                                         ("get_trending_guide","/trending/export","append_worklog")):
            self.assertIn(name,instructions)
            self.assertEqual(tools[name]["properties"],{})
            self.assertFalse(tools[name]["additionalProperties"])
            local = mcp_upload.call_tool(name,{})["guide"]
            self.assertIn(expected,local)
            self.assertNotIn(excluded,local)
            result = remote("tools/call",name=name,arguments={})
            self.assertIn(local,json.loads(result["content"][0]["text"])["guide"])
            self.assertTrue(remote("tools/call",name=name,arguments={"project":1})["isError"])
            with self.assertRaises(ValueError):
                mcp_upload.call_tool(name,{"project":1})
        self.assertNotIn("append_worklog",mcp_upload.AUTHORING_GUIDE)
        with database() as con:
            for table in ("worklogs","trend_days","documents","tasks","creation_receipts"):
                self.assertFalse(con.execute(f"SELECT 1 FROM {table}").fetchone())

    def test_mcp_stdio_handshake(self):
        messages = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        ]
        proc = subprocess.run([sys.executable, "mcp_upload.py"], input="\n".join(map(json.dumps, messages)),
                              text=True, capture_output=True, check=True)
        handshake, tools = list(map(json.loads, proc.stdout.splitlines()))
        self.assertEqual(handshake["result"]["protocolVersion"], "2025-06-18")
        from mcp_upload import ADMIN_TOOLS
        self.assertEqual({tool["name"] for tool in tools["result"]["tools"]}, set(ADMIN_TOOLS) | {"list_folders","upload_document","add_document_version","upload_source_folder",
                          "get_authoring_guide","get_worklog_guide","get_trending_guide","create_project","create_folder","create_text_document","append_worklog","list_worklogs",
                          "list_worklog_projects","export_worklogs"})
