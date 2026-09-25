# src/host.py — native host: расширение ↔ gateway + MCP-прокси.
# Файловые операции → gateway (наша безопасность, 2PC, diff, confirm).
# Инструменты сервера → прокси на MCP-сервер.
# ГЛАВНОЕ ПРАВИЛО: stdout принадлежит протоколу. Ни одного print.
#
# v1.4.10 [rev-Kimi-7, fixes 1-8 из ревью фаз A+B]:
#  - fix-3/4: лимиты через _lim()-clamp: битое значение → дефолт, выход за
#    границы → clamp. retry_s=0 был busy-spin, -1 — вечный сон, 'много' —
#    смерть хоста на старте.
#  - fix-5: THIRD CHECK — манифест хранится (_mcp_manifest), на каждом
#    вызове перепроверяется readOnlyHint из НЕГО (не доверяем кэшу);
#    mcp_expected_tools из конфига стал настоящим whitelist'ом (&=).
#  - fix-6: WRITE_HINT_RE расширен (reset/store/add/insert/upsert/merge/
#    touch/chmod/chown/link/symlink/clear/drop/wipe/init/grant/deploy/
#    publish/install) — FN-классы из ревью. FP (run_log и т.п.) приняты:
#    свой сервер.
#  - fix-7: КОНТРАКТ ГЕЙТА — allow_auto_approve дефолт FALSE (был True —
#    прямое противоречие «write = всегда human gate»). true в конфиге →
#    WARNING в лог.
#  - fix-8: _guard_tool не падает на недикте манифеста.
# v1.4.9 [phase-A2+B]: routing guard (charset/hint/write-hint, коннект+вызов),
#   config-лимиты секции "mcp" (конфиг первоочерёдн, дефолты из кода).
# v1.4.2 [LOG]: трейс S4→S7, пути через _pp(), честная строка MCP-worker'а,
#   лог EOF, threading.excepthook, argv одной строкой.
#
# Стыковка: MCP в фоне с ретраями; токен из файла (приоритет) > inline;
# таймауты из mcp_timeouts; cleanup expired-tx по cleanup_s.
import json
import os
import re
import sys
import threading
import time
import traceback
from datetime import datetime
from pathlib import Path

from .audit import Audit
from .backend import LocalFSBackend
from .gateway import Gateway, GwError
from .policy import Policy
from .protocol import ProtocolError, read_msg, send_msg
from .schema import TOOLSET, DEFAULT_TTL
from .store import TxStore

ROOT = Path(__file__).resolve().parent.parent

# ==================== ROUTING GUARD ====================
# Каноничное имя: только a-z0-9_, 1..64 симв. Пробелы, null-байты, регистр,
# fullwidth-unicode, слишком длинное — не проксируем.
TOOL_CHARSET_RE = re.compile(r"^[a-z0-9_]{1,64}$")

# Write-подобные имена: запись определяется ДЕЙСТВИЕМ, не точным именем.
# [v1.4.10 fix-6] расширен по ревью: FN-классы reset_/store_/add_/insert_/
# upsert_/merge_/touch_/chmod_/link_/clear_/init_/grant_/deploy_ закрыты.
# Осознанные FP (run_log, current_run_stats) — свой сервер, приемлемо.
WRITE_HINT_RE = re.compile(
    r"(?:^|_)(?:write|put|set|create|append|delete|remove|move|rename|copy|"
    r"truncate|replace|save|update|patch|edit|mkdir|unlink|exec|run|sync|"
    r"upload|commit|apply|mutate|reset|store|add|insert|upsert|merge|touch|"
    r"chmod|chown|link|symlink|clear|drop|wipe|init|grant|deploy|publish|"
    r"install)(?:$|_)"
)

MCP_EXCLUDED = set()       # ручной override (ContextBridge-стыковка)
MCP_TOKEN_RE = re.compile(r"^[0-9a-fA-F]{64}$")
MCP_DEFAULT_EXPECTED_TOOLS = set()

