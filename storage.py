import contextlib
import hashlib
import io
import os
import posixpath
import re
import secrets
import shutil
import sqlite3
import subprocess
import tempfile
import unicodedata
import zipfile
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath

LIMIT = 24 * 1024 * 1024
TEXT_TYPES = {".html", ".htm", ".txt", ".md", ".diff", ".patch", ".log", ".csv"}
OFFICE_TYPES = {".doc", ".docx", ".xls", ".xlsx"}
PDF_ENTRY = "_preview.pdf"
SOURCE_TYPES = set(".java .kt .js .jsx .ts .tsx .py .css .sql .xml .jsp .json .yaml .yml .properties .sh .gradle .vue .c .h .cpp .cs .go .rs .html .htm .md .txt .diff .patch .log .csv".split())
SCHEMA = """
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, name TEXT UNIQUE, password TEXT, admin INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY, user_id INTEGER REFERENCES users(id), expires INTEGER);
CREATE TABLE IF NOT EXISTS projects(id INTEGER PRIMARY KEY, name TEXT UNIQUE);
CREATE TABLE IF NOT EXISTS grants(user_id INTEGER REFERENCES users(id), project_id INTEGER REFERENCES projects(id), PRIMARY KEY(user_id,project_id));
CREATE TABLE IF NOT EXISTS folders(id INTEGER PRIMARY KEY, project_id INTEGER REFERENCES projects(id), path TEXT, UNIQUE(project_id,path));
CREATE TABLE IF NOT EXISTS documents(id INTEGER PRIMARY KEY, folder_id INTEGER REFERENCES folders(id), title TEXT);
CREATE TABLE IF NOT EXISTS versions(id INTEGER PRIMARY KEY, document_id INTEGER REFERENCES documents(id), n INTEGER,
    filename TEXT, original BLOB, entry TEXT, body TEXT, author TEXT, created TEXT DEFAULT CURRENT_TIMESTAMP, UNIQUE(document_id,n));
CREATE TABLE IF NOT EXISTS assets(version_id INTEGER REFERENCES versions(id), name TEXT, data BLOB, PRIMARY KEY(version_id,name));
CREATE TABLE IF NOT EXISTS notes(id INTEGER PRIMARY KEY, project_id INTEGER REFERENCES projects(id), version_id INTEGER REFERENCES versions(id),
    done TEXT, verification TEXT, next TEXT, author TEXT, created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS tokens(hash TEXT PRIMARY KEY, name TEXT UNIQUE, project_id INTEGER REFERENCES projects(id));
CREATE TABLE IF NOT EXISTS token_projects(
    token_hash TEXT REFERENCES tokens(hash) ON DELETE CASCADE,
    project_id INTEGER REFERENCES projects(id) ON DELETE CASCADE,
    PRIMARY KEY(token_hash,project_id));
CREATE TABLE IF NOT EXISTS creation_receipts(
    token_hash TEXT REFERENCES tokens(hash) ON DELETE CASCADE,
    request_id TEXT, digest TEXT, result TEXT, PRIMARY KEY(token_hash,request_id));
CREATE TABLE IF NOT EXISTS views(user INTEGER REFERENCES users(id), doc INTEGER REFERENCES documents(id),
    opened TEXT DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY(user,doc));
CREATE TABLE IF NOT EXISTS tasks(id INTEGER PRIMARY KEY, project_id INTEGER REFERENCES projects(id),
    title TEXT, status TEXT, instructions TEXT, checklist TEXT, updated TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS task_versions(task INTEGER REFERENCES tasks(id), version INTEGER REFERENCES versions(id),
    PRIMARY KEY(task,version));
CREATE TABLE IF NOT EXISTS task_log(
    id INTEGER PRIMARY KEY, task INTEGER NOT NULL REFERENCES tasks(id), author TEXT NOT NULL,
    status TEXT NOT NULL, done TEXT NOT NULL, next TEXT NOT NULL, created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE INDEX IF NOT EXISTS task_log_order ON task_log(task,id DESC);
CREATE TABLE IF NOT EXISTS folder_grants(user_id INTEGER REFERENCES users(id), folder_id INTEGER REFERENCES folders(id) ON DELETE CASCADE, PRIMARY KEY(user_id,folder_id));
CREATE TABLE IF NOT EXISTS captures(id INTEGER PRIMARY KEY, version_id INTEGER NOT NULL REFERENCES versions(id) ON DELETE CASCADE,
    sha256 TEXT NOT NULL, image BLOB NOT NULL, created TEXT DEFAULT CURRENT_TIMESTAMP, UNIQUE(version_id,sha256));
CREATE TABLE IF NOT EXISTS screen_text(version_id INTEGER PRIMARY KEY REFERENCES versions(id) ON DELETE CASCADE, content TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS screen_times(version_id INTEGER PRIMARY KEY REFERENCES screen_text(version_id) ON DELETE CASCADE,
    updated TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TRIGGER IF NOT EXISTS screen_saved AFTER INSERT ON screen_text BEGIN
    INSERT OR REPLACE INTO screen_times(version_id) VALUES(NEW.version_id);
END;
CREATE TABLE IF NOT EXISTS labels(doc INTEGER PRIMARY KEY REFERENCES documents(id), tags TEXT);
CREATE TABLE IF NOT EXISTS favorites(user INTEGER REFERENCES users(id), doc INTEGER REFERENCES documents(id), PRIMARY KEY(user,doc));
CREATE TABLE IF NOT EXISTS trash(kind TEXT, item INTEGER, batch TEXT, deleted TEXT DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY(kind,item));
CREATE TABLE IF NOT EXISTS imports(token_hash TEXT, request_id TEXT, digest TEXT, task_id INTEGER REFERENCES tasks(id), PRIMARY KEY(token_hash,request_id));
CREATE TABLE IF NOT EXISTS receipts(token_hash TEXT, request_id TEXT, digest TEXT, document_id INTEGER, version_id INTEGER, PRIMARY KEY(token_hash,request_id));
"""


