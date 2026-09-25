# test_router_guard.py — инвариант «все записи файлов через gateway».
# 7 кейсов по мотивам штурма (Qwen-набор, dev-упрощение). Без реальной ФС.
#
# ВАЖНО (честно): кейсы guard-логики проверяют РЕФЕРЕНС-копию гварда из
# этого файла. Интеграционную проверку реального host._guard_tool делаем
# следом (см. test_host_guard_integration — включается, когда дифф
# применён в src/host.py). Локальная копия синхронизирована с host.py
# вручную; рассинхрон ловится интеграционным тестом.
import re
from pathlib import Path

import pytest

# --- референс-копия гварда (синхронна с host.py) ---
TOOL_CHARSET_RE = re.compile(r"^[a-z0-9_]{1,64}$")
WRITE_HINT_RE = re.compile(r"(?:^|_)(?:write|put|set|create|append|delete|"
                           r"remove|move|rename|copy|truncate|replace|save|"
                           r"update|patch|edit|mkdir|unlink|exec|run|sync|"
                           r"upload|commit|apply|mutate)(?:$|_)")

def guard(t):
    name = t.get("name") or ""
    if not isinstance(name, str) or not TOOL_CHARSET_RE.fullmatch(name):
        return None
    ann = t.get("annotations") or {}
    if ann.get("readOnlyHint") is not True:
        return None
    if WRITE_HINT_RE.search(name):
        return None
    return name

# --- кейсы гвард-логики ---

def test_collision_write_file_not_proxied():
    assert guard({"name": "write_file"}) is None

def test_regression_if_order():
    # даже с readOnlyHint имя из TOOLSET-семантики отсекается write-hint'ом
    assert guard({"name": "write_file", "annotations": {"readOnlyHint": True}}) is None

def test_write_hint_names_denied():
    for n in ("save_file", "patch_content", "apply_diff", "set_mode"):
        assert guard({"name": n, "annotations": {"readOnlyHint": True}}) is None

def test_unicode_and_dirty_names_denied():
    for n in ("Write_file", "write_file ", "write_file\x00",
              "write\uFF3Ffile", "x" * 100):
        assert guard({"name": n}) is None

def test_read_only_tools_pass():
    assert guard({"name": "read_file", "annotations": {"readOnlyHint": True}}) == "read_file"
    assert guard({"name": "get_time", "annotations": {"readOnlyHint": True}}) == "get_time"

def test_missing_hint_denied():
    # unknown-эффект не проксируется (default deny)
    assert guard({"name": "frobnicate"}) is None

# --- интеграционный кейс: сам server.py ---

def test_server_schema_read_only():
    # server.py живёт в корне репо; путь резолвим от тест-файла,
    # чтобы не зависеть от cwd (грабля №14)
    repo_root = Path(__file__).resolve().parents[2]
    src = (repo_root / "server.py").read_text(encoding="utf-8")

    # write-тул снесён: ни определения, ни регистрации в TOOLS_MAP
    assert "def tool_write_file" not in src
    assert '"write_file": tool_write_file' not in src

    # read-only-аннотации на всех тулах (для routing-гварда моста)
    assert src.count('"readOnlyHint": True') >= 2