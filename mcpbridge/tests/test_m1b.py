# tests/test_m1b.py — приёмка blocking-фиксов: split model/control,
# auto-commit allowlist, budget pre-check/warning, search-политика,
# маппинг OSError, Windows-специфика
import os
import time

import pytest

import src.gateway as gwmod
from src.policy import Policy, PolicyDenied
from src.gateway import GwError
from src.store import TxStore

from tests.helpers import call, commit, prepare


def test_write_split_model_control(env, ws):
    gw, _, _ = env
    r = call(gw, "write_file",
             {"ws": "project", "path": "docs-note.md", "content": "# hi\n"})
    assert r["model"]["status"] == "committed"          # create .md ≤64 KiB → auto
    assert r["model"]["call_id"] == "c"
    assert "token" not in r["model"] and "tx_id" not in r["model"]
    assert r["control"]["token"] and r["control"]["tx_id"]
    assert (ws / "docs-note.md").read_bytes() == b"# hi\n"


def test_auto_create_allowlist_executables_need_confirmation(env, ws):
    gw, _, _ = env
    r = call(gw, "write_file",
             {"ws": "project", "path": "src/new.py", "content": "x = 1\n"})
    assert r["model"]["status"] == "awaiting_user_confirmation"
    assert r["control"]["auto_ok"] is False
    assert not (ws / "src" / "new.py").exists()         # до клика не пишем
    r2 = call(gw, "write_file",                          # без расширения — тоже
              {"ws": "project", "path": "Makefile", "content": "all:\n"})
    assert r2["model"]["status"] == "awaiting_user_confirmation"


def test_write_manual_awaiting(env, ws):
    gw, _, _ = env
    r = call(gw, "write_file",
             {"ws": "project", "path": "src/main.py", "content": "v2\n"})
    m = r["model"]
    assert m["status"] == "awaiting_user_confirmation"
    assert m["diff_summary"]["path"] == "src/main.py"
    assert m["diff_summary"]["kind"] == "overwrite"
    assert m["diff_summary"]["removed_lines"] >= 1
    assert "token" not in m


def test_auto_approve_boundary_64kib(env, ws):
    gw, _, _ = env
    r64 = call(gw, "write_file", {"ws": "project", "path": "a64.txt",
                                  "content": "x" * 65536})
    assert r64["model"]["status"] == "committed"        # ровно 64 KiB
    r65 = call(gw, "write_file", {"ws": "project", "path": "a65.txt",
                                  "content": "x" * 65537})
    assert r65["model"]["status"] == "awaiting_user_confirmation"


def test_empty_content_committed(env, ws):
    gw, _, _ = env
    r = call(gw, "write_file", {"ws": "project", "path": "e.txt", "content": ""})
    assert r["model"]["status"] == "committed"
    assert (ws / "e.txt").read_bytes() == b""


def test_budget_precheck_denies_prepare(env, ws):
    gw, _, _ = env
    gw.policy.budgets = {"max_commits": 50, "max_files": 50, "max_bytes": 10}
    r = call(gw, "write_file",
             {"ws": "project", "path": "b1.txt", "content": "x" * 10})
    assert r["model"]["status"] == "committed"          # 0+10 > 10 — нет, влез
    with pytest.raises(GwError) as ei:
        call(gw, "write_file", {"ws": "project", "path": "b2.txt", "content": "y"})
    assert ei.value.code == "POLICY_DENIED"             # bytes уже исчерпан


def test_budget_warning_flag_on_prepare(env, ws):
    gw, _, _ = env
    gw.policy.budgets = {"max_commits": 50, "max_files": 50, "max_bytes": 100}
    r = call(gw, "write_file", {"ws": "project", "path": "src/main.py",
                                "content": "x" * 150})
    assert r["model"]["status"] == "awaiting_user_confirmation"
    assert r["control"]["budget_warning"] is True       # 0+150 > 100
    assert r["control"].get("token") and r["control"].get("tx_id")


def test_payload_over_1mib_rejected(env, ws):
    gw, _, _ = env
    with pytest.raises(GwError) as ei:
        call(gw, "write_file", {"ws": "project", "path": "big.txt",
                                "content": "x" * ((1 << 20) + 1)})
    assert ei.value.code == "PAYLOAD_TOO_LARGE"


def test_read_binary_refused(env, ws):
    gw, _, _ = env
    (ws / "blob.bin").write_bytes(b"\x00\x01\x02PNG")
    with pytest.raises(GwError) as ei:
        call(gw, "read_file", {"ws": "project", "path": "blob.bin"})
    assert ei.value.code == "INVALID_ARGUMENT"


