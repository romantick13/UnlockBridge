"""
UnlockBridge — file-access MCP server with human-in-the-loop safety.

Part of the UnlockBridge stack: gives browser-based AI chats safe,
human-approved access to local files. The model proposes; the human disposes.

Works with any MCP-compatible client (Cherry Studio, bridges, IDE agents)
via SSE transport. Search/RAG layer intentionally excluded — pair it with
your own MCP knowledge server if needed.
"""

import os
import json
import uuid
import secrets
import asyncio
import time
import tempfile

import yaml
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from sse_starlette.sse import EventSourceResponse

# --- ПУТИ (все переопределяются env — см. README) ---
BASE          = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH   = os.environ.get("FB_ACL",     os.path.join(BASE, "config", "acl.yaml"))
TOKEN_PATH    = os.environ.get("FB_TOKEN",   os.path.join(BASE, "config", ".bridge_token"))
ORIGINS_PATH  = os.environ.get("FB_ORIGINS", os.path.join(BASE, "config", "bridge_origins.json"))
HOST          = os.environ.get("FB_HOST", "127.0.0.1")
PORT          = int(os.environ.get("FB_PORT", "8790"))
MAX_READ_SIZE = 2 * 1024 * 1024  # 2 MiB
SERVER_VERSION = "1.0"

# --- АУТЕНТИФИКАЦИЯ (опционально, для LAN-доступа) ---
REQUIRE_TOKEN = os.environ.get("MCP_REQUIRE_TOKEN", "").lower() in ("1", "true", "yes")

def _load_allowed_origins() -> list[str]:
    if not os.path.exists(ORIGINS_PATH):
        return []
    try:
        with open(ORIGINS_PATH, encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, list):
            print(f"⚠ {ORIGINS_PATH}: ожидается JSON-массив, получено {type(data).__name__} — CORS-фильтр отключён")
            return []
        return [x for x in data if isinstance(x, str)]
    except json.JSONDecodeError as e:
        print(f"⚠ {ORIGINS_PATH}: невалидный JSON ({e}) — CORS-фильтр отключён")
        return []

ALLOWED_ORIGINS = _load_allowed_origins()

def _load_or_create_token() -> str:
    if os.path.exists(TOKEN_PATH):
        with open(TOKEN_PATH, "r") as f:
            return f.read().strip()
    token = secrets.token_hex(32)
    os.makedirs(os.path.dirname(TOKEN_PATH), exist_ok=True)
    with open(TOKEN_PATH, "w") as f:
        f.write(token)
    return token

API_TOKEN = _load_or_create_token()

app = FastAPI(title="UnlockBridge")

_allowed = ALLOWED_ORIGINS or ["*"]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_allowed,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-UnlockBridge-Client"],
)

sessions: dict[str, asyncio.Queue] = {}

# --- БЕЗОПАСНОСТЬ (ACL, deny-by-default) ---
_acl_cache, _acl_ts = None, 0.0

def load_acl():
    global _acl_cache, _acl_ts
    if _acl_cache is not None and time.time() - _acl_ts < 5.0:
        return _acl_cache
    with open(CONFIG_PATH, 'r', encoding='utf-8') as f:
        _acl_cache = yaml.safe_load(f).get('disk_access', {})
        _acl_ts = time.time()
    return _acl_cache

def _is_subpath(child: str, parent: str) -> bool:
    try:
        c, p = os.path.normcase(child), os.path.normcase(parent)
        return os.path.commonpath([c, p]) == p
    except ValueError:
        return False

def check_access(file_path: str, mode: str = 'read') -> tuple[bool, str]:
    acl = load_acl()
    real_path = os.path.realpath(file_path)
    for denied in acl.get('denied', []):
        if _is_subpath(real_path, os.path.realpath(denied)):
            return False, "⛔ Доступ запрещен политикой безопасности."
    for allowed_dir in acl.get(f"{mode}_allowed", []):
        if _is_subpath(real_path, os.path.realpath(allowed_dir)):
            return True, "✅"
    return False, "⛔ Путь не в списке разрешенных."

# --- ИНСТРУМЕНТЫ ---
def tool_read_file(arguments: dict) -> str:
    path = arguments.get("path", "")
    offset = max(0, int(arguments.get("offset", 0) or 0))
    length = min(int(arguments.get("length", 0) or 0), MAX_READ_SIZE)
    is_allowed, msg = check_access(path, 'read')
    if not is_allowed:
        return msg
    try:
        size = os.path.getsize(path)
        if size > MAX_READ_SIZE and length == 0:
            return (f"⛔ Файл {size // 1024} KiB больше лимита {MAX_READ_SIZE // 1024} KiB. "
                    f"Читай частями: передай offset/length (в байтах). Размер файла: {size} байт.")
        with open(path, 'rb') as f:
            if offset:
                f.seek(offset)
            raw = f.read(length if length > 0 else MAX_READ_SIZE)
        if offset > 0 or length > 0:
            return raw.decode('utf-8', errors='replace')
        if raw.startswith(b'\xef\xbb\xbf'):
            return raw.decode('utf-8-sig')
        if raw.startswith(b'\xff\xfe') or raw.startswith(b'\xfe\xff'):
            return raw.decode('utf-16')
        for enc in ('utf-8', 'cp1251'):
            try:
                return raw.decode(enc)
            except UnicodeDecodeError:
                continue
        return raw.decode('utf-8', errors='replace')
    except Exception as e:
        return f"Ошибка: {e}"

