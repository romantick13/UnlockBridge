import os
import json
import uuid
import secrets
import warnings
import asyncio
import requests
import time
import sys
import threading
import tempfile

warnings.filterwarnings("ignore")

import yaml
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from sse_starlette.sse import EventSourceResponse
from qdrant_client import QdrantClient
from qdrant_client.models import Filter, FieldCondition, MatchValue

# --- НАСТРОЙКИ ---
CONFIG_PATH   = r"D:\ContextBridge\config\acl.yaml"
TOKEN_PATH    = r"D:\ContextBridge\config\.bridge_token"
ORIGINS_PATH  = r"D:\ContextBridge\config\bridge_origins.json"  # белый список origins моста
QDRANT_URL    = "http://localhost:6333"
COLLECTION_NAME = "context_bridge"
LM_BASE_URL   = "http://localhost:1234/v1"
LM_TIMEOUT    = 150
SKILLS_DIR    = r"D:\ContextBridge\skills"
MAX_READ_SIZE = 2 * 1024 * 1024  # 2 MiB

# --- АУТЕНТИФИКАЦИЯ ---
# По умолчанию OFF (localhost-клиенты работают как раньше).
# Включение: set MCP_REQUIRE_TOKEN=1 — для моста и внешних клиентов.
REQUIRE_TOKEN = os.environ.get("MCP_REQUIRE_TOKEN", "").lower() in ("1", "true", "yes")

# Белый список origins, с которых мосту разрешено стучаться (CORS).
# Формат файла: JSON-массив, например:
# ["https://mymcpbridge.example.com", "http://localhost:5173"]

def _load_allowed_origins() -> list[str]:
    if not os.path.exists(ORIGINS_PATH):
        return []
    try:
        with open(ORIGINS_PATH, encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, list):
            print(f"⚠ {ORIGINS_PATH}: ожидается JSON-массив, получено "
                  f"{type(data).__name__} — CORS-фильтр отключён")
            return []
        bad = [x for x in data if not isinstance(x, str)]
        if bad:
            print(f"⚠ {ORIGINS_PATH}: нестроковые элементы отброшены: {bad}")
            data = [x for x in data if isinstance(x, str)]
        return data
    except json.JSONDecodeError as e:
        print(f"⚠ {ORIGINS_PATH}: невалидный JSON ({e}) — CORS-фильтр отключён")
        return []

ALLOWED_ORIGINS = _load_allowed_origins()

def _load_or_create_token() -> str:
    if os.path.exists(TOKEN_PATH):
        with open(TOKEN_PATH, "r") as f:
            return f.read().strip()
    token = secrets.token_hex(32)   # 256 бит — запас на годы
    os.makedirs(os.path.dirname(TOKEN_PATH), exist_ok=True)
    with open(TOKEN_PATH, "w") as f:
        f.write(token)
    return token

API_TOKEN = _load_or_create_token()

app = FastAPI()

# --- CORS: только для origins из белого списка, если он задан ---
# Если список пуст — ведём себя как раньше (allow all), но печатаем предупреждение.
_allowed = ALLOWED_ORIGINS or ["*"]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_allowed,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-ContextBridge-Client"],
)

# Хранилище активных сессий: session_id -> asyncio.Queue
sessions: dict[str, asyncio.Queue] = {}

qdrant = QdrantClient(url=QDRANT_URL)

# --- ПРЕДЗАГРУЗКА JINA (как было) ---
stop_anim = threading.Event()

def animate_loading():
    bar_length = 30
    while not stop_anim.is_set():
        for i in range(bar_length + 1):
            if stop_anim.is_set(): return
            bar = '█' * i + '░' * (bar_length - i)
            sys.stdout.write(f'\r⏳ Загрузка Jina в RAM: |{bar}|')
            sys.stdout.flush()
            time.sleep(0.05)
        for i in range(bar_length, -1, -1):
            if stop_anim.is_set(): return
            bar = '█' * i + '░' * (bar_length - i)
            sys.stdout.write(f'\r⏳ Загрузка Jina в RAM: |{bar}|')
            sys.stdout.flush()
            time.sleep(0.05)

print("⏳ Инициализация модели Jina (1 GB)...")
t = threading.Thread(target=animate_loading, daemon=True)
t.start()

