# src/store.py — SQLite: транзакции + аудит, WAL, миграции по user_version.
# Singleton-lock: host открывает базу с exclusive=True — второй живой
# процесс на ту же базу получает RuntimeError, а не тихие гонки в WAL.
import atexit
import json
import os
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

SCHEMA_VERSION = 3
# v2 — историческая форма схемы. DDL ниже — именно она; свежая база честно
#   проходит шаг 2, затем шаг 3 (отдельной «v3-формы в DDL» нет сознательно:
#   миграция тестирует ровно тот shape, что был в природе).
# v3 — + tx.new_size INTEGER; new_content становится nullable: finish()
#   обнуляет контент у финальных статусов (база не пухнет), бюджет при этом
#   живёт в new_size, а не в LENGTH(new_content). SQLite не умеет
#   ALTER COLUMN → переход делается пересозданием таблицы.
DDL = """
CREATE TABLE IF NOT EXISTS tx(
  tx_id        TEXT PRIMARY KEY,
  task_id      TEXT NOT NULL,  call_id TEXT NOT NULL,  token TEXT NOT NULL,
  ws           TEXT NOT NULL,  rel_path TEXT NOT NULL,  abs_path TEXT NOT NULL,
  kind         TEXT NOT NULL CHECK(kind IN ('create','overwrite')),
  base_sha256  TEXT,  base_size INTEGER,  base_mtime_ns INTEGER,
  new_content  BLOB NOT NULL,  new_sha256 TEXT NOT NULL,
  auto_ok      INTEGER NOT NULL,
  status       TEXT NOT NULL DEFAULT 'prepared'
    CHECK(status IN ('prepared','committed','rejected_by_user',
                     'conflict','expired','cancelled')),
  created_at   REAL NOT NULL,  expires_at REAL NOT NULL,  committed_at REAL);
CREATE INDEX IF NOT EXISTS i_task ON tx(task_id, status);
CREATE INDEX IF NOT EXISTS i_exp  ON tx(status, expires_at);
CREATE TABLE IF NOT EXISTS audit_events(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts REAL NOT NULL,  event TEXT NOT NULL,  payload TEXT NOT NULL);
"""

# v3-форма: new_content без NOT NULL + колонка new_size
_V3_COLS = """
  tx_id        TEXT PRIMARY KEY,
  task_id      TEXT NOT NULL,  call_id TEXT NOT NULL,  token TEXT NOT NULL,
  ws           TEXT NOT NULL,  rel_path TEXT NOT NULL,  abs_path TEXT NOT NULL,
  kind         TEXT NOT NULL CHECK(kind IN ('create','overwrite')),
  base_sha256  TEXT,  base_size INTEGER,  base_mtime_ns INTEGER,
  new_content  BLOB,  new_sha256 TEXT NOT NULL,
  new_size     INTEGER,
  auto_ok      INTEGER NOT NULL,
  status       TEXT NOT NULL DEFAULT 'prepared'
    CHECK(status IN ('prepared','committed','rejected_by_user',
                     'conflict','expired','cancelled')),
  created_at   REAL NOT NULL,  expires_at REAL NOT NULL,  committed_at REAL
"""


def _migrate_v3(db):
    # Атомарно: rebuild + backfill new_size + очистка контента — один проход.
    # Упало на середине → ROLLBACK → user_version остаётся 2 → повтор позже.
    db.execute("BEGIN")
    try:
        db.execute(f"CREATE TABLE tx_v3({_V3_COLS})")
        db.execute("""
            INSERT INTO tx_v3(tx_id,task_id,call_id,token,ws,rel_path,abs_path,
                kind,base_sha256,base_size,base_mtime_ns,new_content,new_sha256,
                new_size,auto_ok,status,created_at,expires_at,committed_at)
            SELECT tx_id,task_id,call_id,token,ws,rel_path,abs_path,
                kind,base_sha256,base_size,base_mtime_ns,
                CASE WHEN status='prepared' THEN new_content END,
                new_sha256, LENGTH(new_content),
                auto_ok,status,created_at,expires_at,committed_at
            FROM tx
            """)   # prepared хранит контент (crash-recovery), финальные — NULL
        db.execute("DROP TABLE tx")
        db.execute("ALTER TABLE tx_v3 RENAME TO tx")
        db.execute("CREATE INDEX IF NOT EXISTS i_task ON tx(task_id, status)")
        db.execute("CREATE INDEX IF NOT EXISTS i_exp  ON tx(status, expires_at)")
        db.execute("COMMIT")
    except BaseException:
        if db.in_transaction:
            db.execute("ROLLBACK")
        raise


