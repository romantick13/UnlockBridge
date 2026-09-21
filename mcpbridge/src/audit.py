# mcpbridge/audit.py — audit_events в той же базе
# src/audit.py — audit_events в той же базе
import json, time


class Audit:
    """Внутри открытой транзакции присоединяется к ней (аудит и смена
    состояния коммитятся атомарно); вне — собственная IMMEDIATE."""

    def __init__(self, store):
        self.db = store.db

    def log(self, event, **kw):
        rec = json.dumps({"event": event, **kw},
                         ensure_ascii=False, default=str)
        if self.db.in_transaction:
            self._insert(event, rec)
        else:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                self._insert(event, rec)
                self.db.execute("COMMIT")
            except BaseException:
                if self.db.in_transaction:
                    self.db.execute("ROLLBACK")
                raise

    def _insert(self, event, rec):
        self.db.execute(
            "INSERT INTO audit_events(ts,event,payload) VALUES(?,?,?)",
            (time.time(), event, rec))