try:
    from llama_index.embeddings.fastembed import FastEmbedEmbedding
    embed_model = FastEmbedEmbedding(
        model_name="jinaai/jina-embeddings-v2-base-code",
        cache_dir=r"D:\ContextBridge\models\fastembed",
    )
finally:
    stop_anim.set()
    time.sleep(0.1)

sys.stdout.write('\r✅ Модель Jina загружена.\n')
sys.stdout.flush()

# --- БЕЗОПАСНОСТЬ (ACL) ---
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

# --- ЛОКАЛЬНАЯ МОДЕЛЬ ---
SUMMARIZE_SYSTEM = (
    "Ты технический ассистент. Тебе дают фрагменты документации и changelog'ов. "
    "Сожми их, оставив ТОЛЬКО фактические изменения: новые API, методы, классы, "
    "breaking changes, изменения поведения, короткие примеры кода. "
    "Убери повторы, маркетинг и воду. Ответ — компактный Markdown-список."
)

def _lm_model() -> str:
    try:
        r = requests.get(f"{LM_BASE_URL}/models", timeout=5)
        data = r.json().get("data", [])
        return data[0]["id"] if data else "local-model"
    except Exception:
        return "local-model"

def lm_chat(system: str, user: str, max_tokens: int = 1024) -> str:
    payload = {
        "model": _lm_model(),
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "max_tokens": max_tokens,
        "temperature": 0.2,
        "stream": False,
    }
    try:
        r = requests.post(f"{LM_BASE_URL}/chat/completions", json=payload, timeout=LM_TIMEOUT)
        r.raise_for_status()
        return r.json()["choices"][0]["message"]["content"].strip()
    except requests.exceptions.ConnectionError:
        raise RuntimeError("LM Studio недоступен — запусти Local Server")
    except requests.exceptions.Timeout:
        raise RuntimeError(f"LM Studio не ответил за {LM_TIMEOUT}с")
    except Exception as e:
        raise RuntimeError(f"Ошибка LM Studio: {e}")

# --- ИНСТРУМЕНТЫ ---
def _extract_payload_text(payload: dict) -> str:
    if payload.get("text"):
        return payload["text"]
    nc = payload.get("_node_content")
    if nc:
        try:
            return json.loads(nc).get("text", "")
        except Exception:
            return ""
    return ""

def tool_search_context(arguments: dict) -> str:
    query = arguments.get("query", "")
    framework = arguments.get("framework")
    try:
        limit = min(int(arguments.get("limit") or 5), 20)
    except (TypeError, ValueError):
        limit = 5
    use_summary = bool(arguments.get("use_local_summary", False))

    query_vector = embed_model.get_text_embedding(query)

    def do_search(flt):
        return qdrant.query_points(
            collection_name=COLLECTION_NAME,
            query=query_vector,
            query_filter=flt,
            limit=limit,
        ).points

    note = ""
    if framework:
        flt = Filter(must=[FieldCondition(key="framework", match=MatchValue(value=framework))])
        points = do_search(flt)
        if not points:
            points = do_search(None)
            note = f"⚠️ По framework='{framework}' ничего нет, вот общие результаты:\n\n"
    else:
        points = do_search(None)

    if not points:
        return "Информация не найдена. Проверь ingest: http://localhost:6333/dashboard"

    out, chunks, sources = [], [], []
    for p in points:
        payload = p.payload or {}
        fw = payload.get("framework", "?")
        text = _extract_payload_text(payload)
        out.append(f"--- [{fw}] ---\n{text}\n")
        chunks.append(text)
        src = payload.get("file_name") or "?"
        if src not in sources:
            sources.append(src)
    raw_result = note + "\n".join(out)

    if not use_summary:
        return raw_result

    try:
        summary = lm_chat(
            SUMMARIZE_SYSTEM,
            f"Запрос: {query}\n\nФрагменты документации:\n\n" + "\n\n".join(chunks),
        )
        return (f"СВОДКА по запросу '{query}' (сжато локальной моделью по {len(chunks)} чанкам):\n\n"
                f"{summary}\n\n(Источники: {', '.join(sources)})")
    except RuntimeError as e:
        return raw_result + f"\n\n⚠️ Локальная суммаризация недоступна ({e}) — возвращаю сырые чанки."

