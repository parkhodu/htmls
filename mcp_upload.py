import base64
import json
import os
import re
import sys
import uuid
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener

from storage import LIMIT

UPLOAD_FIELDS = {
    "folder": {"type": "integer", "description": "list_folders에서 확인한 정확한 폴더 ID"},
    "file": {"type": "string", "description": "이 PC의 HTML, PDF, Word, Excel, 소스 파일 또는 ZIP 절대 경로"},
    "attachments": {"type": "array", "items": {"type": "string"}, "description": "Markdown, DIFF, 패치, 텍스트 경로"},
    "title": {"type": "string"},
    "done": {"type": "string", "description": "변경 내용"},
    "verification": {"type": "string", "description": "검증 결과"},
    "next": {"type": "string", "description": "다음 할 일"},
    "request_id": {"type": "string", "description": "실패 후 같은 요청을 재시도할 때 재사용할 ID"},
    "document": {"type": "integer", "description": "사용자가 새 버전 등록을 요청한 기존 문서 ID"},
}
AUTHORING_GUIDE = """DevArchive 문서 작성 지침
- 문서 제목과 목적을 먼저 적고, 실행 순서, 검증 방법, 참고 소스를 찾기 쉽게 구성하세요.
- HTML은 lang과 UTF-8, viewport를 선언하고 h1부터 제목 계층을 사용하세요. 시스템 글꼴,
  읽기 쉬운 대비와 줄 길이, 키보드 탐색을 유지하세요. 모바일에서 표와 코드만 가로 스크롤되게 하세요.
- 외부 CDN에 의존하지 마세요. 자체 CSS·JS·이미지가 있으면 상대 경로를 쓰고 index.html과 함께 ZIP으로 올리세요.
- 파일 선택 버튼 묶음에는 data-file-tabs를 붙이세요. 코드와 설정 예시에서 비밀값을 제거하세요.
- Markdown은 제목, 순서 목록, 언어가 표시된 코드 블록을 사용하세요. 소스와 CSV는 UTF-8을 권장합니다.
- PDF·Word·Excel은 인쇄 미리보기에서도 제목과 표 머리글이 보이게 하세요. Excel의 인쇄 영역과 페이지 방향을 확인하세요.
- list_folders로 대상을 확인하세요. 새 프로젝트는 create_project, 폴더는 create_folder로 만들고 반환 ID를 사용하세요.
- 인라인 HTML·Markdown·텍스트에는 create_text_document, 로컬 파일에는 upload_document, 소스 디렉터리에는
  upload_source_folder를 사용하세요. 문서와 소스의 반환 URL을 사용자에게 전달하세요.
"""

