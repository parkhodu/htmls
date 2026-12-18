import base64
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlencode, urlsplit
from wsgiref.util import setup_testing_defaults

from app import wsgi
from manage import backup
from storage import database, digest, initialize, password_hash


def call(path, method="GET", data=b"", kind="", cookie="", token="", viewer=False):
    address = urlsplit(path)
    env = {}
    setup_testing_defaults(env)
    env.update(PATH_INFO=address.path, QUERY_STRING=address.query, REQUEST_METHOD=method,
               CONTENT_LENGTH=str(len(data)), CONTENT_TYPE=kind, HTTP_COOKIE=cookie,
               HTTP_AUTHORIZATION=f"Bearer {token}" if token else "")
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
            self.assertIn("재시도", package.read("이어하기.html").decode())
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

    def test_admin_can_create_reader_and_grant_and_revoke_project_access(self):
        def update(path, **values):
            return call(path, "POST", urlencode({"csrf": self.csrf, **values}).encode(),
                        "application/x-www-form-urlencoded", self.owner)[0]

        self.assertEqual(update("/settings/users", name="colleague", password="test-only-password"), 303)
        self.assertIn("읽기 전용 계정", call("/settings", cookie=self.owner)[2].decode())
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
        self.assertEqual(len(tools["result"]["tools"]), 3)