def _read_text_smart(path: str) -> tuple[str, str]:
    with open(path, 'rb') as f:
        raw = f.read()
    if raw.startswith(b'\xef\xbb\xbf'):
        return raw.decode('utf-8-sig'), 'utf-8-sig'
    if raw.startswith(b'\xff\xfe') or raw.startswith(b'\xfe\xff'):
        return raw.decode('utf-16'), 'utf-16'
    for enc in ('utf-8', 'cp1251'):
        try:
            return raw.decode(enc), enc
        except UnicodeDecodeError:
            continue
    return raw.decode('utf-8', errors='replace'), 'utf-8 (частично)'

def tool_read_file(arguments: dict) -> str:
    path = arguments.get("path", "")
    offset = max(0, int(arguments.get("offset", 0) or 0))   # NEW: чтение частями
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
        # НЕ декодируем текст если просили сырой кусок (offset задан — байтовый режим)
        if offset > 0 or length > 0:
            return raw.decode('utf-8', errors='replace')
        text, enc = _read_text_smart_bytes(raw)
        return text
    except Exception as e:
        return f"Ошибка: {e}"

def tool_ctx_read_many(arguments: dict) -> str:
    """Батчевое чтение: до 10 файлов за вызов, суммарно ≤1 MiB контента.

    Принимает ДВЕ формы аргументов:
      1) {"files": [{"path": "...", "offset"?: 0, "length"?: 0}, ...]}   — контракт
      2) {"paths": ["a.md", "b.md"]}                                     — упрощённая (частая ошибка моделей)
    Относительные пути разрешаются от workspace_root (если передан) или от D:\\MCPBridge.
    """
    BUDGET = 1 * 1024 * 1024  # 1 MiB суммарного контента
    DEFAULT_BASE = r"D:\Projects\MyTestApp"    # база относительных путей по умолчанию

    # --- Нормализация аргументов: принимаем обе формы ---
    hint_compat = False
    items = arguments.get("files")
    if not items and isinstance(arguments.get("paths"), list):
        items = [{"path": p} for p in arguments["paths"]]
        hint_compat = True

    if not items or not isinstance(items, list):
        return ("Ошибка: ожидается {\"files\": [{\"path\": \"...\"}, ...]}. "
                "НЕ передавай {\"paths\": [...]} — эта форма больше не поддерживается. "
                "Пример: {\"files\": [{\"path\": \"Services/MarkdownStructuringService.cs\"}, "
                "{\"path\": \"TODO.md\"}], \"workspace_root\": \"D:\\\\MCPBridge\"}")

    if len(items) > 10:
        return f"Ошибка: максимум 10 файлов за вызов (пришло {len(items)})"

    # --- База для относительных путей ---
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

        # Нормализация пути: относительный → от base, слэши → виндовые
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
                results.append({"index": i, "path": path,
                                "status": "skipped: budget exhausted"})
                report.append({"index": i, "path": path, "status": "budget_skip",
                               "file_size": fsize})
                continue

            with open(path, 'rb') as f:
                f.seek(offset)
                raw = f.read(want)

            text = raw.decode('utf-8', errors='replace')
            used += len(raw)
            truncated = (offset + len(raw)) < fsize
            results.append({"index": i, "path": path, "content": text})
            report.append({"index": i, "path": path, "status": "ok",
                           "bytes_read": len(raw), "file_size": fsize,
                           "truncated": truncated})
        except FileNotFoundError:
            results.append({"index": i, "path": path, "status": "not_found"})
            report.append({"index": i, "path": path, "status": "not_found"})
        except PermissionError:
            results.append({"index": i, "path": path, "status": "permission_denied"})
            report.append({"index": i, "path": path, "status": "permission_denied"})
        except Exception as e:
            results.append({"index": i, "path": path, "status": f"error: {e}"})
            report.append({"index": i, "path": path, "status": f"error: {e}"})

    # --- Ответ: контент + сводка ---
    parts = []
    for r, c in zip(report, results):
        content = c.get("content")
        if content is not None:
            parts.append(f"=== ФАЙЛ {r['index'] + 1}: {c['path']} [{r['status']}] ===\n{content}")

    summary = {"files": [{k: v for k, v in r.items()} for r in report],
               "budget_used_bytes": used, "budget_total_bytes": BUDGET}
    parts.append("=== СВОДКА ===\n" + json.dumps(summary, ensure_ascii=False, indent=1))

    return note + "\n\n".join(parts)

