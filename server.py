"""
UnlockBridge — file-access MCP server (READ-ONLY) with human-in-the-loop safety.

Part of the UnlockBridge stack: gives browser-based AI chats safe,
human-approved access to local files. The model proposes; the human disposes.

Works with any MCP-compatible client (Cherry Studio, bridges, IDE agents)
via SSE transport. Search/RAG layer intentionally excluded — pair it with
your own MCP knowledge server if needed.

v1.2 [rev-Kimi-7, fixes 1/2/11]:
  - fix-1 (БЛОКЕР): CORS fail-closed. Было: ALLOWED_ORIGINS or ["*"] —
    пустой whitelist давал ACAO:* → drive-by чтение read_allowed файлов
    любым сайтом из браузера владельца (REQUIRE_TOKEN по умолчанию OFF).
    Стало: пустой whitelist = ACAO не ставится вовсе; не-браузерные
    клиенты (мост, Cherry Studio) CORS не видят — им всё равно.
  - fix-2: HARD-DENY секретов В КОДЕ (symmetric to gateway): .env*,
    *.pem/.key/.p12/.pfx, *.sqlite(3), id_rsa/id_ed25519/id_ecdsa (+.pub
    через префиксы), .bridge_token — до ACL-проверок. yaml-glob невозможен,
    поэтому суффиксы/имена здесь.
  - fix-11: WARNING при биндинге не на 127.0.0.1 без REQUIRE_TOKEN.
  - fix-10: offset/length-конверсии внутри try (битый аргумент не валит
    батч целиком).
v1.1 [phase-A]: write_file СНЯТ — сервер READ-ONLY, все записи через мост
  (gateway 2PC + human gate). readOnlyHint: true на всех тулах.
  ACL fail-closed: битый/чужой yaml = deny-all, не исключение.
"""
import os
import json
import uuid
import secrets
import asyncio
import time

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
MAX_READ_SIZE = 2 * 1024 * 1024  # 2 MiB — interior limit, сознательно вне FB_* env
SERVER_VERSION = "1.2"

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

# [v1.2 fix-1] CORS fail-closed: пустой whitelist = НЕ ставим middleware
# вовсе → ни одного ACAO-заголовка → браузеры блокируют кросс-ориджин
# чтение. НЕ-браузерные клиенты (мост, Cherry Studio) CORS не соблюдают —
# им всё равно. ["*"] = drive-by чтение файлов из любого сайта браузера.
_allowed = ALLOWED_ORIGINS
if _allowed:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=_allowed,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-UnlockBridge-Client"],
    )
else:
    print("🔒 CORS: whitelist пуст — кросс-ориджин браузерные запросы БУДУТ ЗАБЛОКИРОВАНЫ (fail-closed, ок для моста)")

sessions: dict[str, asyncio.Queue] = {}

# --- БЕЗОПАСНОСТЬ (ACL, deny-by-default) ---
_acl_cache, _acl_ts = None, 0.0

def load_acl():
    # Грабля №22: конфиг в ANSI валит тул с непонятной ошибкой данных.
    # Fail-closed: ACL не читается → deny-all + явный текст, не исключение.
    global _acl_cache, _acl_ts
    if _acl_cache is not None and time.time() - _acl_ts < 5.0:
        return _acl_cache
    try:
        with open(CONFIG_PATH, 'r', encoding='utf-8') as f:
            _acl_cache = yaml.safe_load(f).get('disk_access', {})
            _acl_ts = time.time()
            return _acl_cache
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as e:
        print(f"⛔ ACL UNREADABLE ({e}) — deny-by-default на все пути до починки")
        _acl_cache = {}      # нет allowed → check_access всё deny
        _acl_ts = time.time()
        return _acl_cache

def _is_subpath(child: str, parent: str) -> bool:
    try:
        c, p = os.path.normcase(child), os.path.normcase(parent)
        return os.path.commonpath([c, p]) == p
    except ValueError:
        return False

# [v1.2 fix-2] HARD-DENY секретов В КОДЕ — симметрия с gateway deny-листами.
# Glob в acl.yaml невозможен → суффиксы/имена здесь, до ACL-проверок.
_HARD_DENY_SUFFIXES = (".pem", ".key", ".p12", ".pfx", ".sqlite", ".sqlite3")
_HARD_DENY_NAMES = {"id_rsa", "id_ed25519", "id_ecdsa", ".bridge_token"}

def _hard_denied(real_path: str) -> bool:
    b = os.path.basename(real_path).lower()
    return (
        b == ".env"
        or b.startswith(".env.")
        or b.endswith(_HARD_DENY_SUFFIXES)
        or b in _HARD_DENY_NAMES
        or b.startswith(("id_rsa.", "id_ed25519.", "id_ecdsa."))
    )