def test_read_directory_rejected(env, ws):
    gw, _, _ = env
    with pytest.raises(GwError) as ei:
        call(gw, "read_file", {"ws": "project", "path": "src"})
    assert ei.value.code == "INVALID_ARGUMENT"


def test_stat_binary_flag(env, ws):
    gw, _, _ = env
    (ws / "b.bin").write_bytes(b"\x00data")
    s = call(gw, "stat", {"ws": "project", "path": "b.bin"})
    assert s["binary"] is True
    t = call(gw, "stat", {"ws": "project", "path": "src/main.py"})
    assert t["binary"] is False


def test_read_truncated_last_line_no_phantom_newline(env, ws):
    gw, _, _ = env
    (ws / "long.txt").write_bytes(b"a" * 65537)         # без \n в конце
    r = call(gw, "read_file", {"ws": "project", "path": "long.txt"})
    assert r["content"].endswith("…[line truncated]")
    assert not r["content"].endswith("\n")


def test_read_truncated_mid_file_keeps_newline(env, ws):
    gw, _, _ = env
    (ws / "two.txt").write_bytes(b"a" * 65537 + b"\n" + b"second\n")
    r = call(gw, "read_file", {"ws": "project", "path": "two.txt"})
    first, second = r["content"].split("\n", 1)
    assert first.endswith("…[line truncated]")
    assert second == "second\n" or second.startswith("second")


def test_file_deleted_between_prepare_and_commit(env, ws):
    gw, _, _ = env
    r = prepare(gw, "src/main.py", "v2\n")
    (ws / "src" / "main.py").unlink()
    res = commit(gw, r)
    assert res["status"] == "conflict"                  # cur=None ≠ base


def test_commit_read_error_keeps_prepared(env, ws, monkeypatch):
    gw, store, _ = env
    r = prepare(gw, "src/main.py", "v2\n")

    def boom(p):
        raise PermissionError(5, "locked")
    monkeypatch.setattr(gw.backend, "read_bytes", boom)
    res = commit(gw, r)
    monkeypatch.undo()
    assert res["status"] == "filesystem_error" and res["retryable"] is True
    assert store.get(r["tx_id"])["status"] == "prepared"
    assert commit(gw, r)["status"] == "committed"


def test_commit_write_error_retryable(env, ws, monkeypatch):
    gw, store, _ = env
    r = prepare(gw, "src/main.py", "v2\n")

    def boom(target, data):
        raise PermissionError(5, "locked")
    monkeypatch.setattr(gwmod, "atomic_write", boom)
    res = commit(gw, r)
    monkeypatch.undo()
    assert res["status"] == "filesystem_error" and res["retryable"] is True
    assert store.get(r["tx_id"])["status"] == "prepared"
    assert (ws / "src" / "main.py").read_bytes() == b"print('hi')\n"
    assert commit(gw, r)["status"] == "committed"


def test_search_root_relative_paths(env, ws):
    gw, _, _ = env
    (ws / "src" / "util.py").write_bytes(b"def find_me():\n    pass\n")
    r = call(gw, "search", {"ws": "project", "path": ".", "pattern": "find_me"})
    assert any(m["path"] == "src/util.py" for m in r["matches"])
    r2 = call(gw, "search", {"ws": "project", "path": "src", "pattern": "find_me"})
    assert any(m["path"] == "src/util.py" for m in r2["matches"])  # от КОРНЯ


def test_search_skips_denied(env, ws):
    gw, _, _ = env
    (ws / ".env").write_bytes(b"SECRET_TOKEN=find_me\n")
    (ws / "ok.txt").write_bytes(b"find_me here\n")
    r = call(gw, "search", {"ws": "project", "path": ".", "pattern": "find_me"})
    paths = [m["path"] for m in r["matches"]]
    assert ".env" not in paths and "ok.txt" in paths
    assert r["stats"]["files_denied"] >= 1


def test_search_pattern_bounds(env, ws):
    gw, _, _ = env
    with pytest.raises(GwError):
        call(gw, "search", {"ws": "project", "path": ".", "pattern": "x" * 257})
    with pytest.raises(GwError):
        call(gw, "search", {"ws": "project", "path": ".", "pattern": ""})


def test_search_truncated_when_file_limit_hit(env, ws):
    gw, _, _ = env
    for i in range(501):                                # 501 файл > лимит 500
        (ws / f"f{i:03d}.txt").write_bytes(b"nothing here\n")
    r = call(gw, "search",
             {"ws": "project", "path": ".", "pattern": "zzz-unreachable"})
    assert r["matches"] == []
    assert r["truncated"] is True                       # раньше врал False
    assert r["stats"]["files_scanned"] == 500


