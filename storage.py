import contextlib
import hashlib
import io
import os
import posixpath
import re
import secrets
import sqlite3
import unicodedata
import zipfile
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath

LIMIT = 24 * 1024 * 1024
TEXT_TYPES = {".html", ".htm", ".txt", ".md", ".diff", ".patch", ".log", ".csv"}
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
        # Older installations could save a full path without its parent rows.
        nested = con.execute("SELECT project_id,path FROM folders WHERE instr(path,'/') > 0").fetchall()
        for folder in nested:
            ensure_folder(con, folder["project_id"], folder["path"])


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


def unpack(filename, original, attachments=()):
    filename = posixpath.basename(safe_name(filename))
    suffix = PurePosixPath(filename).suffix.lower()
    if len(original) + sum(len(data) for _, data in attachments) > LIMIT:
        raise ValueError("파일 용량은 합계 24MB까지 가능합니다.")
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
        raise ValueError("HTML 또는 ZIP을 선택하세요.")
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
