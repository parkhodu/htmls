import json
import re
import unittest
from unittest.mock import patch
from urllib.parse import quote, unquote, urlencode

import app
import test_workspace as workspace


class FoldTests(unittest.TestCase):
    def setUp(self):
        self.case = workspace.WorkspaceTests()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.call = workspace.call

    def test_save_after_expiry_requires_same_account_and_new_csrf(self):
        self.case.browser_upload("test.html", b"before")
        def post(path, cookie, **kwargs):
            return self.call(path, "POST", urlencode(kwargs).encode(),
                             "application/x-www-form-urlencoded", cookie, HTTP_ACCEPT="application/json",
                             HTTP_X_DEVARCHIVE_USER="1")
        def save(cookie, csrf):
            return post("/archive/save",cookie,csrf=csrf,version=1,head=1,content="new")

        old, csrf = self.case.owner, self.case.csrf
        self.assertEqual(post("/logout",old,csrf=csrf)[0],303)
        self.assertEqual(save(old,csrf)[1]["Location"],"/login")
        with patch.object(app,"APP_ORIGIN","https://app.invalid"), patch.dict(app.NEXT_TRIES,{},clear=True):
            login = lambda name: post("/login","",username=name,password="test-only-password")
            self.assertEqual(login("reader")[0],403)
            status, headers, body = login("owner")
            self.assertEqual(status,200)
            for flag in ("HttpOnly","Secure","SameSite=Strict"):
                self.assertIn(flag,headers["Set-Cookie"])
            session = headers["Set-Cookie"].split(";")[0]
            self.assertEqual(save(session,csrf)[0],403)
            new = json.loads(body)["csrf"]
            self.assertNotEqual(new,csrf)
            self.assertEqual(json.loads(save(session,new)[2]),{"saved":"/documents/1"})
            self.assertEqual(save(session,new)[0],400)
            self.assertEqual(self.call("/versions/2/original",cookie=session)[2],b"new")
            self.assertEqual(post("/login","",username="owner",password="invalid")[0],401)

    def test_download_names_types_and_session(self):
        pdf = b"%PDF-1.4\n%%EOF"
        for i, (name, data, mime) in enumerate([
            ("가이드 + 원본.pdf",pdf,"application/pdf"),
            ("검토 문서.docx",b"docx","application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
            ("표.xlsx",b"xlsx","application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        ],1):
            with patch("storage.preview_pdf",return_value=pdf):
                self.assertEqual(self.case.browser_upload(name,data)[0],303)
            page = self.call(f"/documents/{i}",cookie=self.case.owner)[2]
            link = re.search(rb'src="([^"]+/view/[^"]+\.pdf)"',page)[1].decode()
            # The direct WSGI helper needs the path bytes normally decoded by the HTTP server.
            status,headers,body = self.call(unquote(link,encoding="latin-1"),cookie=self.case.owner,viewer=True)
            self.assertEqual((status,headers["Content-Disposition"],body),(200,"inline",pdf))
            self.assertIn("frame-ancestors",headers["Content-Security-Policy"])
            asset = "_preview.pdf" if i>1 else name
            for path,filename,kind,raw in [
                ("original",name,mime,data),
                ("file?"+urlencode({"name":asset}),asset,"application/pdf",pdf)
            ]:
                url = f"/versions/{i}/"+path
                status,headers,body = self.call(url,cookie=self.case.owner)
                self.assertEqual((status,headers["Content-Type"],body),(200,kind,raw))
                self.assertIn("filename*=UTF-8''"+quote(filename,safe=""),headers["Content-Disposition"])
                self.assertTrue(headers["Content-Disposition"].startswith("attachment;"))
                self.assertEqual(self.call(url)[1]["Location"],"/login")
                self.assertEqual(self.call(url,cookie=self.case.login("reader")[0])[0],404)