def _read_text_smart_bytes(raw: bytes) -> tuple[str, str]:
    if raw.startswith(b'\xef\xbb\xbf'):
        return raw.decode('utf-8-sig'), 'utf-8-sig'
    if raw.startswith(b'\xff\xfe') or raw.startswith(b'\xfe\xff'):
        return raw.decode('utf-16'), 'utf-16'
    for enc in ('utf-8', 'cp1251'):
        try:
            return raw.decode(enc), enc
        except UnicodeDecodeError:
            continue
    return raw.decode('utf-8', errors='replace'), 'utf-8 (частично)'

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
        fd, tmp = tempfile.mkstemp(dir=d or ".", prefix=".ctx-tmp-")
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

def tool_summarize_with_local(arguments: dict) -> str:
    text = arguments.get("text", "").strip()
    if not text:
        return "Пустой текст."
    if len(text) > 24000:
        text = text[:24000] + "\n...(текст обрезан)"
    return lm_chat(SUMMARIZE_SYSTEM, text, max_tokens=1024)

# --- СКИЛЛЫ ---
def _skill_candidates() -> list[str]:
    out = []
    for root, _, files in os.walk(SKILLS_DIR):
        for fn in files:
            if fn.lower().endswith((".md", ".markdown", ".txt")):
                out.append(os.path.relpath(os.path.join(root, fn), SKILLS_DIR))
    return sorted(out)

def _safe_skill_path(rel: str) -> str:
    base = os.path.realpath(SKILLS_DIR)
    p = os.path.realpath(os.path.join(base, rel))
    if p != base and not p.startswith(base + os.sep):
        raise RuntimeError("Путь вне папки скиллов запрещён.")
    return p

def tool_list_skills(arguments: dict) -> str:
    cands = _skill_candidates()
    if not cands:
        return "Скиллы не найдены. Запусти fetch_docs.py."
    out = []
    for rel in cands:
        try:
            with open(_safe_skill_path(rel), encoding="utf-8", errors="replace") as f:
                head = [l.strip(' #-') for l in f.read().splitlines() if l.strip()][:2]
        except Exception:
            head = []
        out.append(f"- {rel}" + (f"\n    {head[0][:120]}" if head else ""))
    return ("Доступные скиллы (официальные инструкции). "
            "Перед генерацией контента вызови get_skill с его именем:\n"
            + "\n".join(out))

def tool_get_skill(arguments: dict) -> str:
    name = (arguments.get("name") or "").strip().lower().replace("\\", "/")
    if not name:
        return "Укажи name. Список: вызови list_skills."
    cands = _skill_candidates()
    match = None
    for rel in cands:
        if rel.lower().replace("\\", "/") == name:
            match = rel; break
    if not match:
        for rel in cands:
            if os.path.splitext(os.path.basename(rel))[0].lower() == name:
                match = rel; break
    if not match:
        sub = [r for r in cands if name in r.lower()]
        if sub:
            sub.sort(key=lambda r: (0 if r.lower().endswith("skill.md") else 1,
                                    r.count(os.sep), r))
            match = sub[0]
    if not match:
        return f"Скилл '{name}' не найден. Доступны:\n" + "\n".join(cands)
    with open(_safe_skill_path(match), encoding="utf-8", errors="replace") as f:
        return f"=== СКИЛЛ: {match} ===\nСледуй этим инструкциям при генерации.\n\n" + f.read()

TOOLS_MAP = {
    # --- целевые имена (v1.4) ---
    "ctx_read_many": tool_ctx_read_many,  
    "ctx_search_context": tool_search_context,
    "ctx_read_file": tool_read_file,
    "ctx_write_file": tool_write_file,
    "ctx_summarize_with_local": tool_summarize_with_local,
    "ctx_list_skills": tool_list_skills,
    "ctx_get_skill": tool_get_skill,
    # --- legacy-алиасы для Cherry-чатов до переименования истории ---
    # убрать после недели без старых имён в логах tools/call
    "search_context": tool_search_context,
    "read_file": tool_read_file,
    "write_file": tool_write_file,
    "summarize_with_local": tool_summarize_with_local,
    "list_skills": tool_list_skills,
    "get_skill": tool_get_skill,
}

