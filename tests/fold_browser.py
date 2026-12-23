"""Local-only Chromium exercise. No Android device or production endpoint."""
import os
from pathlib import Path
import subprocess
import sys
from threading import Thread
from unittest.mock import patch
from wsgiref.simple_server import make_server, WSGIRequestHandler

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app
from test_workspace import WorkspaceTests


class Quiet(WSGIRequestHandler):
    def log_message(self, *args):
        pass


def run():
    case = WorkspaceTests()
    case.setUp()
    try:
        for filename, data in [("guide.html",b"<p>One</p>"), ("guide.html",b"<p>Two</p>"),
                               ("sample.pdf",b"%PDF-1.4"), ("sheet.xlsx",b"sheet")]:
            fields = {"document":1} if b"Two" in data else {}
            case.assertEqual(case.browser_upload(filename,data,**fields)[0],303)
        def viewer(env, start):
            return app.wsgi(env,start,True)

        with make_server("127.0.0.1",0,app.wsgi,handler_class=Quiet) as main, \
             make_server("127.0.0.1",0,viewer,handler_class=Quiet) as preview:
            app.APP_ORIGIN = f"http://127.0.0.1:{main.server_port}"
            app.VIEWER_ORIGIN = f"http://127.0.0.1:{preview.server_port}"
            for server in (main, preview):
                Thread(target=server.serve_forever,daemon=True).start()
            try:
                return subprocess.run(["node",Path(__file__).with_suffix(".cjs")],
                                      env=dict(os.environ,TEST_URL=app.APP_ORIGIN)).returncode
            finally:
                main.shutdown()
                preview.shutdown()
    finally:
        case.doCleanups()


if __name__ == "__main__":
    with patch("storage.preview_pdf",return_value=b"%PDF-1.4"):
        sys.exit(run())
