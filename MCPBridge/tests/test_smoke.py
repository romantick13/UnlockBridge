# tests/test_mcp_smoke.py — смоук против ЖИВОГО ContextBridge.
# Запуск: .venv\Scripts\python tests\test_mcp_smoke.py
# (НЕ pytest — pytest этот файл пропускает: требует запущенный сервер)
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.mcp_client import MCPClient

TOKEN_FILE = r"D:\ContextBridge\config\.bridge_token"
BASE = "http://127.0.0.1:8765"

CTX_TOOLS = {"ctx_search_context", "ctx_read_file", "ctx_write_file",
             "ctx_summarize_with_local", "ctx_list_skills", "ctx_get_skill"}


def main():
    token = Path(TOKEN_FILE).read_text(encoding="utf-8").strip()

    # --- server_off проверяется руками: останови сервер, запусти скрипт —
    #     connect() должен дать ПОНЯТНУЮ ошибку (не queue.Empty без текста) ---
    print("--- server_on: connect")
    c = MCPClient(BASE, token)
    tools = c.connect()
    print(f"OK: server v{c.server_version}, tools: {sorted(c.tool_names())}")

    # --- list_tools: 6 схем, все с ctx_ префиксом ---
    names = set(c.tool_names())
    missing = CTX_TOOLS - names
    assert not missing, f"нет ожидаемых ctx_*: {missing}"
    legacy = names - CTX_TOOLS
    print(f"OK: все 6 ctx_* на месте"
          + (f" · legacy-алиасы видны: {sorted(legacy)}" if legacy else ""))

    # --- call: ctx_search_context ---
    out = c.call_tool("ctx_search_context",
                      {"query": "LeftJoin", "framework": "dotnet10"})
    assert "LeftJoin" in out, "в ответе нет 'LeftJoin'"
    print("OK: ctx_search_context вернул", len(out), "символов")

    # --- legacy-алиас: старое имя должно работать (Cherry-совместимость) ---
    out2 = c.call_tool("search_context",
                       {"query": "LeftJoin", "framework": "dotnet10"})
    assert "LeftJoin" in out2
    print("OK: legacy-алиас search_context работает")

    # --- limit-кламп сервера не падает (maximum: 20 в schema) ---
    out3 = c.call_tool("ctx_search_context",
                       {"query": "class", "framework": "dotnet10", "limit": 999})
    print("OK: limit=999 прошёл без ошибки (сервер клампит)")

    c.close()
    print("--- ALL SMOKE OK")


if __name__ == "__main__":
    main()