_MIGRATIONS = {2: lambda db: db.executescript(DDL), 3: _migrate_v3}


# ==================== singleton lock (best-effort) ====================
# Ограничения (осознанно, dev-масштаб): pid переиспользуется ОС — чужой
# процесс с переиспользованным pid даст ложный «занято»; ACCESS_DENIED
# в OpenProcess трактуем как «мёртв» — возможен ложный перехват.
# Для защиты «два host на одну базу» этого достаточно.

_LOCK_REFCOUNT = {}   # {normcase(lock_path): count} — локи ЭТОГО процесса


def _pid_alive(pid) -> bool:
    if not isinstance(pid, int) or pid <= 0:
        return False
    if pid == os.getpid():
        return True
    try:
        import ctypes
        k32 = ctypes.windll.kernel32   # Windows-only проект
    except (ImportError, AttributeError):
        return True                    # неизвестная платформа — не рискуем
    PROCESS_QUERY_LIMITED_INFORMATION, STILL_ACTIVE = 0x1000, 259
    h = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return False
    try:
        code = ctypes.c_ulong()
        if not k32.GetExitCodeProcess(h, ctypes.byref(code)):
            return False
        return code.value == STILL_ACTIVE
    finally:
        k32.CloseHandle(h)


class _SingletonLock:
    """PID-файл <db>.lock. Свой pid → refcount (два TxStore в одном
    процессе легальны); чужой живой → RuntimeError; мёртвый/мусор → перехват."""

    def __init__(self, lock_path: Path):
        self.path = Path(lock_path)
        self.key = os.path.normcase(str(self.path))
        self.held = False
        payload = json.dumps({"pid": os.getpid(), "ts": time.time()})
        for _ in range(4):             # 1 ход + гонки на перехвате
            try:
                fd = os.open(str(self.path),
                             os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                try:
                    os.write(fd, payload.encode("utf-8"))
                finally:
                    os.close(fd)
                self._hold()
                return
            except FileExistsError:
                pass
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                data = {}
            pid = data.get("pid")
            if pid == os.getpid():
                self._hold()           # второй TxStore того же процесса
                return
            if _pid_alive(pid):
                raise RuntimeError(
                    f"another MCPBridge host holds the db (pid={pid},"
                    f" lock={self.path}); если он завис — убей процесс")
            try:                       # мёртвый pid или мусор → перехват
                self.path.unlink()
            except OSError:
                pass
        raise RuntimeError(f"cannot acquire lock {self.path} (race)")

    def _hold(self):
        _LOCK_REFCOUNT[self.key] = _LOCK_REFCOUNT.get(self.key, 0) + 1
        self.held = True

    def release(self):
        if not self.held:
            return
        self.held = False
        n = _LOCK_REFCOUNT.get(self.key, 1) - 1
        if n > 0:
            _LOCK_REFCOUNT[self.key] = n
            return
        _LOCK_REFCOUNT.pop(self.key, None)
        try:
            self.path.unlink()
        except OSError:
            pass


class TxStore:
    def __init__(self, db_path, exclusive: bool = False):
        # лок берём ДО подключения и миграции: второй процесс не должен
        # даже открывать базу, не то что мигрировать параллельно
        self._lock = (_SingletonLock(Path(str(db_path) + ".lock"))
                      if exclusive else None)
        if exclusive:
            atexit.register(self._release_lock)
        # одна база = tx + audit; локальный том NTFS (WAL по сети ненадёжен)
        self.db = sqlite3.connect(str(db_path), isolation_level=None, timeout=10)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.execute("PRAGMA busy_timeout=10000")
        self._migrate()
        self._assert_v3_shape()

    def _release_lock(self):
        if self._lock is not None:
            self._lock.release()

    def close(self):
        self._release_lock()
        try:
            self.db.close()
        except sqlite3.Error:
            pass

    def __del__(self):
        try:
            self._release_lock()
        except Exception:
            pass

    def _migrate(self):
        v = self.db.execute("PRAGMA user_version").fetchone()[0]
        if v > SCHEMA_VERSION:
            raise sqlite3.DatabaseError(
                f"db schema v{v} is newer than code v{SCHEMA_VERSION}")
        for step in sorted(k for k in _MIGRATIONS if v < k <= SCHEMA_VERSION):
            _MIGRATIONS[step](self.db)
            self.db.execute(f"PRAGMA user_version={step}")

    def _assert_v3_shape(self):
        # Битая старая миграция (NOT NULL ещё жив при user_version=3) —
        # упасть сразу с понятным сообщением, не ждать IntegrityError.
        for col in self.db.execute("PRAGMA table_info(tx)").fetchall():
            if col["name"] == "new_content" and col["notnull"]:
                raise sqlite3.DatabaseError(
                    "tx.new_content is NOT NULL at schema v3 — база повреждена "
                    "старой миграцией; переименуй или удали файл базы")

    @contextmanager
    def immediate(self):
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield
            self.db.execute("COMMIT")
        except BaseException:              # осознанно: crash-injection-семантика
            if self.db.in_transaction:     # ROLLBACK не должен падать сам
                self.db.execute("ROLLBACK")
            raise

    def expire_stale(self):
        self.db.execute(
            "UPDATE tx SET status='expired' WHERE status='prepared' AND expires_at<=?",
            (time.time(),))

    def insert(self, *, ttl: float, **f) -> dict:
        """Вставляет prepared-tx, возвращает готовую строку (dict)."""
        tx_id = "tx-" + uuid.uuid4().hex[:12]
        if "new_size" not in f and f.get("new_content") is not None:
            f["new_size"] = len(f["new_content"])
        row = {"tx_id": tx_id, "status": "prepared",
               "created_at": time.time(), "expires_at": time.time() + ttl, **f}
        # КЛЮЧИ row — внутренние (не от пользователя). НЕ делать ключи
        # зависимыми от входа — это конкатенация в SQL.
        self.db.execute(
            f"INSERT INTO tx({','.join(row)}) VALUES({','.join(':'+k for k in row)})",
            row)
        return dict(row)

    def get(self, tx_id):
        return self.db.execute("SELECT * FROM tx WHERE tx_id=?", (tx_id,)).fetchone()

    def finish(self, tx_id, to, committed_at=None) -> bool:
        """prepared → FINAL, однонаправленно, атомарно. Контент обнуляется:
        hash-триаж уже прошёл, BLOB больше никому не нужен."""
        cur = self.db.execute(
            "UPDATE tx SET status=?, committed_at=?, new_content=NULL"
            " WHERE tx_id=? AND status='prepared'",
            (to, committed_at, tx_id))
        return cur.rowcount == 1

    def task_usage(self, task_id):
        r = self.db.execute(
            "SELECT COUNT(*) commits, COUNT(DISTINCT rel_path) files,"
            " COALESCE(SUM(COALESCE(new_size, LENGTH(new_content), 0)),0) bytes"
            " FROM tx WHERE task_id=? AND status='committed'", (task_id,)).fetchone()
        return dict(r)

    def path_committed(self, task_id, rel_path) -> bool:
        return self.db.execute(
            "SELECT 1 FROM tx WHERE task_id=? AND rel_path=? AND status='committed'",
            (task_id, rel_path)).fetchone() is not None

    def pending_count(self, task_id):
        return self.db.execute(
            "SELECT COUNT(*) FROM tx WHERE task_id=? AND status='prepared'",
            (task_id,)).fetchone()[0]