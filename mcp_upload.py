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
    "file": {"type": "string", "description": "이 PC의 HTML, 소스 파일 또는 ZIP 절대 경로"},
    "attachments": {"type": "array", "items": {"type": "string"}, "description": "Markdown, DIFF, 패치, 텍스트 경로"},
    "title": {"type": "string"},
    "done": {"type": "string", "description": "변경 내용"},
    "verification": {"type": "string", "description": "검증 결과"},
    "next": {"type": "string", "description": "다음 할 일"},
    "request_id": {"type": "string", "description": "실패 후 같은 요청을 재시도할 때 재사용할 ID"},
    "document": {"type": "integer", "description": "사용자가 새 버전 등록을 요청한 기존 문서 ID"},
}
TOOLS = [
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
    if name not in {"upload_document", "add_document_version"}:
        raise ValueError("알 수 없는 도구입니다.")
    if type(args.get("folder")) is not int or args["folder"] <= 0:
        raise ValueError("폴더 목록의 ID를 지정하세요.")
    files = args.get("attachments", [])
    if not isinstance(files, list) or len(files) > 80:
        raise ValueError("첨부는 80개까지 지정할 수 있습니다.")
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


def dispatch(message):
    method, params = message.get("method"), message.get("params") or {}
    if method == "initialize":
        offered = params.get("protocolVersion")
        version = offered if offered in {"2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25"} else "2025-11-25"
        return {"protocolVersion": version, "capabilities": {"tools": {}},
                "serverInfo": {"name": "synology-document-workspace", "version": "0.1.0"}}
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": TOOLS}
    if method == "tools/call":
        try:
            result = call_tool(params.get("name"), params.get("arguments") or {})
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
