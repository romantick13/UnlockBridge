# src/host.py — native host: расширение ↔ gateway + MCP-прокси.
# Файловые операции → gateway (наша безопасность, 2PC, diff, confirm).
# Инструменты ContextBridge (ctx_*) → чистое прокси на MCP-сервер.
# ГЛАВНОЕ ПРАВИЛО: stdout принадлежит протоколу. Ни одного print.
#
# Стыковка с ContextBridge:
#  - ROUTING: gateway-TOOLSET проверяется ПЕРВЫМ — политика моста всегда
#    выигрывает (анти-перехват). MCP_EXCLUDED пуст: имена сервера разведены
#    префиксом ctx_, коллизий с gateway нет
#  - MCP подключается В ФОНЕ с ретраями: старт host не блокируется,
#    «сервер не запущен» = waiting-статус в popup + retry каждые 15с
#  - токен из mcp_token_file (приоритет над mcp_token). Config-Map: файл
#    пишет СЕРВЕР; отсутствие — легитимно (REQUIRE_TOKEN=OFF / окно ротации)
#    → warning + работа без auth, НЕ падение. Формат: одна строка 64 hex
#  - версия сервера из serverInfo логируется при коннекте
#  - таймауты MCP — из bridge_config.json (mcp_timeouts)
#  - db_path / относительный mcp_token_file резолвятся от ROOT моста
#    (независимо от CWD и расположения конфига)
#  - cleanup: expired-tx старше суток удаляются фоновым потоком (5 мин)
import json
import os
import re
import sys
import threading
import time
import traceback
from pathlib import Path

from .audit import Audit
from .backend import LocalFSBackend
from .gateway import Gateway, GwError
from .policy import Policy
from .protocol import ProtocolError, read_msg, send_msg
from .schema import TOOLSET, DEFAULT_TTL
from .store import TxStore

ROOT = Path(__file__).resolve().parent.parent    # D:\MCPBridge — без опоры на CWD

MCP_EXCLUDED = set()   # имена разведены префиксом ctx_ — коллизий с TOOLSET нет
MCP_RETRY_S = 15       # период повторных попыток подключения
MCP_WATCHDOG_S = 5     # период проверки живости SSE-reader'а
MCP_CLEANUP_S = 300    # период фонового cleanup'а expired-tx
TX_MAX_AGE_S = 86400.0 # expired-tx старше суток — из базы
MCP_TOKEN_RE = re.compile(r"^[0-9a-fA-F]{64}$")   # Config-Map: token_hex(32)
MCP_EXPECTED_TOOLS = {   # Config-Map: контракт с ContextBridge v1.4
    "ctx_search_context", "ctx_read_file", "ctx_write_file",
    "ctx_summarize_with_local", "ctx_list_skills", "ctx_get_skill",
}