def tool_read_many(arguments: dict) -> str:
    """Батчевое чтение: до 10 файлов за вызов, суммарно ≤1 MiB контента.

    Форма 1 (контракт): {"files": [{"path": "...", "offset"?: 0, "length"?: 0}]}
    Форма 2 (совместимость): {"paths": ["a.md", "b.md"]}
    Относительные пути разрешаются от workspace_root (если передан)
    или от DEFAULT_BASE — корень моста/проектов.
    """
    BUDGET = 1 * 1024 * 1024
    DEFAULT_BASE = os.path.join(BASE, "mcpbridge")  # база относительных путей по умолчанию

    hint_compat = False
    items = arguments.get("files")
    if not items and isinstance(arguments.get("paths"), list):
        items = [{"path": p} for p in arguments["paths"]]
        hint_compat = True

    if not items or not isinstance(items, list):
        return ("Ошибка: ожидается {\"files\": [{\"path\": \"...\"}, ...]}. "
                "НЕ передавай {\"paths\": [...]}. Пример: "
                "{\"files\": [{\"path\": \"mcpbridge/host_main.py\"}], "
                "\"workspace_root\": \"D:\\\\UnlockBridge\"}")

    if len(items) > 10:
        return f"Ошибка: максимум 10 файлов за вызов (пришло {len(items)})"

    base = arguments.get("workspace_root") or DEFAULT_BASE

    results, report = [], []
    used = 0
    note = "Форма paths нормализована в files (совместимость).\n\n" if hint_compat else ""

    for i, item in enumerate(items):
        if not isinstance(item, dict):
            results.append({"index": i, "status": "error: item is not dict"})
            report.append({"index": i, "status": "error"})
            continue
        if used >= BUDGET:
            report.append({"index": i, "path": item.get("path", "?"),
                           "status": "skipped: budget exhausted"})
            continue

        path = item.get("path", "")
        offset = max(0, int(item.get("offset", 0) or 0))
        length = min(int(item.get("length", 0) or 0), BUDGET - used) if item.get("length") else 0

        if not os.path.isabs(path):
            path = os.path.join(base, path.replace("/", os.sep))
        path = os.path.normpath(path)

        is_allowed, msg = check_access(path, 'read')
        if not is_allowed:
            results.append({"index": i, "path": path, "status": "denied"})
            report.append({"index": i, "path": path, "status": "denied"})
            continue

        try:
            fsize = os.path.getsize(path)
            want = length if length > 0 else max(0, min(fsize - offset, BUDGET - used))
            if want <= 0 and length == 0:
                results.append({"index": i, "path": path, "status": "skipped: budget exhausted"})
                report.append({"index": i, "path": path, "status": "budget_skip", "file_size": fsize})
                continue

            with open(path, 'rb') as f:
                f.seek(offset)
                raw = f.read(want)
            text = raw.decode('utf-8', errors='replace')
            used += len(raw)
            truncated = (offset + len(raw)) < fsize
            results.append({"index": i, "path": path, "content": text})
            report.append({"index": i, "path": path, "status": "ok",
                           "bytes_read": len(raw), "file_size": fsize, "truncated": truncated})
        except FileNotFoundError:
            results.append({"index": i, "path": path, "status": "not_found"})
            report.append({"index": i, "path": path, "status": "not_found"})
        except PermissionError:
            results.append({"index": i, "path": path, "status": "permission_denied"})
            report.append({"index": i, "path": path, "status": "permission_denied"})
        except Exception as e:
            results.append({"index": i, "path": path, "status": f"error: {e}"})
            report.append({"index": i, "path": path, "status": f"error: {e}"})

    parts = []
    for r, c in zip(report, results):
        content = c.get("content")
        if content is not None:
            parts.append(f"=== ФАЙЛ {r['index'] + 1}: {c['path']} [{r['status']}] ===\n{content}")
    summary = {"files": report, "budget_used_bytes": used, "budget_total_bytes": BUDGET}
    parts.append("=== СВОДКА ===\n" + json.dumps(summary, ensure_ascii=False, indent=1))
    return note + "\n\n".join(parts)

def tool_write_file(arguments: dict) -> str:
    path = arguments.get("path", "")
    content = arguments.get("content", "")
    is_allowed, msg = check_access(path, 'write')
    if not is_allowed:
        return msg
    try:
        d = os.path.dirname(path)
        if d:
            os.makedirs(d, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=d or ".", prefix=".unlock-tmp-")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(content)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
        return f"✅ Сохранено: {path}"
    except Exception as e:
        return f"Ошибка: {e}"

TOOLS_MAP = {
    "read_file": tool_read_file,
    "read_many": tool_read_many,
    "write_file": tool_write_file,
}