def db_path():
    return Path(os.environ.get("DOCS_DATA", "data")) / "documents.sqlite3"


@contextlib.contextmanager
def database():
    path = db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path, timeout=15)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    try:
        with con:
            yield con
    finally:
        con.close()


def initialize():
    with database() as con:
        con.execute("PRAGMA journal_mode = WAL")
        con.executescript(SCHEMA)
        purge_trash(con)
        # Older installations could save a full path without its parent rows.
        nested = con.execute("SELECT project_id,path FROM folders WHERE instr(path,'/') > 0").fetchall()
        for folder in nested:
            ensure_folder(con, folder["project_id"], folder["path"])


def purge_trash(con):
    expired = con.execute("SELECT kind,item FROM trash WHERE deleted <= datetime('now','-30 days')").fetchall()
    for kind, item in expired:
        if kind != "doc":
            continue
        versions = "SELECT id FROM versions WHERE document_id=?"
        con.execute(f"UPDATE notes SET version_id=NULL WHERE version_id IN ({versions})", (item,))
        con.execute(f"DELETE FROM task_versions WHERE version IN ({versions})", (item,))
        con.execute(f"DELETE FROM assets WHERE version_id IN ({versions})", (item,))
        con.execute("DELETE FROM versions WHERE document_id=?", (item,))
        con.execute("DELETE FROM receipts WHERE document_id=?", (item,))
        con.execute("DELETE FROM favorites WHERE doc=?", (item,))
        con.execute("DELETE FROM views WHERE doc=?", (item,))
        con.execute("DELETE FROM labels WHERE doc=?", (item,))
        con.execute("DELETE FROM documents WHERE id=?", (item,))
        con.execute("DELETE FROM trash WHERE kind='doc' AND item=?", (item,))
    for kind, item in expired:
        if kind == "folder" and not con.execute("SELECT 1 FROM documents WHERE folder_id=?", (item,)).fetchone():
            con.execute("DELETE FROM folders WHERE id=?", (item,))
            con.execute("DELETE FROM trash WHERE kind='folder' AND item=?", (item,))


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def password_hash(password, salt=None):
    salt = salt or secrets.token_hex(16)
    hashed = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=16384, r=8, p=1)
    return f"{salt}:{hashed.hex()}"


def normalize(value):
    return unicodedata.normalize("NFKC", value).casefold()


def text(data):
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", errors="replace")
    for encoding in ("utf-8-sig", "cp949"):
        try:
            return data.decode(encoding)
        except UnicodeError:
            continue
    return data.decode("utf-8", errors="replace")