class Host:
    def __init__(self, config: dict, config_dir: Path):
        ws = {k: self._p(ROOT, v)              # workspaces: ROOT, не CWD
              for k, v in config["workspaces"].items()}
        db = self._p(ROOT, config.get("db_path", "bridge.db"))
        store = TxStore(db, exclusive=True)    # singleton: второй host → отказ
        self.store = store                     # для cleanup-потока
        policy = Policy(ws, budgets=config.get("budgets"),
                        allow_auto_approve=config.get("allow_auto_approve", True))
        self.gw = Gateway(policy, LocalFSBackend(), store, Audit(store),
                          ttl=config.get("ttl", DEFAULT_TTL))
        for name, p in getattr(self.gw.policy, "missing_roots", []):
            self._dbg(f"WARNING: workspace '{name}': корень не существует ({p})"
                      " — тула вернут not found; создастся при первой записи")
        self.debug_path = db.parent / "host_debug.log"
        self.db_path = db          # путь к базе — для cleanup-потока
        self._dbg(f"config: workspaces={ws} db={db}"
                  f" (from {os.environ.get('MCPBRIDGE_CONFIG', ROOT / 'bridge_config.json')})")

        # --- MCP-сервер (опционально): подключение в фоне ---
        self.mcp = None
        self._mcp_names = set()
        self.mcp_url = config.get("mcp_url")
        self.mcp_token = self._read_mcp_token(config, config_dir)
        self.mcp_timeouts = dict(config.get("mcp_timeouts") or {})
        self._mcp_status = ("off", "")          # off | waiting | connected
        self._mcp_health = "unknown"    # ok | degraded
        self._mcp_missing = set()
        self._mcp_stop = threading.Event()
        if self.mcp_url:
            self._mcp_status = ("waiting", "starting")
            self._dbg(f"MCP: сервер не подключён — retry каждые {MCP_RETRY_S}с"
                      " (запусти ContextBridge!)")
            self._connect_mcp_async()

        # --- фоновый cleanup expired-tx (не зависит от MCP) ---
        self._start_cleanup()

    @staticmethod
    def _p(base: Path, p: str) -> Path:
        q = Path(p)
        return q if q.is_absolute() else (base / q)

    def _read_mcp_token(self, config: dict, config_dir: Path) -> str:
        """Config-Map .bridge_token: файл пишет СЕРВЕР, мост читает при старте.
        Приоритет: mcp_token_file > mcp_token. Отсутствие файла — легитимно
        (REQUIRE_TOKEN=OFF / окно ротации): warning + работа без auth."""
        tf = config.get("mcp_token_file")
        if not tf:
            return config.get("mcp_token", "")
        p = Path(tf)
        if not p.is_absolute():
            p = ROOT / p                       # от ROOT моста, не от CWD
        try:
            token = p.read_text(encoding="utf-8").strip()
        except FileNotFoundError:
            self._dbg(f"MCP token file не найден: {p} — сервер REQUIRE_TOKEN=OFF?"
                      " Подключаюсь без auth; при 401 запусти сервер"
                      " (он создаст файл) и перезапусти мост")
            return ""
        except OSError as e:
            self._dbg(f"MCP token file не читается: {p} ({e}) — без auth")
            return ""
        if not token:
            self._dbg(f"MCP token file ПУСТ: {p} — подключаюсь без auth")
            return ""
        if not MCP_TOKEN_RE.match(token):
            # контракт карты: одна строка, 64 hex. Не молча: warning и вперёд
            self._dbg(f"MCP token: неожиданный формат ({len(token)} симв.)"
                      f" в {p} — использую как есть")
        return token

    def _connect_mcp_async(self):
        """Фоновый воркер: коннект с ретраями + watchdog reader'а.
        Старт host не блокируется: gateway работает сразу, MCP доедет сам."""
        try:
            from .mcp_client import MCPClient   # лениво: нет requests → без MCP
        except Exception as e:
            self._dbg(f"MCP client import failed: {e} — работаем без MCP")
            self._mcp_status = ("off", "import failed")
            return

        def worker():
            while not self._mcp_stop.is_set():
                client = None
                try:
                    client = MCPClient(
                        self.mcp_url, self.mcp_token,
                        on_error=lambda m: self.debug(f"MCP: {m}"),
                        timeouts=self.mcp_timeouts)
                    client.connect()
                    self.mcp = client
                    self._mcp_names = {n for n in client.tool_names()
                                       if n and n not in MCP_EXCLUDED}
                    missing = MCP_EXPECTED_TOOLS - self._mcp_names
                    self._mcp_health = "degraded" if missing else "ok"
                    self._mcp_missing = missing
                    if missing:
                        self._dbg(f"MCP HEALTH: нет ожидаемых тулов: "
                                  f"{sorted(missing)} — сервер обновлялся?")
                    ver = client.server_version or "?"
                    self._mcp_status = ("connected", ver)
                    self._dbg(f"MCP connected: {self.mcp_url} · server v{ver}"
                              f" · proxied tools: {sorted(self._mcp_names)}")
                    # watchdog: reader умер (сервер упал) → пересоздать
                    while (not self._mcp_stop.is_set()
                           and not client.is_dead()):
                        self._mcp_stop.wait(MCP_WATCHDOG_S)
                    if client.is_dead() and not self._mcp_stop.is_set():
                        self._dbg("MCP: SSE reader умер — reconnect")
                except Exception as e:
                    if not self._mcp_stop.is_set():
                        self._dbg(f"MCP connect failed: {e} — "
                                  f"retry in {MCP_RETRY_S}с")
                finally:
                    self.mcp = None
                    self._mcp_names = set()
                    if not self._mcp_stop.is_set():
                        self._mcp_status = ("waiting", "reconnecting")
                if not self._mcp_stop.is_set():
                    self._mcp_stop.wait(MCP_RETRY_S)

        threading.Thread(target=worker, daemon=True,
                         name="mcp-connect").start()

    def _start_cleanup(self):
        def loop():
            while True:
                time.sleep(MCP_CLEANUP_S)
                self._store_cleanup()
        threading.Thread(target=loop, daemon=True,
                         name="tx-cleanup").start()

    def _store_cleanup(self, max_age_s: float = TX_MAX_AGE_S) -> None:
        """Expired-tx старше суток — из базы. Короткоживущее СОБСТВЕННОЕ
        соединение: sqlite3 запрещает шарить объекты между потоками
        (check_same_thread), и отдельное соединение — правильный паттерн
        для фонового тикера, а не шаринг главного."""
        try:
            import sqlite3
            con = sqlite3.connect(str(self.db_path), timeout=10)
            try:
                con.execute("PRAGMA busy_timeout=10000")
                con.execute(
                    "DELETE FROM tx WHERE status='expired' AND expires_at < ?",
                    (time.time() - max_age_s,))
                con.commit()
            finally:
                con.close()
        except Exception as e:
            self._dbg(f"cleanup failed: {e}")

    def debug(self, msg: str) -> None:
        try:
            with open(self.debug_path, "a", encoding="utf-8") as f:
                f.write(f"{time.time():.3f} {msg}\n")
        except OSError:
            pass

    def _dbg(self, msg: str) -> None:
        self.debug(msg)

    def handle(self, msg) -> dict:
        t = msg.get("type")
        if t == "hello":
            # объединённый список: gateway + MCP (без дубликатов)
            tools = list(TOOLSET)
            if self.mcp:
                for n in sorted(self._mcp_names):
                    if n not in tools:
                        tools.append(n)
            mcp_ver = self.mcp.server_version if self.mcp else None
            return {"type": "hello", "version": "1.3", "tools": tools,
                    "workspaces": list(self.gw.policy.roots),
                    "mcp": bool(self.mcp),
                    "mcp_status": self._mcp_status[0],
                    "mcp_version": mcp_ver,
                    "mcp_health": self._mcp_health,
                    "mcp_missing": sorted(self._mcp_missing),
                    "limits": {"max_result_bytes": 524288,
                               "read_limit_max": 2000}}
        if t == "ping":
            return {"type": "pong"}
        if t == "call":
            missing = [k for k in ("task_id", "call_id", "tool") if k not in msg]
            if missing:
                return {"type": "result", "call_id": msg.get("call_id"),
                        "ok": False, "error": {
                            "code": "INVALID_ARGUMENT",
                            "message": f"missing: {missing}", "retryable": True}}
            tool = msg["tool"]
            args = msg.get("args", {})

            # --- Gateway ПЕРВЫМ: политика моста всегда выигрывает ---
            if tool in TOOLSET:
                try:
                    data = self.gw.call(task_id=msg["task_id"],
                                        call_id=msg["call_id"],
                                        tool=tool, args=args)
                    return {"type": "result", "call_id": msg["call_id"],
                            "ok": True, "data": data}
                except GwError as e:
                    return {"type": "result", "call_id": msg["call_id"],
                            "ok": False,
                            "error": {"code": e.code, "message": e.message,
                                      "retryable": e.retryable}}

            # --- MCP-инструменты сервера (ctx_*): чистое прокси ---
            if self.mcp and tool in self._mcp_names:
                return self._call_mcp(msg, tool, args)

            # --- Диагностика: сервер ещё не поднялся? ---
            if self.mcp_url and self.mcp is None:
                return {"type": "result", "call_id": msg["call_id"],
                        "ok": False,
                        "error": {"code": "MCP_UNAVAILABLE",
                                  "message": "MCP server not connected "
                                             "(waiting) — retry later",
                                  "retryable": True}}

            return {"type": "result", "call_id": msg["call_id"],
                    "ok": False,
                    "error": {"code": "INVALID_ARGUMENT",
                              "message": f"unknown tool {tool!r}",
                              "retryable": True}}
        if t == "control":
            op = msg.get("op")
            try:
                if op == "commit":
                    data = self.gw.control_commit(msg["tx_id"], msg["token"])
                elif op == "reject":
                    data = self.gw.control_reject(msg["tx_id"], msg["token"])
                elif op == "tx_status":
                    data = self.gw.tx_status(msg["tx_id"])
                elif op == "pending":
                    data = {"txs": self.gw.pending(msg["task_id"])}
                else:
                    raise GwError("INVALID_ARGUMENT", f"unknown op {op!r}", False)
            except GwError as e:
                return {"type": "control_result", "op": op, "ok": False,
                        "error": {"code": e.code, "message": e.message,
                                  "retryable": e.retryable}}
            except KeyError as e:
                return {"type": "control_result", "op": op, "ok": False,
                        "error": {"code": "INVALID_ARGUMENT",
                                  "message": f"missing field {e}",
                                  "retryable": False}}
            return {"type": "control_result", "op": op, "ok": True, "data": data}
        return {"type": "error", "error": {
            "code": "INVALID_ARGUMENT", "message": f"unknown type {t!r}",
            "retryable": False}}

    def _call_mcp(self, msg, tool, args):
        """Прокси-вызов на MCP-сервер. Результат — данные, не инструкция."""
        call_id = msg["call_id"]
        self.debug(f"mcp_call call_id={call_id} tool={tool} args_keys={list(args)}")
        try:
            text = self.mcp.call_tool(tool, args)
            return {"type": "result", "call_id": call_id, "ok": True,
                    "data": {"status": "ok", "kind": "untrusted-data",
                             "tool": tool, "content": text}}
        except TimeoutError as e:
            return {"type": "result", "call_id": call_id, "ok": False,
                    "error": {"code": "MCP_TIMEOUT",
                              "message": f"MCP server: {e}", "retryable": True}}
        except RuntimeError as e:
            return {"type": "result", "call_id": call_id, "ok": False,
                    "error": {"code": "MCP_TOOL_ERROR",
                              "message": str(e), "retryable": True}}
        except Exception as e:
            return {"type": "result", "call_id": call_id, "ok": False,
                    "error": {"code": "MCP_TRANSPORT_ERROR",
                              "message": f"MCP server unavailable: {e}",
                              "retryable": False}}

    def run(self) -> int:
        while True:
            try:
                msg = read_msg()
            except ProtocolError as e:
                self.debug(f"protocol error: {e}")
                return 1
            if msg is None:                    # EOF: Firefox закрыл порт
                return 0
            try:
                resp = self.handle(msg)
            except Exception:
                self.debug("handler crash:\n" + traceback.format_exc())
                resp = {"type": "result", "call_id": msg.get("call_id"),
                        "ok": False,
                        "error": {"code": "INTERNAL_ERROR",
                                  "message": "handler crash — see host_debug.log",
                                  "retryable": False}}
            try:
                send_msg(resp)
            except ProtocolError as e:
                self.debug(f"oversize: {e}")
                send_msg({"type": "error", "error": {
                    "code": "PAYLOAD_TOO_LARGE",
                    "message": "result exceeded native messaging limit",
                    "retryable": True}})


def load_config():
    path = Path(os.environ.get("MCPBRIDGE_CONFIG", ROOT / "bridge_config.json"))
    return json.loads(path.read_text(encoding="utf-8")), path.parent


def _set_binary_mode() -> None:
    try:
        import msvcrt
        msvcrt.setmode(sys.stdout.fileno(), os.O_BINARY)
        msvcrt.setmode(sys.stdin.fileno(), os.O_BINARY)
    except ImportError:
        pass


def run() -> None:
    _set_binary_mode()
    try:
        config, config_dir = load_config()
        host = Host(config, config_dir)
    except Exception:
        try:
            with open(ROOT / "host_debug.log", "a", encoding="utf-8") as f:
                f.write(traceback.format_exc() + "\n")
        except OSError:
            pass
        send_msg({"type": "error", "error": {
            "code": "CONFIG_ERROR",
            "message": "bridge_config.json invalid — see host_debug.log",
            "retryable": False}})
        sys.exit(1)
    host.debug(f"host started pid={os.getpid()} argv={sys.argv[1:]}")
    sys.exit(host.run())