PROTOCOL_VERSIONS = ("2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25")
TOOLS = [
    {"name": "get_authoring_guide", "description": "DevArchive 문서 작성 및 업로드 지침을 읽습니다.",
     "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False}},
    {"name": "create_project", "description": "프로젝트 생성용 토큰으로 새 프로젝트와 루트 폴더를 만듭니다.",
     "inputSchema": {"type": "object", "properties": {
         "name": {"type": "string"}, "request_id": UPLOAD_FIELDS["request_id"]},
         "required": ["name"], "additionalProperties": False}},
    {"name": "create_folder", "description": "지정한 프로젝트에 폴더를 만듭니다. 경로는 프로젝트 기준입니다.",
     "inputSchema": {"type": "object", "properties": {
         "project": {"type": "integer"}, "path": {"type": "string"}, "request_id": UPLOAD_FIELDS["request_id"]},
         "required": ["project", "path"], "additionalProperties": False}},
    {"name": "create_text_document", "description": "HTML, Markdown 또는 텍스트 원문을 새 문서로 등록합니다.",
     "inputSchema": {"type": "object", "properties": {
         **{key: value for key, value in UPLOAD_FIELDS.items() if key not in {"file", "document"}},
         "filename": {"type": "string"}, "content": {"type": "string"}},
         "required": ["folder", "filename", "content"], "additionalProperties": False}},
    {"name":"upload_source_folder","description":"지정한 로컬 소스 폴더를 한 작업 건으로 등록합니다. 같은 경로의 기존 파일은 새 버전으로 저장됩니다.",
     "inputSchema":{"type":"object","properties":{"folder":UPLOAD_FIELDS["folder"],"directory":{"type":"string"},
        "request_id":UPLOAD_FIELDS["request_id"]},"required":["folder","directory"],"additionalProperties":False}},
    {"name": "list_folders", "description": "이 연결이 허용된 프로젝트의 폴더를 조회합니다. 폴더나 파일 후보가 여러 개면 사용자에게 확인합니다.",
     "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False}},
    {"name": "upload_document", "description": "사용자가 올리라고 지정한 로컬 HTML, 소스 파일 또는 ZIP을 선택한 폴더에 올립니다. 당시 작업 기록과 원본 첨부를 함께 등록할 수 있습니다.",
     "inputSchema": {"type": "object", "properties": {k: v for k, v in UPLOAD_FIELDS.items() if k != "document"},
                     "required": ["folder", "file"], "additionalProperties": False}},
    {"name": "add_document_version", "description": "사용자가 명시한 기존 문서의 새 버전을 등록합니다.",
     "inputSchema": {"type": "object", "properties": UPLOAD_FIELDS,
                     "required": ["folder", "document", "file"], "additionalProperties": False}},
]


class NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def request(path, data=None):
    origin, token = os.getenv("DOCS_ORIGIN", "http://localhost:8080").rstrip("/"), os.getenv("DOCS_AGENT_TOKEN")
    address = urlparse(origin)
    if address.scheme != "https" and not (address.scheme == "http" and address.hostname in {"localhost", "127.0.0.1", "::1"}):
        raise ValueError("원격 NAS 주소는 HTTPS를 사용해야 합니다.")
    if address.username or address.password or address.path or address.query or address.fragment or not address.hostname:
        raise ValueError("DOCS_ORIGIN에는 문서함 서버 주소를 지정하세요.")
    if not token:
        raise ValueError("DOCS_AGENT_TOKEN을 설정하세요.")
    headers = {"Authorization": f"Bearer {token}"}
    if data is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(data, ensure_ascii=False).encode()
    req = Request(origin + path, data, headers)
    try:
        with build_opener(NoRedirects).open(req, timeout=60) as res:
            return json.load(res)
    except HTTPError as error:
        try:
            message = json.load(error).get("error", str(error))
        except ValueError:
            message = f"업로드 서버가 HTTP {error.code}를 반환했습니다."
        raise ValueError(message) from error


def local_file(filename, maximum):
    roots = [Path(p).resolve() for p in os.getenv("DOCS_UPLOAD_ROOTS", str(Path.cwd())).split(os.pathsep) if p]
    filename = Path(filename)
    if not filename.is_absolute():
        raise ValueError("파일의 절대 경로를 입력하세요.")
    path = filename.resolve(strict=True)
    if any(p.lower() in {".git", "node_modules", "build", "dist"} or p.lower().startswith(".env") for p in path.parts):
        raise ValueError("환경 설정과 빌드 폴더는 제외됩니다.")
    if not path.is_file() or not any(path.is_relative_to(root) for root in roots):
        raise ValueError("허용된 작업 폴더 안의 파일을 선택하세요.")
    with path.open("rb") as source:
        data = source.read(maximum + 1)
    if len(data) > maximum:
        raise ValueError("파일 합계는 24MB까지 가능합니다.")
    return {"filename": path.name, "base64": base64.b64encode(data).decode()}, len(data)


def call_tool(name, args):
    if name == "get_authoring_guide":
        return {"guide": AUTHORING_GUIDE}
    if name in {"create_project", "create_folder"}:
        endpoint = "/api/projects" if name == "create_project" else "/api/folders"
        fields = ("name",) if name == "create_project" else ("project", "path")
        data = {field: args[field] for field in fields}
        data["request_id"] = args.get("request_id") or uuid.uuid4().hex
        try:
            return request(endpoint, data)
        except OSError as error:
            raise ValueError(f"연결을 확인하세요. 재시도 요청 ID: {data['request_id']}") from error
    if name == "list_folders":
        return request("/api/folders")
    if name == "upload_source_folder":
        from storage import SOURCE_TYPES
        folder = Path(args["directory"])
        if not folder.is_absolute() or not folder.is_dir():
            raise ValueError("로컬 소스 폴더의 절대 경로가 필요합니다.")
        folder = folder.resolve()
        roots = [Path(p).resolve() for p in os.getenv("DOCS_UPLOAD_ROOTS", str(Path.cwd())).split(os.pathsep) if p]
        if not any(folder.is_relative_to(root) for root in roots):
            raise ValueError("허용된 작업 폴더를 지정하세요.")
        files = []
        remaining = LIMIT
        for current, dirs, names in os.walk(folder):
            dirs[:] = sorted(d for d in dirs if d.lower() not in {".git","node_modules","dist","build","target",".venv","__pycache__"}
                              and not d.lower().startswith(".env") and not (Path(current)/d).is_symlink())
            for filename in sorted(names):
                path = Path(current)/filename
                if path.suffix.lower() not in SOURCE_TYPES or filename.lower().startswith(".env") or path.is_symlink():
                    continue
                if len(files) >= 500:
                    raise ValueError("폴더 파일이 500개를 초과합니다.")
                item,size = local_file(path,remaining)
                remaining -= size
                item["filename"] = path.relative_to(folder.parent).as_posix()
                files.append(item)
        data = {"request_id":args.get("request_id") or uuid.uuid4().hex,"folder":args["folder"],"sources":files}
        return request("/api/import",data)
    if name not in {"upload_document", "add_document_version", "create_text_document"}:
        raise ValueError("알 수 없는 도구입니다.")
    if type(args.get("folder")) is not int or args["folder"] <= 0:
        raise ValueError("폴더 목록의 ID를 지정하세요.")
    files = args.get("attachments", [])
    if not isinstance(files, list) or len(files) > 80:
        raise ValueError("첨부는 80개까지 지정할 수 있습니다.")
    if name == "create_text_document":
        filename, content = args["filename"], args["content"]
        if (not isinstance(filename, str) or "/" in filename or "\\" in filename
                or Path(filename).suffix.lower() not in {".html", ".htm", ".md", ".txt", ".csv"}
                or not isinstance(content, str)):
            raise ValueError("파일명과 HTML, Markdown, 텍스트 또는 CSV 원문을 입력하세요.")
        raw = content.encode("utf-8")
        used = len(raw)
        if used > LIMIT:
            raise ValueError("파일 합계는 24MB까지 지원합니다.")
        main = {"filename": filename, "base64": base64.b64encode(raw).decode()}
    else:
        main, used = local_file(args["file"], LIMIT)
    attachments = []
    for path in files:
        item, size = local_file(path, LIMIT - used)
        attachments.append(item)
        used += size
    data = {k: args[k] for k in ("folder", "title", "done", "verification", "next") if k in args}
    data.update(main, attachments=attachments, request_id=args.get("request_id") or uuid.uuid4().hex)
    if not re.fullmatch(r"[a-zA-Z0-9_-]{8,100}", data["request_id"]):
        raise ValueError("요청 ID 형식을 확인하세요.")
    if name == "add_document_version":
        if type(args.get("document")) is not int or args["document"] <= 0:
            raise ValueError("새 버전을 추가할 문서 ID가 필요합니다.")
        data["document"] = args["document"]
    try:
        return request("/api/upload", data)
    except OSError as error:
        raise ValueError(f"연결을 확인하세요. 재시도 요청 ID: {data['request_id']}") from error


def http_tool_schema(tool):
    name = tool["name"]
    schema = tool["inputSchema"]
    fields = dict(schema["properties"])
    required = list(schema.get("required", []))
    description = tool["description"]
    if "attachments" in fields:
        fields["attachments"] = {"type": "array", "maxItems": 80, "items": {
            "type": "object", "properties": {"filename": {"type": "string"}, "base64": {"type": "string"}},
            "required": ["filename", "base64"], "additionalProperties": False}}
    if "file" in fields:
        del fields["file"]
        fields.update(filename={"type": "string"}, base64={"type": "string"})
        required.remove("file")
        required.extend(["filename", "base64"])
        description = ("기존 문서의 새 버전" if name == "add_document_version" else "새 문서") + \
            "을 파일명과 Base64 원본으로 등록합니다. PDF, Word, Excel, HTML, ZIP, 소스를 지원합니다."
    if name == "upload_source_folder":
        del fields["directory"]
        fields["sources"] = {"type": "array", "minItems": 1, "maxItems": 500, "items": {
            "type": "object", "properties": {"filename": {"type": "string"}, "content": {"type": "string"}},
            "required": ["filename", "content"], "additionalProperties": False}}
        required = ["folder", "sources"]
        description = "소스의 상대 경로와 UTF-8 원문을 한 작업으로 등록합니다. 기존 경로에는 새 버전이 추가됩니다."
    return {"name": name, "description": description, "inputSchema": {
        **schema, "properties": fields, "required": required}}


HTTP_TOOLS = [http_tool_schema(tool) for tool in TOOLS]


def http_arguments(name, args):
    schema = next((tool["inputSchema"] for tool in HTTP_TOOLS if tool["name"] == name), None)
    if not schema or not isinstance(args, dict) or args.keys() - schema["properties"].keys():
        raise ValueError("원격 도구 이름과 입력 항목을 확인하세요. 로컬 경로 대신 파일 내용을 전송하세요.")
    if any(key not in args for key in schema["required"]):
        raise ValueError("필수 항목을 입력하세요.")
    for key, value in args.items():
        expected = {"integer": int, "array": list, "string": str}[schema["properties"][key]["type"]]
        if type(value) is not expected or (expected is int and value <= 0):
            raise ValueError(f"{key} 형식을 확인하세요.")
    if len(args.get("attachments", [])) > 80:
        raise ValueError("첨부는 80개까지 지정할 수 있습니다.")
    data = dict(args)
    if name == "create_text_document":
        if Path(data["filename"]).suffix.lower() not in {".html", ".htm", ".md", ".txt", ".csv"}:
            raise ValueError("HTML, Markdown, 텍스트 또는 CSV를 선택하세요.")
        data["base64"] = base64.b64encode(data.pop("content").encode()).decode()
    if name == "upload_source_folder":
        if not 1 <= len(data["sources"]) <= 500:
            raise ValueError("소스 파일 1~500개를 전송하세요.")
        files = []
        for item in data["sources"]:
            if not isinstance(item, dict) or not isinstance(item.get("content"), str):
                raise ValueError("소스 파일의 상대 경로와 원문이 필요합니다.")
            files.append({"filename": item["filename"], "base64": base64.b64encode(item["content"].encode()).decode()})
        data["sources"] = files
    data.setdefault("request_id", uuid.uuid4().hex)
    return data


def dispatch(message, *, tools=TOOLS, invoke=call_tool):
    method, params = message.get("method"), message.get("params") or {}
    if method == "initialize":
        offered = params.get("protocolVersion")
        version = offered if offered in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[-1]
        return {"protocolVersion": version, "capabilities": {"tools": {}},
                "serverInfo": {"name": "synology-document-workspace", "version": "0.1.0"}}
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": tools}
    if method == "tools/call":
        try:
            result = invoke(params.get("name"), params.get("arguments", {}))
            return {"content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False)}]}
        except (ValueError, OSError, KeyError, TypeError) as error:
            return {"content": [{"type": "text", "text": str(error)}], "isError": True}
    raise LookupError(method)


def main():
    for line in sys.stdin.buffer:
        reply = {"jsonrpc": "2.0", "id": None}
        try:
            message = json.loads(line)
            if not isinstance(message, dict) or message.get("jsonrpc") != "2.0" or not isinstance(message.get("method"), str):
                raise TypeError
            if "id" not in message:
                continue
            reply["id"] = message["id"]
            reply["result"] = dispatch(message)
        except json.JSONDecodeError:
            reply["error"] = {"code": -32700, "message": "Parse error"}
        except LookupError:
            reply["error"] = {"code": -32601, "message": "Method not found"}
        except (TypeError, ValueError):
            reply["error"] = {"code": -32600, "message": "Invalid request"}
        print(json.dumps(reply), flush=True)


if __name__ == "__main__":
    main()