# ==================== ЛИМИТЫ: дефолты в коде, конфиг ПЕРВООЧЕРЁДЕН ======
# bridge_config.json → "mcp": {"retry_s":15, "watchdog_s":5,
#                              "cleanup_s":300, "tx_max_age_s":86400.0}
# Нет ключа / битое значение / вне границ → clamp или дефолт (_lim).
DEF_MCP_RETRY_S = 15
DEF_MCP_WATCHDOG_S = 5
DEF_MCP_CLEANUP_S = 300
DEF_TX_MAX_AGE_S = 86400.0


def _ts() -> str:
    """Челочитаемый timestamp для host_debug.log."""
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]


def _pp(p) -> str:
    """Путь для ЛОГА: resolve() + forward slashes (display-only)."""
    try:
        return Path(p).resolve().as_posix()
    except Exception:
        return str(p)


def _jlen(obj) -> int:
    """Размер JSON-ответа в байтах (приближение фрейма native messaging)."""
    try:
        return len(json.dumps(obj, ensure_ascii=False).encode("utf-8"))
    except Exception:
        return -1


def _append_log(path: Path, msg: str) -> None:
    """Append в лог. Никогда не бросаем: лог не должен ронять host."""
    try:
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"{_ts()} {msg}\n")
    except OSError:
        pass