@pytest.mark.parametrize("path", [
    "CON", "CON.txt", "con.", "NUL.txt", "COM1.log", "LPT9.data",
    "file.txt::$DATA", "C::\\file", "//server/share/file",
])
def test_windows_path_rules_extended(env, ws, path):
    gw, _, _ = env
    with pytest.raises(GwError) as ei:
        call(gw, "write_file", {"ws": "project", "path": path, "content": "x"})
    assert ei.value.code == "INVALID_ARGUMENT"


@pytest.mark.parametrize("path", ["SECRETS.TXT", "foo.PEM", "id_ed25519",
                                  ".env.local"])
def test_deny_case_insensitive(env, ws, path):
    gw, _, _ = env
    with pytest.raises(GwError) as ei:
        call(gw, "write_file", {"ws": "project", "path": path, "content": "x"})
    assert ei.value.code == "POLICY_DENIED"


def test_case_insensitive_read(env, ws):
    gw, _, _ = env
    r = call(gw, "read_file", {"ws": "project", "path": "SRC/MAIN.PY"})
    assert r["content"] == "print('hi')\n"


def test_junction_rejected(env, ws, tmp_path):
    pytest.importorskip("_winapi")
    import _winapi
    gw, _, _ = env
    outside = tmp_path / "outside"
    outside.mkdir()
    _winapi.CreateJunction(str(outside), str(ws / "link"))   # junction наружу
    try:
        with pytest.raises(GwError) as ei:
            call(gw, "write_file", {"ws": "project", "path": "link/x.txt",
                                    "content": "x"})
        assert ei.value.code == "POLICY_DENIED"
    finally:
        if (ws / "link").exists():
            os.rmdir(str(ws / "link"))   # rmdir снимает junction, цель не трогает

def test_store_migration_fresh_and_idempotent(tmp_path):
    db = tmp_path / "b.db"
    s = TxStore(db)
    tables = {r[0] for r in s.db.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"tx", "audit_events"} <= tables
    assert s.db.execute("PRAGMA user_version").fetchone()[0] == 4
    s.db.execute("INSERT INTO audit_events(ts,event,payload) VALUES(1,'x','{}')")
    s2 = TxStore(db)                     # повторное открытие — миграция no-op
    assert s2.db.execute(
        "SELECT COUNT(*) FROM audit_events").fetchone()[0] == 1


def test_reject_after_ttl(env, ws):
    gw, _, _ = env
    gw.ttl = 0.05
    r = prepare(gw, "src/main.py", "v2\n")
    time.sleep(0.1)
    res = gw.control_reject(r["tx_id"], r["token"])
    assert res["status"] == "expired"

def test_missing_workspace_root_does_not_crash_host(tmp_path):
    """Non-existent workspace: host стартует, тула вернут not found,
    write_file создаёт каталог сам (mkdir в atomic_write)."""
    ghost = tmp_path / "ghost"
    policy = Policy({"ghost": ghost})          # каталога НЕТ — не падаем
    assert not policy.roots["ghost"].exists()
    r = policy.resolve("ghost", "x.txt")
    assert r == (ghost / "x.txt").resolve()


def test_missing_root_reparse_still_fails(tmp_path):
    """reparse на корне — по-прежнему fail-fast (легитимный)."""
    pytest.importorskip("_winapi")
    import _winapi
    outside = tmp_path / "outside"
    outside.mkdir()
    _winapi.CreateJunction(str(outside), str(tmp_path / "link"))
    try:
        with pytest.raises(PolicyDenied):
            Policy({"link": tmp_path / "link"})
    finally:
        os.rmdir(str(tmp_path / "link"))

# === [v1.5.2] policy-валидация: длины, 8.3-нет, missing_dirs ===

def test_policy_component_length(env, ws):
    gw, _, _ = env
    with pytest.raises(GwError) as e:
        call(gw, "read_file", {"ws": "project", "path": "a" * 101})
    assert e.value.code == "INVALID_ARGUMENT"

def test_policy_relpath_length(env, ws):
    gw, _, _ = env
    long_rel = "/".join(["dir%02d" % i for i in range(30)])  # >200
    with pytest.raises(GwError) as e:
        call(gw, "read_file", {"ws": "project", "path": long_rel})
    assert e.value.code == "INVALID_ARGUMENT"

def test_policy_83_tail_allowed(env, ws):
    # 8.3-numeric-tail НЕ блокируем (решение Session 8)
    gw, _, _ = env
    (ws / "backup~2.txt").write_bytes(b"x")
    r = call(gw, "read_file", {"ws": "project", "path": "backup~2.txt"})
    assert r["status"] == "ok"

def test_policy_missing_dirs(env, ws):
    gw, _, _ = env
    real = gw.policy.resolve("project", "a/b/c")
    out = gw.policy.missing_dirs("project", real)
    assert out == ["a", "a/b", "a/b/c"]