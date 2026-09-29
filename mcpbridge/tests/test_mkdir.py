# test_mkdir.py — [v1.5.3 (б)] mkdir через 2PC: STRICT-1, конфликт, recovery,
# бюджет. Все кейсы через gateway-контракт (как m1b), без host-подпроцесса.
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mcpbridge"))

from src.gateway import GwError


def call(gw, tool, args):
    return gw.call(task_id="task-1", call_id="c", tool=tool, args=args)


# 1) happy path: prepare → awaiting → commit → каталог существует, пуст
def test_mkdir_happy(env, ws):
    gw, store, _ = env
    r = call(gw, "mkdir", {"ws": "project", "path": "logs"})
    assert r["model"]["status"] == "awaiting_user_confirmation"
    c = r["control"]
    assert c["kind"] == "mkdir" and c["created_dirs"] == ["logs"]
    r2 = gw.control_commit(c["tx_id"], c["token"])
    assert r2["status"] == "committed"
    assert (ws / "logs").is_dir()
    assert list((ws / "logs").iterdir()) == []      # пустой — легитимно (B3)

# 2) STRICT: два уровня за раз → INVALID_ARGUMENT с подсказкой родителя
def test_mkdir_strict_one_level(env):
    gw, _, _ = env
    with pytest.raises(GwError) as e:
        call(gw, "mkdir", {"ws": "project", "path": "a/b"})
    assert e.value.code == "INVALID_ARGUMENT"
    assert "a" in e.value.message          # подсказка «создай сначала a»

# 3) существующий путь → INVALID_ARGUMENT
def test_mkdir_exists(env, ws):
    gw, _, _ = env
    (ws / "logs").mkdir()
    with pytest.raises(GwError) as e:
        call(gw, "mkdir", {"ws": "project", "path": "logs"})
    assert e.value.code == "INVALID_ARGUMENT"

# 4) конфликт: объект появился между prepare и commit
def test_mkdir_conflict_after_prepare(env, ws):
    gw, store, _ = env
    r = call(gw, "mkdir", {"ws": "project", "path": "data"})
    c = r["control"]
    (ws / "data").mkdir()                  # внешний процесс создал раньше
    r2 = gw.control_commit(c["tx_id"], c["token"])
    assert r2["status"] == "conflict"

# 5) crash после mkdir до finish → повторный commit = conflict (не recovery:
#    отличить наш от внешнего нельзя; владелец разрешает глазами)
def test_mkdir_crash_before_finish_conflict(env, ws):
    gw, store, _ = env
    r = call(gw, "mkdir", {"ws": "project", "path": "logs"})
    c = r["control"]
    (ws / "logs").mkdir()                  # симуляция: mkdir прошёл, finish — нет
    r2 = gw.control_commit(c["tx_id"], c["token"])
    assert r2["status"] == "conflict"
    assert (ws / "logs").is_dir()          # каталог-то на месте — владелец resolves

# 6) конфликт-файл: на месте цели появился ФАЙЛ → conflict (не recovery)
def test_mkdir_conflict_file_in_way(env, ws):
    gw, store, _ = env
    r = call(gw, "mkdir", {"ws": "project", "path": "data"})
    c = r["control"]
    (ws / "data").write_bytes(b"f")        # файл, не каталог
    r2 = gw.control_commit(c["tx_id"], c["token"])
    assert r2["status"] == "conflict"

# 7) бюджет: max_dirs исчерпан → POLICY_DENIED на prepare
def test_mkdir_budget_dirs(env, ws):
    gw, store, _ = env
    gw.policy.budgets = {"max_commits": 50, "max_files": 50,
                         "max_bytes": 1 << 20, "max_dirs": 2}
    r1 = call(gw, "mkdir", {"ws": "project", "path": "d1"})
    gw.control_commit(r1["control"]["tx_id"], r1["control"]["token"])
    r2 = call(gw, "mkdir", {"ws": "project", "path": "d2"})
    gw.control_commit(r2["control"]["tx_id"], r2["control"]["token"])
    with pytest.raises(GwError) as e:
        call(gw, "mkdir", {"ws": "project", "path": "d3"})
    assert e.value.code == "POLICY_DENIED"

# 8) mkdir-path вне workspace → POLICY_DENIED (resolve)
def test_mkdir_traversal_rejected(env):
    # traversal режется на синтаксисе (INVALID_ARGUMENT), не на политике:
    # ".." — ошибка входа недоверенной стороны, до resolve не доходит
    gw, _, _ = env
    with pytest.raises(GwError) as e:
        call(gw, "mkdir", {"ws": "project", "path": "../outside"})
    assert e.value.code == "INVALID_ARGUMENT"
    assert ".." in e.value.message