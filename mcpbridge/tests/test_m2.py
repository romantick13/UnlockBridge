# tests/test_m2.py — приёмка M2: native host через stdin/stdout, без Firefox
import io
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from src.protocol import MAX_OUT, ProtocolError, read_msg, send_msg

ROOT = Path(__file__).resolve().parent.parent
HOST_MAIN = ROOT / "host_main.py"


def make_config(tmp_path):
    proj = tmp_path / "project"
    proj.mkdir(exist_ok=True)
    (proj / "seed.txt").write_bytes(b"seed\n")       # цель для manual-записей
    cfg = {"workspaces": {"project": str(proj)},
           "db_path": str(tmp_path / "bridge.db"), "ttl": 600}
    p = tmp_path / "config.json"
    p.write_text(json.dumps(cfg), encoding="utf-8")
    return str(p)


def spawn(tmp_path):
    env = {**os.environ, "MCPBRIDGE_CONFIG": make_config(tmp_path)}
    return subprocess.Popen(
        [sys.executable, str(HOST_MAIN)],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, env=env)


def talk(proc, obj):
    send_msg(obj, proc.stdin)
    resp = read_msg(proc.stdout)
    if resp is None:
        err = proc.stderr.read().decode("utf-8", "replace")
        raise AssertionError(f"host закрыл stdout: rc={proc.poll()} stderr={err}")
    return resp


def shutdown(proc):
    proc.stdin.close()
    rc = proc.wait(timeout=10)
    err = proc.stderr.read().decode("utf-8", "replace")
    return rc, err


def test_framing_roundtrip():
    buf = io.BytesIO()
    send_msg({"a": "привет", "b": [1, 2]}, buf)
    buf.seek(0)
    assert read_msg(buf) == {"a": "привет", "b": [1, 2]}


def test_send_msg_oversize_guard():
    buf = io.BytesIO()
    with pytest.raises(ProtocolError):
        send_msg({"x": "y" * (MAX_OUT + 10)}, buf)


def test_hello_tools_list(tmp_path):
    proc = spawn(tmp_path)
    resp = talk(proc, {"type": "hello"})

    # контракт hello: тип, версия ветки 1.x, обязательные поля
    assert resp["type"] == "hello"
    assert resp["version"].startswith("1.")
    assert isinstance(resp["tools"], list)
    assert isinstance(resp["workspaces"], list)

    # без MCP-сервера в тестовом окружении: ровно gateway-TOOLSET
    assert set(resp["tools"]) == {"list_dir", "read_file", "stat",
                                  "search", "write_file"}
    assert resp["workspaces"] == ["project"]

    # stdout чист — ни одного лишнего байта (жесткий контракт протокола)
    rc, err = shutdown(proc)
    assert rc == 0 and err == ""

def test_write_commit_via_host(tmp_path):
    proc = spawn(tmp_path)
    r = talk(proc, {"type": "call", "task_id": "t", "call_id": "c1",
                    "tool": "write_file",
                    "args": {"ws": "project", "path": "seed.txt",
                             "content": "hello\n"}})
    assert r["ok"] is True
    assert r["data"]["model"]["status"] == "awaiting_user_confirmation"
    c = r["data"]["control"]
    r2 = talk(proc, {"type": "control", "op": "commit",
                     "tx_id": c["tx_id"], "token": c["token"]})
    assert r2["ok"] is True and r2["data"]["status"] == "committed"
    assert (tmp_path / "project" / "seed.txt").read_bytes() == b"hello\n"
    rc, _ = shutdown(proc)
    assert rc == 0


def test_policy_error_via_host(tmp_path):
    proc = spawn(tmp_path)
    r = talk(proc, {"type": "call", "task_id": "t", "call_id": "c1",
                    "tool": "write_file",
                    "args": {"ws": "project", "path": "../escape.txt",
                             "content": "x"}})
    assert r["ok"] is False
    assert r["error"]["code"] == "INVALID_ARGUMENT"
    shutdown(proc)


def test_state_survives_host_restart(tmp_path):
    # reconnect-сценарий: порт закрылся, host перезапущен — состояние в SQLite
    proc = spawn(tmp_path)
    r = talk(proc, {"type": "call", "task_id": "t", "call_id": "c1",
                    "tool": "write_file",
                    "args": {"ws": "project", "path": "seed.txt",
                             "content": "data\n"}})
    c = r["data"]["control"]
    assert shutdown(proc)[0] == 0               # "Firefox закрыл порт"

    proc2 = spawn(tmp_path)                     # тот же config → та же база
    st = talk(proc2, {"type": "control", "op": "tx_status",
                      "tx_id": c["tx_id"]})
    assert st["ok"] is True and st["data"]["status"] == "prepared"
    r2 = talk(proc2, {"type": "control", "op": "commit",
                      "tx_id": c["tx_id"], "token": c["token"]})
    assert r2["data"]["status"] == "committed"
    assert (tmp_path / "project" / "seed.txt").read_bytes() == b"data\n"
    shutdown(proc2)