class PageText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.title = []
        self.body = []
        self.in_title = False
        self.skipped = None

    def handle_starttag(self, tag, attrs):
        if self.skipped:
            return
        if tag in {"script", "style"}:
            self.skipped = tag
        if tag == "title":
            self.in_title = True

    def handle_endtag(self, tag):
        if tag == self.skipped:
            self.skipped = None
        if tag == "title":
            self.in_title = False

    def handle_data(self, data):
        if not self.skipped:
            (self.title if self.in_title else self.body).append(data)


def safe_name(name):
    name = name.replace("\\", "/")
    path = PurePosixPath(name)
    if (not path.parts or path.is_absolute() or ".." in path.parts
            or re.search(r"[:\x00-\x1f]", name) or len(name) > 400):
        raise ValueError("파일 또는 폴더 이름을 확인하세요.")
    return str(path)


def ensure_folder(con, project_id, path):
    current = ""
    for name in path.split("/"):
        current = f"{current}/{name}" if current else name
        con.execute("INSERT OR IGNORE INTO folders(project_id,path) VALUES(?,?)", (project_id, current))
    return con.execute("SELECT id FROM folders WHERE project_id=? AND path=?", (project_id, path)).fetchone()["id"]


def preview_pdf(suffix, original):
    if suffix == ".pdf":
        pdf = original
    else:
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            source = work / ("original" + suffix)
            source.write_bytes(original)
            profile = work / "profile"
            (profile / "user").mkdir(parents=True)
            (profile / "user" / "registrymodifications.xcu").write_text(
                '<oor:items xmlns:oor="http://openoffice.org/2001/registry">'
                '<item oor:path="/org.openoffice.Office.Common/Security/Scripting">'
                '<prop oor:name="MacroSecurityLevel" oor:op="fuse"><value>3</value></prop></item>'
                '<item oor:path="/org.openoffice.Office.Writer/Content/Update">'
                '<prop oor:name="Link" oor:op="fuse"><value>0</value></prop></item>'
                '<item oor:path="/org.openoffice.Office.Calc/Content/Update">'
                '<prop oor:name="Link" oor:op="fuse"><value>2</value></prop></item>'
                '</oor:items>', encoding="utf-8")
            try:
                executable = shutil.which("soffice") or "soffice"
                subprocess.run([executable, f"-env:UserInstallation={profile.as_uri()}",
                                "--headless", "--convert-to", "pdf", "--outdir", directory, str(source)],
                               check=True, timeout=30, capture_output=True,
                               env={"PATH": os.environ.get("PATH", os.defpath), "HOME": directory,
                                    "TMPDIR": directory, "TMP": directory, "TEMP": directory,
                                    **{key: os.environ[key] for key in
                                       ("SystemRoot", "WINDIR", "USERPROFILE", "APPDATA", "LOCALAPPDATA")
                                       if key in os.environ}})
                with (work / "original.pdf").open("rb") as result:
                    pdf = result.read(LIMIT + 1)
            except (OSError, subprocess.SubprocessError) as error:
                raise ValueError("Office 미리보기를 생성할 수 없습니다. LibreOffice와 원본 파일을 확인하세요.") from error
    if not pdf.startswith(b"%PDF-") or len(pdf) > LIMIT:
        raise ValueError("유효한 24MB 이하 PDF 미리보기가 필요합니다.")
    return pdf