class Host:
    def __init__(self, config: dict, config_dir: Path):
        # 1. Пути до store: debug_path нужен любым _dbg().
        ws = {
            k: self._p(ROOT, v)
            for k, v in config["workspaces"].items()
        }
        db = self._p(ROOT, config.get("db_path", "bridge.db"))

        self.debug_path = db.parent / "host_debug.log"
        self.db_path = db

        # 2. Store (может писать lock/db).
        store = TxStore(db, exclusive=True)
        self.store = store

        # 3. Policy + Gateway. [v1.4.10 fix-7] КОНТРАКТ: write = всегда
        #    human gate, дефолт allow_auto_approve — False. true в конфиге —
        #    осознанное решение владельца, логируем WARNING.
        allow_auto = bool(config.get("allow_auto_approve", False))
        if allow_auto:
            self._dbg(
                "WARNING: allow_auto_approve=true — human gate частично"
                " отключён (авто-коммит мелких созданий)"
            )
        policy = Policy(
            ws,
            budgets=config.get("budgets"),
            allow_auto_approve=allow_auto,
        )
        self.gw = Gateway(
            policy,
            LocalFSBackend(),
            store,
            Audit(store),
            ttl=config.get("ttl", DEFAULT_TTL),
        )

        # 4. Теперь безопасно логировать.
        for name, p in getattr(self.gw.policy, "missing_roots", []):
            self._dbg(
                f"WARNING: workspace '{name}': корень не существует ({_pp(p)})"
                " — тула вернут not found; создастся при первой записи"
            )

        self._dbg(
            f"config: workspaces={ {k: _pp(v) for k, v in ws.items()} }"
            f" db={_pp(db)}"
            f" (from {_pp(os.environ.get('MCPBRIDGE_CONFIG', ROOT / 'bridge_config.json'))})"
        )

        # 5. ЛИМИТЫ: конфиг первоочерёдн, clamp+fallback [fix-3/4].
        mcp_cfg = config.get("mcp") or {}
        if not isinstance(mcp_cfg, dict):
            self._dbg("WARNING: config 'mcp' не dict — использую дефолты лимитов")
            mcp_cfg = {}

        self.mcp_retry_s = self._lim(mcp_cfg, "retry_s", DEF_MCP_RETRY_S, 1, 3600)
        self.mcp_watchdog_s = self._lim(mcp_cfg, "watchdog_s", DEF_MCP_WATCHDOG_S, 1, 600)
        self.mcp_cleanup_s = self._lim(mcp_cfg, "cleanup_s", DEF_MCP_CLEANUP_S, 5, 86400)
        self.tx_max_age_s = self._lim(
            mcp_cfg, "tx_max_age_s", DEF_TX_MAX_AGE_S, 60.0, 31536000.0, float
        )
        self._dbg(
            f"limits(mcp): retry_s={self.mcp_retry_s} watchdog_s={self.mcp_watchdog_s}"
            f" cleanup_s={self.mcp_cleanup_s} tx_max_age_s={self.tx_max_age_s}"
        )

        # 6. MCP-сервер (опционально): подключение в фоне.
        self.mcp = None
        self._mcp_names = set()
        self._mcp_manifest = {}      # [v1.4.10 fix-5] имя -> тул (для 3-й проверки)
        self.mcp_url = config.get("mcp_url")
        self.mcp_token = self._read_mcp_token(config, config_dir)
        self.mcp_timeouts = dict(config.get("mcp_timeouts") or {})

        expected_cfg = config.get("mcp_expected_tools")
        self._mcp_expected = (
            set(MCP_DEFAULT_EXPECTED_TOOLS)
            if expected_cfg is None
            else set(expected_cfg)
        )

        self._mcp_status = ("off", "")      # off | waiting | connected
        self._mcp_health = "unknown"        # ok | degraded
        self._mcp_missing = set()
        self._mcp_stop = threading.Event()

        if self.mcp_url:
            self._mcp_status = ("waiting", "starting")
            self._dbg(
                f"MCP worker: connecting to {self.mcp_url}"
                f" (retry every {self.mcp_retry_s}s until success)"
            )
            self._connect_mcp_async()

        # 7. Фоновый cleanup expired-tx (не зависит от MCP).
        self._start_cleanup()

    @staticmethod
    def _lim(cfg: dict, key: str, default, lo, hi, cast=int):
        """[v1.4.10 fix-3/4] Clamp-хелпер лимитов.
        Битое значение (не кастуется) → default; вне [lo, hi] → clamp.
        Гарантирует: 0/-1 не дают busy-spin/вечный сон, 'много' не роняет хост."""
        try:
            v = cast(cfg.get(key, default))
        except (TypeError, ValueError):
            return default
        return min(hi, max(lo, v))

    @staticmethod
    def _p(base: Path, p: str) -> Path:
        q = Path(p)
        return q if q.is_absolute() else (base / q)

    @staticmethod
    def _guard_tool(t) -> "str | None":
        """Каноничное имя для прокси или None (запрет).
        Правила (штурм, dev-масштаб):
          1. t — dict [fix-8: недикт → None, без AttributeError];
          2. имя — строка, канал [a-z0-9_]{1,64};
          3. readOnlyHint обязан быть True (unknown-эффект = deny);
          4. write-подобное имя — deny (эффект важнее имени).
        Полный NFKC-цирк — vault-grade, у нас свой сервер.
        """
        if not isinstance(t, dict):      # [v1.4.10 fix-8]
            return None
        name = t.get("name") or ""
        if not isinstance(name, str) or not TOOL_CHARSET_RE.fullmatch(name):
            return None
        ann = t.get("annotations") or {}
        if ann.get("readOnlyHint") is not True:
            return None
        if WRITE_HINT_RE.search(name):
            return None
        return name

    def _read_mcp_token(self, config: dict, config_dir: Path) -> str:
        """Config-Map .bridge_token: файл пишет СЕРВЕР, мост читает при старте.
        Приоритет: mcp_token_file > mcp_token. Отсутствие — легитимно."""
        tf = config.get("mcp_token_file")
        if not tf:
            return config.get("mcp_token", "")

        p = Path(tf)
        if not p.is_absolute():
            p = ROOT / p

        try:
            token = p.read_text(encoding="utf-8").strip()
        except FileNotFoundError:
            self._dbg(
                f"MCP token file не найден: {_pp(p)} — сервер REQUIRE_TOKEN=OFF? "
                "Подключаюсь без auth; при 401 запусти сервер "
                "(он создаст файл) и перезапусти мост"
            )
            return ""
        except OSError as e:
            self._dbg(f"MCP token file не читается: {_pp(p)} ({e}) — без auth")
            return ""

        if not token:
            self._dbg(f"MCP token file ПУСТ: {_pp(p)} — подключаюсь без auth")
            return ""

        if not MCP_TOKEN_RE.match(token):
            self._dbg(
                f"MCP token: неожиданный формат ({len(token)} симв.) "
                f"в {_pp(p)} — использую как есть"
            )

        self._dbg(f"MCP token loaded from file: {_pp(p)} (length={len(token)})")
        return token

    def _connect_mcp_async(self):
        """Фоновый воркер: коннект с ретраями + watchdog reader'а."""
        try:
            from .mcp_client import MCPClient
        except Exception as e:
            self._dbg(f"MCP client import failed: {e} — работаем без MCP")
            self._mcp_status = ("off", "import failed")
            return

        def worker():
            while not self._mcp_stop.is_set():
                client = None
                try:
                    client = MCPClient(
                        self.mcp_url,
                        self.mcp_token,
                        on_error=lambda m: self.debug(f"MCP: {m}"),
                        timeouts=self.mcp_timeouts,
                    )
                    client.connect()
                    self.mcp = client

                    # [v1.4.10 fix-5] Манифест хранится; гвард фильтрует;
                    # expected (если задан в конфиге) — жёсткий whitelist.
                    self._mcp_manifest = {
                        t["name"]: t
                        for t in client.tools
                        if isinstance(t, dict) and isinstance(t.get("name"), str)
                    }
                    self._mcp_names = {
                        n
                        for n in (
                            self._guard_tool(t) for t in self._mcp_manifest.values()
                        )
                        if n and n not in MCP_EXCLUDED
                    }
                    if self._mcp_expected:
                        self._mcp_names &= self._mcp_expected

                    missing = self._mcp_expected - self._mcp_names
                    self._mcp_health = "degraded" if missing else "ok"
                    self._mcp_missing = missing

                    if missing:
                        self._dbg(
                            f"MCP HEALTH: нет ожидаемых тулов: {sorted(missing)}"
                            " — сервер обновлялся или expected_tools неверны?"
                        )

                    ver = client.server_version or "?"
                    self._mcp_status = ("connected", ver)
                    self._dbg(
                        f"MCP connected: {self.mcp_url} · server v{ver} "
                        f"· proxied tools: {sorted(self._mcp_names)}"
                    )

                    # watchdog: reader умер (сервер упал) → пересоздать
                    while (
                        not self._mcp_stop.is_set()
                        and not client.is_dead()
                    ):
                        self._mcp_stop.wait(self.mcp_watchdog_s)

                    if client.is_dead() and not self._mcp_stop.is_set():
                        self._dbg("MCP: SSE reader умер — reconnect")

                except Exception as e:
                    if not self._mcp_stop.is_set():
                        self._dbg(
                            f"MCP connect failed: {e}"
                            f" — retry in {self.mcp_retry_s}с"
                        )
                finally:
                    self.mcp = None
                    self._mcp_names = set()
                    self._mcp_manifest = {}      # [v1.4.10 fix-5]
                    if not self._mcp_stop.is_set():
                        self._mcp_status = ("waiting", "reconnecting")

                if not self._mcp_stop.is_set():
                    self._mcp_stop.wait(self.mcp_retry_s)

        threading.Thread(
            target=worker,
            daemon=True,
            name="mcp-connect",
        ).start()

    def _start_cleanup(self):
        def loop():
            while True:
                time.sleep(self.mcp_cleanup_s)
                self._store_cleanup()

        threading.Thread(
            target=loop,
            daemon=True,
            name="tx-cleanup",
        ).start()

    def _store_cleanup(self) -> None:
        """Expired-tx старше tx_max_age_s — из базы (свое соединение:
        sqlite3 запрещает шарить объекты между потоками)."""
        try:
            import sqlite3
            con = sqlite3.connect(str(self.db_path), timeout=10)
            try:
                con.execute("PRAGMA busy_timeout=10000")
                con.execute(
                    "DELETE FROM tx WHERE status='expired' AND expires_at < ?",
                    (time.time() - self.tx_max_age_s,),
                )
                con.commit()
            finally:
                con.close()
        except Exception as e:
            self._dbg(f"cleanup failed: {e}")

    def debug(self, msg: str) -> None:
        _append_log(self.debug_path, msg)

    def _dbg(self, msg: str) -> None:
        self.debug(msg)

    # ==================== ПРОТОКОЛ ====================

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
            return {
                "type": "hello",
                "version": "1.5",
                "tools": tools,
                "workspaces": list(self.gw.policy.roots),
                # [v1.4.11] имя → абсолютный корень: скилл подставляет
                # ПУТЬ в %workspace_root_example%, не имя. Один источник
                # истины — bridge_config.json.
                "workspace_roots": {
                    k: _pp(v) for k, v in self.gw.policy.roots.items()
                },
                "mcp": bool(self.mcp),
                "mcp_status": self._mcp_status[0],
                "mcp_version": mcp_ver,
                "mcp_health": self._mcp_health,
                "mcp_missing": sorted(self._mcp_missing),
                "mcp_expected": sorted(self._mcp_expected),
                "limits": {
                    "max_result_bytes": 524288,
                    "read_limit_max": 2000,
                },
            }

        if t == "ping":
            return {"type": "pong"}

        if t == "call":
            missing = [k for k in ("task_id", "call_id", "tool") if k not in msg]
            if missing:
                return {
                    "type": "result",
                    "call_id": msg.get("call_id"),
                    "ok": False,
                    "error": {
                        "code": "INVALID_ARGUMENT",
                        "message": f"missing: {missing}",
                        "retryable": True,
                    },
                }

            tool = msg["tool"]
            args = msg.get("args", {})
            call_id = msg["call_id"]

            # --- Gateway ПЕРВЫМ: политика моста всегда выигрывает ---
            if tool in TOOLSET:
                self._dbg(f"[S5-route] call_id={call_id} route=gateway tool={tool}")
                t0 = time.perf_counter()
                try:
                    data = self.gw.call(
                        task_id=msg["task_id"],
                        call_id=call_id,
                        tool=tool,
                        args=args,
                    )
                    ms = int((time.perf_counter() - t0) * 1000)
                    self._dbg(
                        f"[S6-exec] call_id={call_id} route=gateway"
                        f" status=ok ms={ms} out={_jlen(data)}B"
                    )
                    return {
                        "type": "result",
                        "call_id": call_id,
                        "ok": True,
                        "data": data,
                    }
                except GwError as e:
                    ms = int((time.perf_counter() - t0) * 1000)
                    self._dbg(
                        f"[S6-exec] call_id={call_id} route=gateway"
                        f" status=error code={e.code} ms={ms}"
                    )
                    return {
                        "type": "result",
                        "call_id": call_id,
                        "ok": False,
                        "error": {
                            "code": e.code,
                            "message": e.message,
                            "retryable": e.retryable,
                        },
                    }

            # --- MCP: прокси с ТРЕТЬЕЙ проверкой по манифесту [fix-5] ---
            # Перепроверяем readOnlyHint из ХРАНИМОГО манифеста: не доверяем
            # ни кэшу имён, ни моменту коннекта.
            if self.mcp and tool in self._mcp_names:
                man = self._mcp_manifest.get(tool) or {}
                ann = man.get("annotations") or {}
                if (
                    ann.get("readOnlyHint") is not True
                    or not TOOL_CHARSET_RE.fullmatch(tool)
                    or WRITE_HINT_RE.search(tool)
                ):
                    self._dbg(
                        f"[S5-route] call_id={call_id} route=deny-guard tool={tool!r}"
                    )
                    return {
                        "type": "result",
                        "call_id": call_id,
                        "ok": False,
                        "error": {
                            "code": "POLICY_DENIED",
                            "message": "tool blocked by routing guard",
                            "retryable": False,
                        },
                    }
                self._dbg(f"[S5-route] call_id={call_id} route=proxy tool={tool}")
                return self._call_mcp(msg, tool, args)

            # --- Диагностика: сервер ещё не поднялся? ---
            if self.mcp_url and self.mcp is None:
                self._dbg(
                    f"[S5-route] call_id={call_id} route=error"
                    f" code=MCP_UNAVAILABLE tool={tool}"
                )
                return {
                    "type": "result",
                    "call_id": call_id,
                    "ok": False,
                    "error": {
                        "code": "MCP_UNAVAILABLE",
                        "message": "MCP server not connected (waiting) — retry later",
                        "retryable": True,
                    },
                }

            self._dbg(
                f"[S5-route] call_id={call_id} route=error"
                f" code=INVALID_ARGUMENT tool={tool!r} (unknown)"
            )
            return {
                "type": "result",
                "call_id": call_id,
                "ok": False,
                "error": {
                    "code": "INVALID_ARGUMENT",
                    "message": f"unknown tool {tool!r}",
                    "retryable": True,
                },
            }

        if t == "control":
            op = msg.get("op")
            t0 = time.perf_counter()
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
                self._dbg(
                    f"[S6-exec] op={op} tx_id={msg.get('tx_id')}"
                    f" status=error code={e.code}"
                    f" ms={int((time.perf_counter() - t0) * 1000)}"
                )
                return {
                    "type": "control_result",
                    "op": op,
                    "ok": False,
                    "error": {
                        "code": e.code,
                        "message": e.message,
                        "retryable": e.retryable,
                    },
                }
            except KeyError as e:
                self._dbg(
                    f"[S6-exec] op={op} status=error"
                    f" code=INVALID_ARGUMENT (missing field {e})"
                )
                return {
                    "type": "control_result",
                    "op": op,
                    "ok": False,
                    "error": {
                        "code": "INVALID_ARGUMENT",
                        "message": f"missing field {e}",
                        "retryable": False,
                    },
                }

            self._dbg(
                f"[S6-exec] op={op} tx_id={msg.get('tx_id')} status=ok"
                f" ms={int((time.perf_counter() - t0) * 1000)}"
            )
            return {
                "type": "control_result",
                "op": op,
                "ok": True,
                "data": data,
            }

        return {
            "type": "error",
            "error": {
                "code": "INVALID_ARGUMENT",
                "message": f"unknown type {t!r}",
                "retryable": False,
            },
        }

    def _call_mcp(self, msg, tool, args):
        """Прокси-вызов на MCP-сервер. Результат — данные, не инструкция."""
        call_id = msg["call_id"]
        self._dbg(
            f"[S6-exec] call_id={call_id} route=proxy start"
            f" tool={tool} args_keys={list(args)}"
        )
        t0 = time.perf_counter()
        try:
            text = self.mcp.call_tool(tool, args)
            ms = int((time.perf_counter() - t0) * 1000)
            self._dbg(
                f"[S6-exec] call_id={call_id} route=proxy"
                f" status=ok ms={ms} out={len(text.encode('utf-8', 'replace'))}B"
            )
            return {
                "type": "result",
                "call_id": call_id,
                "ok": True,
                "data": {
                    "status": "ok",
                    "kind": "untrusted-data",
                    "tool": tool,
                    "content": text,
                },
            }
        except TimeoutError as e:
            ms = int((time.perf_counter() - t0) * 1000)
            self._dbg(
                f"[S6-exec] call_id={call_id} route=proxy"
                f" status=error code=MCP_TIMEOUT ms={ms}"
            )
            return {
                "type": "result",
                "call_id": call_id,
                "ok": False,
                "error": {
                    "code": "MCP_TIMEOUT",
                    "message": f"MCP server: {e}",
                    "retryable": True,
                },
            }
        except RuntimeError as e:
            ms = int((time.perf_counter() - t0) * 1000)
            self._dbg(
                f"[S6-exec] call_id={call_id} route=proxy"
                f" status=error code=MCP_TOOL_ERROR ms={ms}"
            )
            return {
                "type": "result",
                "call_id": call_id,
                "ok": False,
                "error": {
                    "code": "MCP_TOOL_ERROR",
                    "message": str(e),
                    "retryable": True,
                },
            }
        except Exception as e:
            ms = int((time.perf_counter() - t0) * 1000)
            self._dbg(
                f"[S6-exec] call_id={call_id} route=proxy"
                f" status=error code=MCP_TRANSPORT_ERROR ms={ms}"
            )
            return {
                "type": "result",
                "call_id": call_id,
                "ok": False,
                "error": {
                    "code": "MCP_TRANSPORT_ERROR",
                    "message": f"MCP server unavailable: {e}",
                    "retryable": False,
                },
            }

    def run(self) -> int:
        # [v1.4.2] Тихие смерти потоков (mcp-connect, tx-cleanup) — в лог.
        def _thread_excepthook(a):
            _append_log(
                self.debug_path if hasattr(self, "debug_path") else ROOT / "host_debug.log",
                f"thread crash [{getattr(a.thread, 'name', '?')}]: "
                + "".join(traceback.format_exception(
                    a.exc_type, a.exc_value, a.exc_traceback)),
            )

        threading.excepthook = _thread_excepthook

        while True:
            try:
                msg = read_msg()
            except ProtocolError as e:
                self.debug(f"protocol error: {e}")
                return 1

            if msg is None:  # EOF: Firefox закрыл порт
                self.debug("stdin EOF — Firefox закрыл порт, host завершается")
                return 0

            mt = msg.get("type")
            # hello/ping НЕ логируем (шум каждые 10с), call/control — всегда.
            if mt in ("call", "control"):
                self._dbg(
                    f"[S4-recv] type={mt} call_id={msg.get('call_id')}"
                    + (f" tool={msg.get('tool')}" if mt == "call" else
                       f" op={msg.get('op')}" if mt == "control" else "")
                )

            try:
                resp = self.handle(msg)
            except Exception:
                self.debug("handler crash:\n" + traceback.format_exc())
                resp = {
                    "type": "result",
                    "call_id": msg.get("call_id"),
                    "ok": False,
                    "error": {
                        "code": "INTERNAL_ERROR",
                        "message": "handler crash — see host_debug.log",
                        "retryable": False,
                    },
                }

            try:
                send_msg(resp)
                self._dbg(
                    f"[S7-reply] type={resp.get('type')}"
                    f" call_id={resp.get('call_id')}"
                    f" ok={resp.get('ok', '-')}"
                    f" out≈{_jlen(resp) + 4}B"
                )
            except ProtocolError as e:
                self.debug(f"oversize: {e}")
                send_msg({
                    "type": "error",
                    "error": {
                        "code": "PAYLOAD_TOO_LARGE",
                        "message": "result exceeded native messaging limit",
                        "retryable": True,
                    },
                })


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
        _append_log(
            ROOT / "host_debug.log",
            "startup crash:\n" + traceback.format_exc(),
        )
        send_msg({
            "type": "error",
            "error": {
                "code": "CONFIG_ERROR",
                "message": "bridge_config.json invalid — see host_debug.log",
                "retryable": False,
            },
        })
        sys.exit(1)

    host.debug(
        f"host started pid={os.getpid()} argv=\"{' '.join(sys.argv[1:])}\""
    )
    sys.exit(host.run())