def check_access(file_path: str, mode: str = 'read') -> tuple[bool, str]:
    acl = load_acl()
    real_path = os.path.realpath(file_path)
    # [v1.2 fix-2] hard-deny ДО ACL: секреты не отдаём, даже если юзер
    # сам добавил их корень в read_allowed
    if _hard_denied(real_path):
        return False, "⛔ Файл отклонён hard-deny (потенциальный секрет)."
    for denied in acl.get('denied', []):
        if _is_subpath(real_path, os.path.realpath(denied)):
            return False, "⛔ Доступ запрещен политикой безопасности."
    for allowed_dir in acl.get(f"{mode}_allowed", []):
        if _is_subpath(real_path, os.path.realpath(allowed_dir)):
            return True, "✅"
    return False, "⛔ Путь не в списке разрешенных."

# --- ИНСТРУМЕНТЫ (read-only, v1.1+) ---

def tool_read_file(arguments: dict) -> str:
    path = arguments.get("path", "")
    is_allowed, msg = check_access(path, 'read')
    if not is_allowed:
        return msg
    try:
        # [v1.2 fix-10] конверсии аргументов внутри try: битый аргумент
        # даёт читаемую ошибку тула, а не исключение в handler
        offset = max(0, int(arguments.get("offset", 0) or 0))
        length = min(int(arguments.get("length", 0) or 0), MAX_READ_SIZE)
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

    [v1.1] NOTE: paths НЕ резолвятся от workspace моста — сервер не знает
    про workspaces. Модель обязана передавать workspace_root, см. skill.md.
    """
    BUDGET = 1 * 1024 * 1024
    DEFAULT_BASE = os.path.join(BASE, "mcpbridge")  # историческая база относительных путей

    hint_compat = False
    items = arguments.get("files")
    if not items and isinstance(arguments.get("paths"), list):
        items = [{"path": p} for p in arguments["paths"]]
        hint_compat = True

    if not items or not isinstance(items, list):
        return ("Ошибка: ожидается {\"files\": [{\"path\": \"...\"}, ...]} "
                "с workspace_root. Пример: {\"files\": [{\"path\": \"README.md\"}], "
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
        try:
            # [v1.2 fix-10] конверсии внутри try — один битый элемент
            # не роняет батч
            offset = max(0, int(item.get("offset", 0) or 0))
            length = min(int(item.get("length", 0) or 0), BUDGET - used) if item.get("length") else 0
        except (TypeError, ValueError) as e:
            results.append({"index": i, "path": str(path), "status": f"error: bad offset/length: {e}"})
            report.append({"index": i, "path": str(path), "status": "error"})
            continue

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

TOOLS_MAP = {
    "read_file": tool_read_file,
    "read_many": tool_read_many,
    # [v1.1] write_file СНЯТ: запись только через мост (gateway 2PC + human gate).
    # Прямые клиенты читают; для записи подключаются к мосту.
}

TOOLS_SCHEMAS = [
    {
        "name": "read_file",
        "description": "Reads a file from disk (server is READ-ONLY; file writes go through the UnlockBridge bridge with human approval). For files >2MiB use offset/length (bytes). Auto-detects encoding (UTF-8, UTF-16, cp1251).",
        "annotations": {"readOnlyHint": True},
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "offset": {"type": "integer", "description": "Byte offset for partial reads"},
                "length": {"type": "integer", "description": "Bytes to read"},
            },
            "required": ["path"],
        },
    },
    {
        "name": "read_many",
        "description": "Batch-read up to 10 files (READ-ONLY server; writes go through the bridge with human approval). Format: {\"files\": [{\"path\": \"...\"}]} with workspace_root for relative paths. Total budget 1 MiB; each path ACL-checked individually.",
        "annotations": {"readOnlyHint": True},
        "inputSchema": {
            "type": "object",
            "properties": {
                "files": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "path": {"type": "string"},
                            "offset": {"type": "integer"},
                            "length": {"type": "integer"},
                        },
                        "required": ["path"],
                    },
                    "minItems": 1,
                    "maxItems": 10,
                },
                "workspace_root": {"type": "string", "description": "Base for relative paths, e.g. D:\\UnlockBridge"},
            },
            "required": ["files"],
        },
    },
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
    print(f"UnlockBridge file server (READ-ONLY): http://{HOST}:{PORT}/sse")
    print(f"Auth: {'ON (Bearer)' if REQUIRE_TOKEN else 'OFF'}")
    if ALLOWED_ORIGINS:
        print(f"CORS origins: {ALLOWED_ORIGINS}")
    else:
        print("⚠ CORS: whitelist empty — browser cross-origin BLOCKED (fail-closed)")
    if HOST != "127.0.0.1" and not REQUIRE_TOKEN:
        # [v1.2 fix-11] LAN-биндинг без токена = чтение файлов всей сетью
        print("⛔ WARNING: bind на LAN без токена — read_allowed доступен всей сети")
    print(f"ACL: {CONFIG_PATH} (edit paths before first real use!)")
    print("Writes: NOT served here — go through the UnlockBridge bridge (human gate).")
    uvicorn.run(app, host=HOST, port=PORT, timeout_graceful_shutdown=5)