def unpack(filename, original, attachments=()):
    filename = posixpath.basename(safe_name(filename))
    suffix = PurePosixPath(filename).suffix.lower()
    if len(original) + sum(len(data) for _, data in attachments) > LIMIT:
        raise ValueError("파일 용량은 합계 24MB까지 가능합니다.")
    if suffix in (SOURCE_TYPES - {".html", ".htm"}) | OFFICE_TYPES | {".pdf"}:
        entry = filename
        assets = {filename: original}
        if suffix in OFFICE_TYPES:
            assets[PDF_ENTRY] = preview_pdf(suffix, original)
            entry = PDF_ENTRY
        elif suffix == ".pdf":
            preview_pdf(suffix, original)
        for name, data in attachments:
            name = posixpath.basename(safe_name(name))
            if PurePosixPath(name).suffix.lower() not in TEXT_TYPES or "attachments/" + name in assets:
                raise ValueError("첨부 파일 형식 또는 이름을 확인하세요.")
            assets["attachments/" + name] = data
        searchable = (text(data) for name, data in assets.items()
                      if PurePosixPath(name).suffix.lower() in SOURCE_TYPES)
        return filename, entry, filename, "\n".join(searchable), assets
    if suffix in {".html", ".htm"}:
        entry = filename
        assets = {entry: original}
    elif suffix == ".zip":
        try:
            with zipfile.ZipFile(io.BytesIO(original)) as archive:
                members = [info for info in archive.infolist() if not info.is_dir()]
                if len(members) > 500 or sum(info.file_size for info in members) > LIMIT:
                    raise ValueError("압축을 푼 파일은 500개, 합계 24MB까지 가능합니다.")
                assets = {}
                for info in members:
                    name = safe_name(info.filename)
                    if name in assets:
                        raise ValueError("ZIP 안에 같은 경로의 파일이 있습니다.")
                    assets[name] = archive.read(info)
        except (zipfile.BadZipFile, RuntimeError, NotImplementedError) as error:
            raise ValueError("ZIP을 읽을 수 없습니다. 일반 ZIP으로 다시 저장하세요.") from error
        pages = [p for p in assets if p.lower().endswith((".html", ".htm"))]
        indexes = [p for p in pages if PurePosixPath(p).name.lower() in {"index.html", "index.htm"}]
        candidates = sorted(indexes, key=lambda name: (name.count("/"), name))
        if candidates and (len(candidates) == 1 or candidates[0].count("/") < candidates[1].count("/")):
            entry = candidates[0]
        elif len(pages) == 1:
            entry = pages[0]
        else:
            raise ValueError("ZIP의 시작 문서를 하나의 index.html로 지정하세요.")
    else:
        raise ValueError("HTML, PDF, Word, Excel, 소스 파일 또는 ZIP을 선택하세요.")
    for name, data in attachments:
        name = posixpath.basename(safe_name(name))
        if PurePosixPath(name).suffix.lower() not in TEXT_TYPES - {".html", ".htm"}:
            raise ValueError("별도 첨부는 Markdown, DIFF, 패치 또는 텍스트 파일을 선택하세요.")
        key = f"attachments/{name}"
        if key in assets:
            raise ValueError("같은 이름의 첨부가 있습니다.")
        assets[key] = data
    if sum(map(len, assets.values())) > LIMIT:
        raise ValueError("압축 해제한 자료와 첨부의 합계가 24MB를 초과합니다.")
    title = ""
    excerpts = []
    for name, data in assets.items():
        if PurePosixPath(name).suffix.lower() not in TEXT_TYPES:
            continue
        content = text(data)
        if name.lower().endswith((".html", ".htm")):
            page = PageText()
            page.feed(content)
            if name == entry:
                title = " ".join(" ".join(page.title).split())
            content = " ".join(page.body)
        excerpts.append(name + "\n" + " ".join(content.split()))
    return filename, entry, title[:160] or PurePosixPath(filename).stem[:160], "\n".join(excerpts), assets


def write_note(con, project_id, values, author, version_id=None):
    parts = [values.get(key, "").strip()[:6000] for key in ("done", "verification", "next")]
    if any(parts):
        con.execute("INSERT INTO notes(project_id,version_id,done,verification,next,author) VALUES(?,?,?,?,?,?)",
                    (project_id, version_id, *parts, author))


def upload(con, folder, filename, original, attachments, values, author, document_id=None):
    if con.execute("SELECT 1 FROM trash WHERE (kind='folder' AND item=?) OR (kind='doc' AND item=?)",
                   (folder["id"], document_id)).fetchone():
        raise ValueError("먼저 휴지통에서 복원하세요.")
    filename, entry, inferred_title, body, assets = unpack(filename, original, attachments)
    if document_id:
        found = con.execute("SELECT folder_id FROM documents WHERE id=?", (document_id,)).fetchone()
        if not found or found["folder_id"] != folder["id"]:
            raise ValueError("새 버전을 올릴 문서가 선택한 폴더에 없습니다.")
    else:
        title = values.get("title", "").strip()[:160] or inferred_title
        document_id = con.execute("INSERT INTO documents(folder_id,title) VALUES(?,?)", (folder["id"], title)).lastrowid
    number = con.execute("SELECT coalesce(max(n),0)+1 FROM versions WHERE document_id=?", (document_id,)).fetchone()[0]
    version = con.execute("INSERT INTO versions(document_id,n,filename,original,entry,body,author) VALUES(?,?,?,?,?,?,?)",
                          (document_id, number, filename, original, entry, body, author)).lastrowid
    con.executemany("INSERT INTO assets VALUES(?,?,?)", ((version, name, data) for name, data in assets.items()))
    write_note(con, folder["project_id"], values, author, version)
    return document_id, version