TOOLS_SCHEMAS = [
    {"name": "read_file", "description": "Reads a file from disk. For files >2MiB use offset/length (in bytes) and read in parts. Auto-detects encoding (UTF-8, UTF-16, cp1251).", "inputSchema": {"type": "object", "properties": {"path": {"type": "string"}, "offset": {"type": "integer", "description": "Byte offset for partial reads"}, "length": {"type": "integer", "description": "Bytes to read"}}, "required": ["path"]}},
    {"name": "read_many", "description": "Batch-read up to 10 files in one call (large files: graphs, diffs, logs). Format: {\"files\": [{\"path\": \"...\"}]} — NOT {\"paths\": [...]}. Relative paths resolve against workspace_root. Total content budget: 1 MiB — files beyond budget are marked budget_skip. Each path is ACL-checked individually. Response: file contents + summary.", "inputSchema": {"type": "object", "properties": {"files": {"type": "array", "items": {"type": "object", "properties": {"path": {"type": "string"}, "offset": {"type": "integer"}, "length": {"type": "integer"}}, "required": ["path"]}, "minItems": 1, "maxItems": 10}, "workspace_root": {"type": "string", "description": "Base for relative paths, e.g. D:\\UnlockBridge"}}, "required": ["files"]}},
    {"name": "write_file", "description": "Writes a file to disk (atomic: tmp + fsync + replace).", "inputSchema": {"type": "object", "properties": {"path": {"type": "string"}, "content": {"type": "string"}}, "required": ["path", "content"]}}
]

# --- АУТЕНТИФИКАЦИЯ ---
def _check_auth(request: Request) -> bool:
    if not REQUIRE_TOKEN:
        return True
    auth = request.headers.get("Authorization", "")
    return auth == f"Bearer {API_TOKEN}"

def _unauthorized() -> dict:
    return {"jsonrpc": "2.0", "id": None,
            "error": {"code": -32001, "message": "unauthorized"}}

# --- MCP ПРОТОКОЛ (SSE) ---

@app.get("/sse")
async def handle_sse(request: Request):
    if not _check_auth(request):
        return _unauthorized()

    session_id = str(uuid.uuid4())
    queue = asyncio.Queue()
    sessions[session_id] = queue

    async def event_generator():
        try:
            yield {"event": "endpoint", "data": f"/messages?session_id={session_id}"}
            while True:
                try:
                    data = await asyncio.wait_for(queue.get(), timeout=30.0)
                    yield {"event": "message", "data": json.dumps(data)}
                except asyncio.TimeoutError:
                    yield {"event": "ping", "data": ""}
        finally:
            sessions.pop(session_id, None)

    return EventSourceResponse(event_generator())


@app.post("/messages")
async def handle_messages(request: Request, session_id: str):
    if not _check_auth(request):
        return _unauthorized()

    queue = sessions.get(session_id)
    if not queue:
        return {"jsonrpc": "2.0", "id": None,
                "error": {"code": -32002, "message": f"session {session_id} not found"}}

    body = await request.json()
    method = body.get("method")
    req_id = body.get("id")

    if method and method.startswith("notifications/"):
        return {"status": "ok"}

    response = {"jsonrpc": "2.0", "id": req_id}

    if method == "initialize":
        client_version = body.get("params", {}).get("protocolVersion", "2024-11-05")
        response["result"] = {
            "protocolVersion": client_version,
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "UnlockBridge", "version": SERVER_VERSION}
        }
    elif method == "ping":
        response["result"] = {}
    elif method == "tools/list":
        response["result"] = {"tools": TOOLS_SCHEMAS}
    elif method == "tools/call":
        tool_name = body.get("params", {}).get("name")
        arguments = body.get("params", {}).get("arguments", {})

        if tool_name in TOOLS_MAP:
            try:
                result_text = await asyncio.to_thread(TOOLS_MAP[tool_name], arguments)
                response["result"] = {"content": [{"type": "text", "text": result_text}]}
            except Exception as e:
                response["result"] = {
                    "content": [{"type": "text", "text": f"Error: {e}"}],
                    "isError": True,
                }
        else:
            response["error"] = {"code": -32601, "message": f"Tool {tool_name} not found"}
    else:
        response["error"] = {"code": -32601, "message": "Method not found"}

    if queue:
        await queue.put(response)
    return {"status": "ok"}


@app.get("/health")
async def health(request: Request):
    if not _check_auth(request):
        return {"status": "ok", "auth": "required"}
    return {"status": "ok", "auth": "token" if REQUIRE_TOKEN else "open",
            "sessions": len(sessions)}


if __name__ == "__main__":
    import uvicorn
    print(f"UnlockBridge file server: http://{HOST}:{PORT}/sse")
    print(f"Auth: {'ON (Bearer)' if REQUIRE_TOKEN else 'OFF'}")
    if ALLOWED_ORIGINS:
        print(f"CORS origins: {ALLOWED_ORIGINS}")
    else:
        print("⚠ CORS: unrestricted (bridge_origins.json empty/absent) — fine for localhost bridges")
    print(f"ACL: {CONFIG_PATH} (edit paths before first real use!)")
    uvicorn.run(app, host=HOST, port=PORT)