import contextlib
import hashlib
import io
import logging
import time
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
import zlib
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath

LIMIT = 100 * 1024 * 1024
ZIP_LIMIT = 2 * 1024**3
ZIP_CHUNK = 8 * 1024**2
MAX_FILES = 2000
STATES = ("준비", "작업 중", "검증 대기", "검증 완료", "완료", "보류", "오류 발생")
UPLOAD_RULE = f"최대 {MAX_FILES:,}개 · 일반 파일 합계 100MB · ZIP 포함 합계 2GB"
TEXT_TYPES = {".html", ".htm", ".txt", ".md", ".markdown", ".diff", ".patch", ".log", ".csv"}
OFFICE_TYPES = {".doc", ".docx", ".xls", ".xlsx"}
PDF_ENTRY = "_preview.pdf"
SOURCE_TYPES = set(".java .kt .js .jsx .ts .tsx .py .css .sql .xml .jsp .json .yaml .yml .properties .sh .gradle .vue .c .h .cpp .cs .go .rs .html .htm .md .txt .diff .patch .log .csv".split())
SOURCE_TYPES.update(".markdown .mjs .cjs .mts .cts .kts .dart .swift .php .rb .scala .groovy .ps1 .bat .cmd .toml .ini .conf .cfg .scss .sass .less .svelte .astro .mdx .tsv .graphql .proto .lua .r .hxx .hpp .cc .cxx .ipynb .rst .tex .dockerfile .aspx .cshtml .razor .bash .zsh".split())
IMAGE_TYPES = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".avif", ".bmp", ".ico"}
BINARY_TYPES = OFFICE_TYPES | IMAGE_TYPES | {".pdf"}
ARCHIVE_ENTRY = "_large.archive"
BINARY_ENTRIES = tuple(BINARY_TYPES | {".zip", ARCHIVE_ENTRY})
UPLOAD_TYPES = SOURCE_TYPES | BINARY_TYPES | {".zip"}
LOCKED_ZIP = "encrypted.zip"
EXCLUDED = {".git", "node_modules", "build", "target", "dist", ".venv", "__pycache__"}
SCHEMA = """
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, name TEXT UNIQUE, password TEXT, admin INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY, user_id INTEGER REFERENCES users(id), expires INTEGER);
CREATE TABLE IF NOT EXISTS remembered_sessions(
    token TEXT PRIMARY KEY REFERENCES sessions(token) ON DELETE CASCADE,
    valid_until INTEGER NOT NULL
);
CREATE TRIGGER IF NOT EXISTS revoke_password_sessions AFTER UPDATE OF password ON users
WHEN NEW.password IS NOT OLD.password BEGIN
    DELETE FROM sessions WHERE user_id=NEW.id;
END;
CREATE TABLE IF NOT EXISTS projects(id INTEGER PRIMARY KEY, name TEXT UNIQUE);
CREATE TABLE IF NOT EXISTS grants(user_id INTEGER REFERENCES users(id), project_id INTEGER REFERENCES projects(id), PRIMARY KEY(user_id,project_id));
CREATE TABLE IF NOT EXISTS folders(id INTEGER PRIMARY KEY, project_id INTEGER REFERENCES projects(id), path TEXT, UNIQUE(project_id,path));
CREATE TABLE IF NOT EXISTS documents(id INTEGER PRIMARY KEY, folder_id INTEGER REFERENCES folders(id), title TEXT);
CREATE TABLE IF NOT EXISTS versions(id INTEGER PRIMARY KEY, document_id INTEGER REFERENCES documents(id), n INTEGER,
    filename TEXT, original BLOB, entry TEXT, body TEXT, author TEXT, created TEXT DEFAULT CURRENT_TIMESTAMP, UNIQUE(document_id,n));
CREATE INDEX IF NOT EXISTS docs_folder ON documents(folder_id);
CREATE INDEX IF NOT EXISTS version_list ON versions(document_id,n DESC,filename,entry,created);
CREATE TABLE IF NOT EXISTS zip_folders(folder_id INTEGER PRIMARY KEY REFERENCES folders ON DELETE CASCADE,
    version_id INTEGER NOT NULL UNIQUE REFERENCES versions ON DELETE CASCADE);
CREATE TABLE IF NOT EXISTS zip_uploads(id TEXT PRIMARY KEY, owner TEXT, size INTEGER, updated TEXT);
CREATE TABLE IF NOT EXISTS zip_parts(upload TEXT REFERENCES zip_uploads ON DELETE CASCADE, pos INTEGER,
    hash BLOB, data BLOB, PRIMARY KEY(upload,pos));
CREATE TABLE IF NOT EXISTS zip_versions(version INTEGER PRIMARY KEY REFERENCES versions ON DELETE CASCADE,
    upload TEXT REFERENCES zip_uploads, hash TEXT);
CREATE INDEX IF NOT EXISTS zip_refs ON zip_versions(upload);
CREATE TRIGGER IF NOT EXISTS purge_zip AFTER DELETE ON zip_versions BEGIN
    DELETE FROM zip_uploads WHERE id=OLD.upload AND NOT EXISTS(SELECT 1 FROM zip_versions WHERE upload=OLD.upload);
END;
CREATE TABLE IF NOT EXISTS assets(version_id INTEGER REFERENCES versions(id), name TEXT, data BLOB, PRIMARY KEY(version_id,name));
CREATE TABLE IF NOT EXISTS notes(id INTEGER PRIMARY KEY, project_id INTEGER REFERENCES projects(id), version_id INTEGER REFERENCES versions(id),
    done TEXT, verification TEXT, next TEXT, author TEXT, created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS tokens(hash TEXT PRIMARY KEY, name TEXT UNIQUE, project_id INTEGER REFERENCES projects(id));
CREATE TABLE IF NOT EXISTS worklogs(
    id INTEGER PRIMARY KEY AUTOINCREMENT, day TEXT NOT NULL,
    title TEXT NOT NULL, done TEXT NOT NULL, verification TEXT NOT NULL, next TEXT NOT NULL,
    author TEXT NOT NULL, source TEXT NOT NULL, token_hash TEXT REFERENCES tokens(hash) ON DELETE SET NULL,
    created TEXT DEFAULT CURRENT_TIMESTAMP, revision INTEGER NOT NULL DEFAULT 1);
CREATE INDEX IF NOT EXISTS worklogs_day ON worklogs(day,id);
CREATE TABLE IF NOT EXISTS admin_tokens(hash TEXT PRIMARY KEY REFERENCES tokens(hash) ON DELETE CASCADE);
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
CREATE VIRTUAL TABLE IF NOT EXISTS search_text USING fts5(
    body,tokenize='trigram case_sensitive 1',detail=none,columnsize=0);
CREATE TRIGGER IF NOT EXISTS search_removed AFTER DELETE ON versions BEGIN
    DELETE FROM search_text WHERE rowid=OLD.id;
END;
CREATE TRIGGER IF NOT EXISTS search_changed AFTER UPDATE OF body ON versions BEGIN
    DELETE FROM search_text WHERE rowid=NEW.id;
END;
CREATE TRIGGER IF NOT EXISTS screen_indexed AFTER INSERT ON screen_text BEGIN
    DELETE FROM search_text WHERE rowid=NEW.version_id;
END;
CREATE TRIGGER IF NOT EXISTS screen_updated AFTER UPDATE ON screen_text BEGIN
    DELETE FROM search_text WHERE rowid=NEW.version_id;
END;
CREATE TRIGGER IF NOT EXISTS screen_removed AFTER DELETE ON screen_text BEGIN
    DELETE FROM search_text WHERE rowid=OLD.version_id;
END;
CREATE TABLE IF NOT EXISTS labels(doc INTEGER PRIMARY KEY REFERENCES documents(id), tags TEXT);
CREATE TABLE IF NOT EXISTS favorites(user INTEGER REFERENCES users(id), doc INTEGER REFERENCES documents(id), PRIMARY KEY(user,doc));
CREATE TABLE IF NOT EXISTS trash(kind TEXT, item INTEGER, batch TEXT, deleted TEXT DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY(kind,item));
CREATE VIEW IF NOT EXISTS active_tasks AS
    SELECT * FROM tasks WHERE id NOT IN (SELECT item FROM trash WHERE kind='task');
CREATE VIEW IF NOT EXISTS active_projects AS
    SELECT * FROM projects WHERE id NOT IN (SELECT item FROM trash WHERE kind='project');
CREATE TABLE IF NOT EXISTS project_order(project_id INTEGER PRIMARY KEY REFERENCES projects ON DELETE CASCADE,
    position INTEGER NOT NULL);
CREATE VIEW IF NOT EXISTS ordered_projects AS
    SELECT p.id,p.name,o.position FROM active_projects p LEFT JOIN project_order o ON o.project_id=p.id;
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
        import trending
        con.executescript(SCHEMA + trending.SCHEMA)
        columns = {r["name"] for r in con.execute("PRAGMA table_info(worklogs)")}
        if "project_id" not in columns:
            con.execute("ALTER TABLE worklogs ADD COLUMN project_id INTEGER REFERENCES projects ON DELETE SET NULL")
        if "category" not in columns:
            con.execute("ALTER TABLE worklogs ADD COLUMN category TEXT NOT NULL DEFAULT 'common'")
        con.execute("CREATE INDEX IF NOT EXISTS worklogs_project ON worklogs(project_id,day)")
        trending.migrate(con)
        purge_trash(con)
        # Older installations could save a full path without its parent rows.
        nested = con.execute("SELECT project_id,path FROM folders WHERE instr(path,'/') > 0").fetchall()
        for folder in nested:
            ensure_folder(con, folder["project_id"], folder["path"])


def purge_trash(con):
    expired = con.execute("SELECT kind,item FROM trash WHERE deleted <= datetime('now','-30 days')").fetchall()
    for kind, item in expired:
        if kind == "task":
            con.execute("DELETE FROM task_versions WHERE task=?", (item,))
            con.execute("DELETE FROM task_log WHERE task=?", (item,))
            con.execute("UPDATE imports SET task_id=NULL WHERE task_id=?", (item,))
            con.execute("DELETE FROM tasks WHERE id=?", (item,))
            con.execute("DELETE FROM trash WHERE kind='task' AND item=?", (item,))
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

    for kind, item in expired:
        if kind != "project" or con.execute("SELECT 1 FROM folders WHERE project_id=?", (item,)).fetchone():
            continue
        tasks = "SELECT id FROM tasks WHERE project_id=?"
        con.execute(f"DELETE FROM trash WHERE kind='task' AND item IN ({tasks})", (item,))
        for table, column in (("task_log", "task"), ("task_versions", "task"), ("imports", "task_id")):
            con.execute(f"DELETE FROM {table} WHERE {column} IN ({tasks})", (item,))
        for table in ("tasks", "notes", "grants", "tokens"):
            con.execute(f"DELETE FROM {table} WHERE project_id=?", (item,))
        con.execute("DELETE FROM projects WHERE id=?", (item,))
        con.execute("DELETE FROM trash WHERE kind='project' AND item=?", (item,))


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def password_hash(password, salt=None):
    salt = salt or secrets.token_hex(16)
    hashed = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=16384, r=8, p=1)
    return f"{salt}:{hashed.hex()}"


def normalize(value):
    return unicodedata.normalize("NFKC", value).casefold()


SEARCH_BODY = """SELECT v.body || ' ' || coalesce(s.content,'') FROM versions v
    LEFT JOIN screen_text s ON s.version_id=v.id WHERE v.id=?"""


def index_batch(con):
    # Keep the read and write in one short transaction so a screen edit cannot race the index.
    con.execute("BEGIN IMMEDIATE")
    ids = con.execute("""SELECT id FROM versions v
        WHERE id NOT IN (SELECT rowid FROM search_text)
        AND n=(SELECT max(n) FROM versions WHERE document_id=v.document_id) LIMIT 64""").fetchall()
    size = 0
    for (vid,) in ids:
        body = con.execute(SEARCH_BODY, (vid,)).fetchone()[0]
        con.execute("INSERT INTO search_text(rowid,body) VALUES(?,?)", (vid,normalize(body)))
        size += len(body)
        if size >= 2_000_000:
            break
    return len(ids)


def index_documents():
    while True:
        try:
            with database() as con:
                pending = index_batch(con)
        except sqlite3.Error as exc:
            logging.warning("Search index unavailable (%s)",type(exc).__name__)
            pending = False
        time.sleep(0.05 if pending else 30)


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
        raise ValueError("유효한 100MB 이하 PDF 미리보기가 필요합니다.")
    return pdf


def append_zip(con, owner, key, pos, data):
    if not data or len(data) > ZIP_CHUNK or pos < 0 or pos % ZIP_CHUNK or pos + len(data) > ZIP_LIMIT:
        raise ValueError("ZIP 조각의 크기나 순서를 확인하세요. 합계 2GB까지 가능합니다.")
    con.execute("BEGIN IMMEDIATE")
    if not pos:
        con.execute("DELETE FROM zip_uploads WHERE owner IS NOT NULL AND updated < datetime('now','-24 hours')")
        key = secrets.token_hex(24)
        con.execute("INSERT INTO zip_uploads VALUES(?,?,0,CURRENT_TIMESTAMP)", (key, owner))
    updated = con.execute("""UPDATE zip_uploads SET size=?,updated=CURRENT_TIMESTAMP
        WHERE id=? AND owner=? AND size=?""", (pos + len(data), key, owner, pos))
    if not updated.rowcount:
        raise ValueError("ZIP 전송이 만료됐거나 순서가 잘못되었습니다.")
    # Drop abandoned transfers before they can fill the NAS.
    total, count = con.execute("SELECT sum(size),count(*) FROM zip_uploads WHERE owner=?", (owner,)).fetchone()
    if total > ZIP_LIMIT or count > MAX_FILES:
        pending = con.execute("""SELECT id,size FROM zip_uploads WHERE owner=? AND id<>?
            ORDER BY updated,rowid""", (owner,key)).fetchall()
        for item, size in pending:
            con.execute("DELETE FROM zip_uploads WHERE id=?", (item,))
            total -= size
            count -= 1
            if total <= ZIP_LIMIT and count <= MAX_FILES:
                break
    con.execute("INSERT INTO zip_parts VALUES(?,?,?,?)", (key, pos, hashlib.sha256(data).digest(), data))
    return key


class ZipStream:
    """Seekable input for zipfile. Keep at most one SQLite part in memory."""
    def __init__(self, con, key, size):
        self.con, self.key, self.size = con, key, size
        self.pos, self.start, self.part = 0, -1, b""

    def __len__(self):
        return self.size

    def seekable(self):
        return True

    def tell(self):
        return self.pos

    def seek(self, offset, whence=0):
        target = (0, self.pos, self.size)[whence] + offset
        if target < 0:
            raise OSError("Invalid seek")
        self.pos = target
        return target

    def read(self, n=-1):
        n = self.size - self.pos if n < 0 else min(n, self.size - self.pos)
        if n > LIMIT:
            raise ValueError("ZIP에서 한 번에 읽을 수 있는 크기를 초과했습니다.")
        result = []
        while n > 0:
            start = self.pos // ZIP_CHUNK * ZIP_CHUNK
            if start != self.start:
                row = self.con.execute("SELECT data FROM zip_parts WHERE upload=? AND pos=?", (self.key,start)).fetchone()
                if row is None:
                    raise ValueError("ZIP 조각이 누락되었습니다.")
                self.part = row[0]
                self.start = start
            offset = self.pos - start
            piece = self.part[offset:offset+n]
            if not piece:
                raise ValueError("ZIP 조각이 누락되었습니다.")
            result.append(piece)
            self.pos += len(piece)
            n -= len(piece)
        return b"".join(result)

    def fingerprint(self):
        if self.size <= LIMIT:
            self.seek(0)
            return hashlib.sha256(self.read()).hexdigest()
        hashes = self.con.execute("SELECT hash FROM zip_parts WHERE upload=? ORDER BY pos", (self.key,))
        return hashlib.sha256(b"".join(r[0] for r in hashes)).hexdigest()


def resume_zip(con, owner, item):
    size = item["size"]
    if size <= LIMIT or not item["name"].lower().endswith(".zip"):
        return None
    pending = con.execute("""SELECT id,size FROM zip_uploads WHERE owner=? AND size<=?
        AND updated>=datetime('now','-24 hours') ORDER BY size DESC""", (owner,size))
    for key, pos in pending:
        if pos == size:
            if ZipStream(con,key,size).fingerprint() == item["hash"]:
                return {"upload":key, "pos":pos}
        elif pos % ZIP_CHUNK == 0 and isinstance(item.get("parts"),str):
            hashes = con.execute("SELECT hash FROM zip_parts WHERE upload=? ORDER BY pos", (key,))
            if item["parts"].startswith("".join(r[0].hex() for r in hashes)):
                return {"upload":key, "pos":pos}
    return None


def staged_zip(con, owner, item):
    if not isinstance(item, dict) or not isinstance(item.get("upload"), str) or not isinstance(item.get("filename"), str):
        raise ValueError("ZIP 업로드 정보를 확인하세요.")
    row = con.execute("SELECT size FROM zip_uploads WHERE id=? AND owner=?", (item["upload"],owner)).fetchone()
    if not row or PurePosixPath(item["filename"]).suffix.lower() != ".zip" or row[0] != item.get("size"):
        raise ValueError("ZIP 전송이 만료됐거나 크기가 다릅니다.")
    raw = ZipStream(con, item["upload"], row[0])
    if raw.fingerprint() != item.get("hash"):
        raise ValueError("전송한 ZIP 내용이 다릅니다. 다시 올려주세요.")
    return item["filename"], raw


def zip_members(archive):
    members = [info for info in archive.infolist() if not info.is_dir()]
    if not members:
        raise ValueError("빈 ZIP 파일입니다.")
    paths = {}
    for info in members:
        name = safe_name(info.filename)
        if name in paths:
            raise ValueError("ZIP에 같은 경로가 중복됩니다.")
        paths[name] = info
    if any(info.flag_bits & 1 for info in members):
        return paths, LOCKED_ZIP
    if len(members) > MAX_FILES or sum(info.file_size for info in members) > LIMIT:
        return paths, ARCHIVE_ENTRY
    pages = [p for p in paths if p.lower().endswith((".html", ".htm"))]
    indexes = [p for p in pages if PurePosixPath(p).name.lower() in {"index.html", "index.htm"}]
    indexes.sort(key=lambda path: path.count("/"))
    if indexes and (len(indexes) == 1 or indexes[0].count("/") < indexes[1].count("/")):
        return paths, indexes[0]
    return paths, pages[0] if len(pages) == 1 else None


@contextlib.contextmanager
def open_zip(raw):
    try:
        with zipfile.ZipFile(raw if isinstance(raw, ZipStream) else io.BytesIO(raw)) as archive:
            paths, entry = zip_members(archive)
            if entry != LOCKED_ZIP and len(raw) > LIMIT:
                entry = ARCHIVE_ENTRY
            yield archive, paths, entry
    except (zipfile.BadZipFile, RuntimeError, NotImplementedError, zlib.error, EOFError) as error:
        raise ValueError("ZIP을 읽을 수 없습니다. 일반 ZIP으로 다시 저장하세요.") from error


def folder_zip(filename, raw):
    if filename.lower().endswith(".zip") and len(raw) <= LIMIT:
        with open_zip(raw) as (_, _, entry):
            return not entry
    return False


def unpack(filename, original, attachments=()):
    filename = posixpath.basename(safe_name(filename))
    suffix = PurePosixPath(filename).suffix.lower()
    if len(attachments) >= MAX_FILES:
        raise ValueError(UPLOAD_RULE)
    extra_size = sum(len(data) for _, data in attachments)
    maximum = ZIP_LIMIT if suffix == ".zip" else LIMIT
    if extra_size > LIMIT or len(original) + extra_size > maximum:
        raise ValueError(UPLOAD_RULE)
    if suffix in (SOURCE_TYPES - {".html", ".htm"}) | BINARY_TYPES:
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
        with open_zip(original) as (archive, members, entry):
            if not entry:
                raise ValueError("HTML 시작 파일이 없는 ZIP은 폴더로 풀어 올리세요.")
            if entry in (LOCKED_ZIP, ARCHIVE_ENTRY):
                if entry == LOCKED_ZIP:
                    entry = filename
                assets = {} if isinstance(original, ZipStream) else {filename: original}
            else:
                if len(members) + len(attachments) > MAX_FILES or sum(i.file_size for i in members.values()) + extra_size > ZIP_LIMIT:
                    raise ValueError(UPLOAD_RULE)
                assets = {name: archive.read(info) for name, info in members.items()}
    else:
        raise ValueError("지원하지 않는 파일입니다. HTML, 문서, 이미지, 소스 또는 ZIP을 선택하세요.")
    for name, data in attachments:
        name = posixpath.basename(safe_name(name))
        if PurePosixPath(name).suffix.lower() not in TEXT_TYPES - {".html", ".htm"}:
            raise ValueError("별도 첨부는 Markdown, DIFF, 패치 또는 텍스트 파일을 선택하세요.")
        key = f"attachments/{name}"
        if key in assets:
            raise ValueError("같은 이름의 첨부가 있습니다.")
        assets[key] = data
    if sum(map(len, assets.values())) > maximum:
        raise ValueError(UPLOAD_RULE)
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


def upload(con, folder, filename, original, attachments, values, author, document_id=None, *, extracted_zip=False):
    if con.execute("SELECT 1 FROM trash WHERE (kind='folder' AND item=?) OR (kind='doc' AND item=?)",
                   (folder["id"], document_id)).fetchone():
        raise ValueError("먼저 휴지통에서 복원하세요.")
    if isinstance(original, ZipStream) and len(original) <= LIMIT:
        original.seek(0)
        original = original.read()
    if extracted_zip:
        # import_entries has already validated and unpacked this ZIP.
        entry, inferred_title, body, assets = ARCHIVE_ENTRY, filename, "", {}
    else:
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
                          (document_id, number, filename, None if isinstance(original, ZipStream) else original,
                           entry, body, author)).lastrowid
    if isinstance(original, ZipStream):
        con.execute("UPDATE zip_uploads SET owner=NULL WHERE id=?", (original.key,))
        con.execute("INSERT INTO zip_versions VALUES(?,?,?)", (version,original.key,original.fingerprint()))
    con.executemany("INSERT INTO assets VALUES(?,?,?)", ((version, name, data) for name, data in assets.items()))
    write_note(con, folder["project_id"], values, author, version)
    return document_id, version
