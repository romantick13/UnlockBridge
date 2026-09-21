# src/mcp_client.py — SSE-клиент для внешнего MCP-сервера (Legacy HTTP+SSE).
# SSE-поток читается в фоне, вызовы синхронные через queue.
# Один экземпляр на host-процесс. Вызовы последовательные (не параллельные).
#
# Config-Map (стыковка с ContextBridge):
#  - Authorization: Bearer на ВСЕХ запросах, только если токен задан
#    (сервер с REQUIRE_TOKEN=OFF принимает и без — не шлём пустой заголовок)
#  - таймауты — параметром timeouts из bridge_config.json (mcp_timeouts):
#    единая точка настройки вместо констант в коде
#  - 401 → понятная ошибка про токен (ротация: удалить файл, рестарт сервера,
#    рестарт моста — мост читает токен один раз при старте)
import json
import queue as queue_mod
import threading
import time

import requests


class MCPClient:
    def __init__(self, base_url: str, token: str, on_error=None,
                 timeouts: dict | None = None):
        # если URL кончается на /sse — отрезаем (клиент добавит сам)
        base_url = base_url.rstrip("/")
        if base_url.endswith("/sse"):
            base_url = base_url[:-4]
        self.base_url = base_url
        self.token = token
        t = {"connect_s": 15, "sse_read_s": 300,
             "post_connect_s": 10, "post_read_s": 150, "call_s": 150}
        t.update(timeouts or {})
        self._t = t
        self._endpoint = None
        self._responses = queue_mod.Queue()
        self._sse = None
        self._thread = None
        self._stop = threading.Event()
        self._req_id = 0
        self._tools = []
        self.server_info = {}
        self.server_version = None
        self._on_error = on_error

    def _headers(self):
        h = {"Accept": "text/event-stream"}
        if self.token:                      # пустой токен → шлем без Authorization
            h["Authorization"] = f"Bearer {self.token}"
        return h

    def _next_id(self):
        self._req_id += 1
        return self._req_id

    def _reader(self):
        """Фоновый поток: читает SSE, endpoint → атрибут, message → queue."""
        event = None
        try:
            for line in self._sse.iter_lines():
                if self._stop.is_set():
                    break
                if not line:
                    event = None
                    continue
                text = line.decode("utf-8", errors="replace")
                if text.startswith("event:"):
                    event = text.split(":", 1)[1].strip()
                elif text.startswith("data:"):
                    data = text.split(":", 1)[1].strip()
                    ev = event or "message"   # SSE-спека: data без event = message
                    if ev == "endpoint":
                        self._endpoint = data
                        self._responses.put(("endpoint", data))
                    elif ev == "message":
                        try:
                            self._responses.put(("response", json.loads(data)))
                        except json.JSONDecodeError:
                            pass
        except Exception as e:
            if self._on_error:
                try:
                    self._on_error(f"SSE reader died: {e!r}")
                except Exception:
                    pass
        finally:
            self._stop.set()

    def is_dead(self):
        """Reader умер (сервер упал / сеть порвалась) → клиент не отвечает."""
        return self._stop.is_set()

    def connect(self, timeout=None):
        """SSE → endpoint → initialize → tools/list.
        Read timeout SSE = sse_read_s (300с по умолчанию): сервер пингует
        каждые 30с, короткий read timeout убивал reader между пингами."""
        timeout = timeout or self._t["connect_s"]
        resp = requests.get(
            f"{self.base_url}/sse", stream=True,
            headers=self._headers(),
            timeout=(timeout, self._t["sse_read_s"]))
        if resp.status_code == 401:
            raise RuntimeError(
                "MCP auth failed: HTTP 401 на /sse — REQUIRE_TOKEN=ON, а токен "
                "не прочитан/ротирован. Проверь mcp_token_file, при ротации "
                "перезапусти мост (токен читается один раз при старте)")
        if resp.status_code != 200:
            raise RuntimeError(f"MCP /sse HTTP {resp.status_code}")
        self._sse = resp
        self._thread = threading.Thread(target=self._reader, daemon=True)
        self._thread.start()

        try:
            kind, _ = self._responses.get(timeout=timeout)
        except queue_mod.Empty:
            raise RuntimeError(
                "MCP: endpoint event не пришёл — сервер жив, но SSE молчит")
        if kind != "endpoint":
            raise RuntimeError("MCP: expected endpoint event")

        resp = self._call("initialize", {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "MCPBridge", "version": "1.3"},
        }, timeout=timeout)
        if "error" in resp:
            raise RuntimeError(f"MCP initialize failed: {resp['error']}")
        self.server_info = resp.get("result", {}).get("serverInfo") or {}
        self.server_version = self.server_info.get("version")

        resp = self._call("tools/list", timeout=timeout)
        self._tools = resp.get("result", {}).get("tools", [])
        return self._tools

    def _post(self, body):
        """POST JSON-RPC. Ответы приходят через SSE, статус — только валидность."""
        url = f"{self.base_url}{self._endpoint}"
        headers = {"Content-Type": "application/json"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        r = requests.post(url, json=body, headers=headers,
                          timeout=(self._t["post_connect_s"],
                                   self._t["post_read_s"]))
        if r.status_code == 401:
            raise RuntimeError(
                "MCP auth failed: HTTP 401 на POST — токен ротирован? "
                "Удали .bridge_token, рестарт сервера, рестарт моста")
        if not (200 <= r.status_code < 300):     # 200 у ContextBridge, 202 у канона
            raise RuntimeError(f"MCP POST HTTP {r.status_code}")

    def _call(self, method, params=None, timeout=None):
        timeout = timeout or self._t["call_s"]
        req_id = self._next_id()
        body = {"jsonrpc": "2.0", "id": req_id, "method": method}
        if params:
            body["params"] = params
        self._post(body)

        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                kind, resp = self._responses.get(
                    timeout=max(0.1, deadline - time.time()))
                if kind == "response" and resp.get("id") == req_id:
                    return resp
            except queue_mod.Empty:
                continue
        raise TimeoutError(f"MCP: no response for {method} in {timeout}s")

    @property
    def tools(self):
        return self._tools

    def tool_names(self):
        return [t.get("name", "") for t in self._tools]

    def call_tool(self, name, arguments, timeout=None):
        resp = self._call("tools/call",
                          {"name": name, "arguments": arguments}, timeout)
        result = resp.get("result", {})
        if result.get("isError"):
            texts = [c.get("text", "") for c in result.get("content", [])]
            raise RuntimeError("; ".join(filter(None, texts)) or "tool error")
        texts = [c.get("text", "") for c in result.get("content", [])]
        return "\n".join(filter(None, texts))

    def close(self):
        self._stop.set()
        if self._sse:
            try:
                self._sse.close()
            except Exception:
                pass