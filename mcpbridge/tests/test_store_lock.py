# tests/test_store_lock.py — singleton-guard: эксклюзивный TxStore(host)
# против чужого живого процесса; свой pid и мёртвые локи — легальны.
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from src.store import TxStore

ROOT = str(Path(__file__).resolve().parent.parent)

_CHILD_HOLDER = textwrap.dedent("""
    import sys, time
    sys.path.insert(0, {root!r})
    from src.store import TxStore
    TxStore({db!r}, exclusive=True)
    print("locked", flush=True)
    time.sleep(30)
""")

_CHILD_CRASH = textwrap.dedent("""
    import os, sys
    sys.path.insert(0, {root!r})
    from src.store import TxStore
    TxStore({db!r}, exclusive=True)
    print("locked", flush=True)
    os._exit(1)          # без atexit: имитация краха — lock остаётся
""")


def _spawn(script, db):
    return subprocess.Popen(
        [sys.executable, "-c", script.format(root=ROOT, db=str(db))],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)


def _wait_locked(proc):
    line = proc.stdout.readline().strip()
    assert line == "locked", f"child did not acquire lock: {line}"


def test_same_process_two_instances_ok(tmp_path):
    db = tmp_path / "b.db"
    a = TxStore(db, exclusive=True)
    b = TxStore(db, exclusive=True)                 # свой pid → refcount
    a.close()
    assert (tmp_path / "b.db.lock").exists()        # b ещё держит
    b.close()
    assert not (tmp_path / "b.db.lock").exists()    # ноль → файл снят


def test_second_process_refused_then_stale_taken(tmp_path):
    db = tmp_path / "b.db"
    proc = _spawn(_CHILD_HOLDER, db)
    try:
        _wait_locked(proc)
        with pytest.raises(RuntimeError, match="holds the db"):
            TxStore(db, exclusive=True)             # чужой живой pid → отказ
    finally:
        proc.terminate()                # Windows: TerminateProcess, atexit НЕ зовётся
        proc.wait(timeout=10)
    s = TxStore(db, exclusive=True)     # мёртвый владелец → перехват
    s.close()
    assert not (tmp_path / "b.db.lock").exists()


def test_crashed_holder_lock_taken_over(tmp_path):
    db = tmp_path / "b.db"
    proc = _spawn(_CHILD_CRASH, db)
    _wait_locked(proc)
    proc.wait(timeout=10)                           # os._exit — лок-сирота
    s = TxStore(db, exclusive=True)                 # перехват сироты
    s.close()


def test_plain_open_ignores_exclusive_lock(tmp_path):
    db = tmp_path / "b.db"
    proc = _spawn(_CHILD_HOLDER, db)
    try:
        _wait_locked(proc)
        s = TxStore(db)                             # без exclusive — пускаем
        assert s.db.execute("SELECT 1").fetchone()[0] == 1
    finally:
        proc.terminate()
        proc.wait(timeout=10)