TOOLS_SCHEMAS = [
    {"name": "ctx_read_many", "description": "Батчевое чтение до 10 файлов одним вызовом (большие файлы: графы, диффы, логи). Формат аргументов: {\"files\": [{\"path\": \"...\"}, ...]}. НЕ передавай {\"paths\": [...]}. Относительные пути разрешаются от workspace_root. Бюджет контента — 1 MiB (превышение = budget_skip). Каждый путь проверяется по ACL. Ответ: содержимое файлов + сводка.", "inputSchema": {"type": "object", "properties": {"files": {"type": "array", "items": {"type": "object", "properties": {"path": {"type": "string"}, "offset": {"type": "integer"}, "length": {"type": "integer"}}, "required": ["path"]}, "minItems": 1, "maxItems": 10}, "workspace_root": {"type": "string", "description": "База для относительных путей, напр. D:\\MCPBridge"}}, "required": ["files"]}},
    {"name": "ctx_search_context", "description": "Ищет актуальные diffs в локальной базе (dotnet10, avalonia12). limit до 20. use_local_summary=true — сжать результаты локальной моделью.", "inputSchema": {"type": "object", "properties": {"query": {"type": "string"}, "framework": {"type": "string"}, "limit": {"type": "integer", "minimum": 1, "maximum": 20}, "use_local_summary": {"type": "boolean"}}, "required": ["query"]}},
    {"name": "ctx_read_file", "description": "Читает файл с диска. Для файлов >2MiB используй offset/length (в байтах) и читай частями.", "inputSchema": {"type": "object", "properties": {"path": {"type": "string"}, "offset": {"type": "integer", "description": "Смещение в байтах, для частичного чтения"}, "length": {"type": "integer", "description": "Сколько байт прочитать"}}, "required": ["path"]}},
    {"name": "ctx_write_file", "description": "Пишет файл на диск (атомарно).", "inputSchema": {"type": "object", "properties": {"path": {"type": "string"}, "content": {"type": "string"}}, "required": ["path", "content"]}},
    {"name": "ctx_summarize_with_local", "description": "Сжимает длинный текст через локальную модель (LM Studio).", "inputSchema": {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}},
    {"name": "ctx_list_skills", "description": "Список доступных скиллов (официальных инструкций). Вызывай перед генерацией контента по этим темам.", "inputSchema": {"type": "object", "properties": {}}},
    {"name": "ctx_get_skill", "description": "Возвращает ПОЛНЫЙ текст скилла. Получив текст, СТРОГО следуй ему при генерации.", "inputSchema": {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]}}
]

# --- АУТЕНТИФИКАЦИЯ: вспомогательная функция ---
def _check_auth(request: Request) -> bool:
    """True, если запрос авторизован. Когда REQUIRE_TOKEN=0 — всегда True (режим совместимости)."""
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
	    "serverInfo": {"name": "ContextBridge", "version": "1.4"}   # 1.4 = ctx_* имена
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
                    "content": [{"type": "text", "text": f"Ошибка: {e}"}],
                    "isError": True,
                }
        else:
            response["error"] = {"code": -32601, "message": f"Инструмент {tool_name} не найден"}
    else:
        response["error"] = {"code": -32601, "message": "Метод не найден"}

    if queue:
        await queue.put(response)
    return {"status": "ok"}


@app.get("/health")
async def health(request: Request):
    # Публичная лампочка без утечки деталей
    if not _check_auth(request):
        return {"status": "ok", "auth": "required"}
    return {"status": "ok", "auth": "open" if not REQUIRE_TOKEN else "token",
            "active_sessions": len(sessions)}


if __name__ == "__main__":
    import uvicorn
    print(f"ContextBridge MCP: http://127.0.0.1:8765/sse")
    print(f"Auth: {'ON (Bearer)' if REQUIRE_TOKEN else 'OFF'}")
    if ALLOWED_ORIGINS:
        print(f"CORS origins: {ALLOWED_ORIGINS}")
    else:
        print("⚠ CORS: не ограничен (bridge_origins.json пуст или отсутствует)")
    if REQUIRE_TOKEN:
        print(f"Token: см. {TOKEN_PATH} (в консоль не печатаю)")
    uvicorn.run(app, host="127.0.0.1", port=8765)