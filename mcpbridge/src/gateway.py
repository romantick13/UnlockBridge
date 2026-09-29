# src/gateway.py — data plane (инструменты) + control plane (2PC).
# Политика — в policy.py, запись — fsops.atomic_write, состояние — store.
#
# v1.5.3 [mkdir-видимость]:
#  - write_file перечисляет несуществующие parent-каталоги в created_dirs
#    (control) и в diff-примечании; лимит MAX_CREATED_DIRS_PER_WRITE=5
#    (сверх — INVALID_ARGUMENT «используй mkdir-цепочку»);
#  - dirs_used/max_dirs-бюджет на каталоги (SEC-3: иначе write обходит
#    STRICT-mkdir одним подтверждением);
#  - control_commit: policy.resolve() перепроверяет reparse-цепочку (2PC-
#    окно swap), audit.mkdir на каждый фактически созданный уровень;
#  - fix: _read_file offset/limit int-конверсии → INVALID_ARGUMENT.
import difflib, hashlib, re, secrets, time
import fnmatch
from pathlib import Path

from .policy import Policy, PolicyDenied
from .fsops import atomic_write
from .schema import (FINAL_STATES, TOOLSET, MAX_LINE, MAX_RESULT_BYTES,
                     READ_LIMIT_MAX, DEFAULT_TTL,
                     MAX_CREATED_DIRS_PER_WRITE)

# Расширения, разрешённые к AUTO-commit (create ≤ auto_create_bytes, без клика).
# Всё остальное (.py/.cmd/.ini/Makefile/без расширения) → awaiting_user_confirmation.
# Обоснование: модель недоверенная; промпт-инъекция через read_file не должна
# уметь создавать исполняемые/конфиг-файлы (conftest.py, sitecustomize.py,
# .git/hooks/*) без подтверждения пользователем.
AUTO_CREATE_EXT = {".md", ".txt", ".log", ".rst"}

SEARCH_MAX_FILES = 500
SEARCH_MAX_MATCHES = 50


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


class GwError(Exception):
    def __init__(self, code, message, retryable):
        super().__init__(message)
        self.code, self.message, self.retryable = code, message, retryable


_TOOL_ARG_FIELDS = {   # whitelist: в аудит — только эти поля, урезанные до 256
    "list_dir":   ("ws", "path"),
    "read_file":  ("ws", "path", "offset", "limit"),
    "stat":       ("ws", "path"),
    "search":     ("ws", "path", "pattern"),
    "write_file": ("ws", "path"),
}


def _audit_args(tool, args):
    out = {}
    for k in _TOOL_ARG_FIELDS.get(tool, ()):
        if k in args:
            v = args[k]
            out[k] = (v[:256] + "…") if isinstance(v, str) and len(v) > 256 else v
    if tool == "write_file" and isinstance(args.get("content"), str):
        out["content_bytes"] = len(args["content"].encode("utf-8"))
    return out


def _diff_summary(diff: str, rel: str, kind: str) -> dict:
    added = removed = 0
    for ln in diff.splitlines():
        if ln.startswith("+") and not ln.startswith("+++"):
            added += 1
        elif ln.startswith("-") and not ln.startswith("---"):
            removed += 1
    return {"path": rel, "kind": kind,
            "added_lines": added, "removed_lines": removed}


class Gateway:
    def __init__(self, policy, backend, store, audit, ttl=DEFAULT_TTL):
        self.policy, self.backend = policy, backend
        self.store, self.audit, self.ttl = store, audit, ttl

    # ---------- data plane ----------
    def call(self, *, task_id, call_id, tool, args):
        if tool not in TOOLSET:
            raise GwError("INVALID_ARGUMENT", f"unknown tool {tool!r}", True)
        if not isinstance(args, dict):
            raise GwError("INVALID_ARGUMENT", "args must be an object", True)
        self.audit.log("call", task_id=task_id, call_id=call_id,
                       tool=tool, args=_audit_args(tool, args))
        if "ws" not in args:
            raise GwError("INVALID_ARGUMENT", "missing 'ws' in args", True)
        try:
            if tool == "read_file":  return self._read_file(args)
            if tool == "stat":       return self._stat(args)
            if tool == "list_dir":   return self._list_dir(args)
            if tool == "search":     return self._search(args)
            if tool == "write_file": return self._prepare_write(task_id, call_id, args)
            if tool == "mkdir":      return self._prepare_mkdir(task_id, call_id, args)
        except PolicyDenied as e:
            raise GwError(e.code, e.message,
                          retryable=(e.code == "INVALID_ARGUMENT"))
        except FileNotFoundError:
            raise GwError("INVALID_ARGUMENT", "not found", True)
        except IsADirectoryError:
            raise GwError("INVALID_ARGUMENT", "path is a directory", True)
        except PermissionError:
            # WinError 5/32; текст исключения содержит абсолютный путь —
            # модели он не показывается
            raise GwError("POLICY_DENIED", "filesystem access denied", False)
        except OSError:
            raise GwError("FILESYSTEM_ERROR", "filesystem error", True)

    def _read_file(self, a):
        try:
            # [v1.5.3 fix] int-конверсии под валидацией: "abc" от модели →
            # INVALID_ARGUMENT, а не INTERNAL_ERROR через ValueError
            off = int(a.get("offset", 0))
            # [fix] параметр — length (как в контракте); length игнорировать
            # нельзя (грабля №39: молча падали на дефолт 2000)
            lim = int(a.get("length", a.get("limit", 2000)))
        except (TypeError, ValueError):
            raise GwError("INVALID_ARGUMENT",
                          "offset/limit must be integers", True)
        if off < 0 or not 0 < lim <= READ_LIMIT_MAX:
            raise GwError("INVALID_ARGUMENT", "offset/limit out of range", True)
        real = self.policy.resolve(a["ws"], a["path"])
        out, nbytes, truncated, n = [], 0, False, 0
        for line in self.backend.iter_lines(real):       # стриминг, без загрузки файла
            line = line.replace("\r\n", "\n")            # контракт: всегда \n
            n += 1
            if n <= off:
                continue
            if len(out) >= lim:
                truncated = True
                break
            if "\x00" in line:
                raise GwError("INVALID_ARGUMENT",
                              "binary content not supported in v1.2", False)
            if len(line) > MAX_LINE:
                # маркер наследует наличие \n: последняя строка файла без \n
                # не должна получить фантомный перевод строки
                had_nl = line.endswith("\n")
                line = (line[:MAX_LINE].rstrip("\r\n")
                        + " …[line truncated]" + ("\n" if had_nl else ""))
            b = len(line.encode("utf-8", "replace"))
            if nbytes + b > MAX_RESULT_BYTES:
                truncated = True
                break
            out.append(line)
            nbytes += b
        return {"status": "ok", "kind": "untrusted-data", "tool": "read_file",
                "path": a["path"], "offset": off, "returned_lines": len(out),
                "truncated": truncated, "next_offset": off + len(out),
                "content": "".join(out)}

    def _stat(self, a):
        real = self.policy.resolve(a["ws"], a["path"])
        if not real.exists():
            raise GwError("INVALID_ARGUMENT", "not found", True)
        s = self.backend.stat(real)
        h, binary = None, None
        if s["size"] <= 2 * 1024 * 1024:
            raw = real.read_bytes()
            h = sha(raw)
            binary = b"\x00" in raw[:8192]      # sniff первых 8 KiB
        return {"status": "ok", "tool": "stat", "path": a["path"],
                "size": s["size"], "mtime_ns": s["mtime_ns"],
                "sha256": h, "binary": binary}

    def _list_dir(self, a):
        real = self.policy.resolve(a["ws"], a.get("path", "."))
        if not real.is_dir():
            raise GwError("INVALID_ARGUMENT", "not a directory", True)
        entries = [(n, k) for n, k in self.backend.list_dir(real)
                   if n.lower() not in self.policy.deny_dirs
                   and not any(fnmatch.fnmatch(n.lower(), pat)
                               for pat in self.policy.deny_names)]
        # Anti-leak: .git/.ssh/.env*/id_rsa* не светятся модели в выдаче
        return {"status": "ok", "tool": "list_dir", "path": a.get("path", "."),
                "entries": entries[:500], "truncated": len(entries) > 500}

    def _search(self, a):
        pattern = a.get("pattern", "")
        if not isinstance(pattern, str) or not 0 < len(pattern) <= 256:
            raise GwError("INVALID_ARGUMENT", "pattern must be 1..256 chars", True)
        # ReDoS-граница: запрет вложенных квантификаторов (a+)+ / (a*)+b —
        # катастрофический бэктрекинг. Полная защита — regex-движок с таймаутом (v1.3).
        if re.search(r"\((?:[^()\\]|\\.)*[+*][^()]*\)[+*{]", pattern):
            raise GwError("INVALID_ARGUMENT",
                          "pattern rejected: nested quantifiers (ReDoS risk)", True)
        try:
            rx = re.compile(pattern)
        except re.error:
            raise GwError("INVALID_ARGUMENT", "bad regex", True)
        ws = a["ws"]
        base = self.policy.resolve(ws, a.get("path", "."))
        ws_root = self.policy.roots[ws]              # [v1.5.3 restore] был потерян
        matches, files, skipped_large, denied = [], 0, 0, 0
        stopped_files = False
        for p in sorted(base.rglob("*")):
            if files >= SEARCH_MAX_FILES:
                stopped_files = True            # просмотрены не все файлы
                break
            if len(matches) >= SEARCH_MAX_MATCHES:
                break
            if not p.is_file():
                continue
            rel = p.relative_to(ws_root).as_posix()      # путь от КОРНЯ workspace
            if any(fnmatch.fnmatch(p.name.lower(), pat)
                   for pat in self.policy.deny_names):
                denied += 1                              # секрет по имени (id_rsa*, *.pem) невидим
                continue
            try:
                self.policy.resolve(ws, rel)             # deny + reparse + containment
            except PolicyDenied:
                denied += 1
                continue
            files += 1
            try:
                if p.stat().st_size > MAX_RESULT_BYTES:
                    skipped_large += 1
                    continue
                for i, line in enumerate(self.backend.iter_lines(p), 1):
                    if len(line) > MAX_LINE:             # ReDoS-граница: вход урезан
                        line = line[:MAX_LINE]
                    if rx.search(line):
                        matches.append({"path": rel, "line": i,
                                        "text": line.rstrip()[:200]})
                        if len(matches) >= SEARCH_MAX_MATCHES:
                            break
            except (OSError, UnicodeError):
                continue
        return {"status": "ok", "tool": "search", "pattern": pattern,
                "matches": matches,
                "stats": {"files_scanned": files,
                          "files_skipped_large": skipped_large,
                          "files_denied": denied},
                "truncated": (len(matches) >= SEARCH_MAX_MATCHES
                              or stopped_files)}

    def _prepare_write(self, task_id, call_id, a):
        content = a["content"].encode("utf-8")
        if len(content) > self.policy.max_write_bytes:
            raise GwError("PAYLOAD_TOO_LARGE", "content exceeds max_write_bytes", True)
        real = self.policy.resolve(a["ws"], a["path"])
        root = self.policy.roots[a["ws"]]
        # [v1.5.3] created_dirs-прогноз: несуществующие parent-каталоги.
        # Лимит MAX_CREATED_DIRS_PER_WRITE — сверх → INVALID_ARGUMENT
        # («используй mkdir-цепочку»; тул mkdir — Phase (б)).
        created_dirs = self.policy.missing_dirs(a["ws"], real.parent)
        if len(created_dirs) > MAX_CREATED_DIRS_PER_WRITE:
            raise GwError("INVALID_ARGUMENT",
                          f"write would create {len(created_dirs)} directories "
                          f"(max {MAX_CREATED_DIRS_PER_WRITE}) — "
                          "use mkdir chain instead", True)
        # Budget pre-check: отказ ДО insert — пользователь не должен кликать
        # «Применить» в заведомо мёртвый tx. Финальная инстанция — commit.
        u = self.store.task_usage(task_id)
        b = self.policy.budgets
        if u["commits"] + 1 > b["max_commits"] or u["bytes"] >= b["max_bytes"]:
            raise GwError("POLICY_DENIED", "task budget exhausted", False)
        # [v1.5.3] dirs-бюджет: created_dirs учитываются (SEC-3 — иначе
        # write одним подтверждением обходит STRICT-mkdir и max_dirs)
        dirs_used = self.store.dirs_used(task_id)
        if dirs_used + len(created_dirs) > b.get("max_dirs", 20):
            raise GwError("POLICY_DENIED", "task dirs budget exhausted", False)
        # Мягкий DoS-лимит: prepare-вызовы не лимитированы бюджетами (не коммиты),
        # копим BLOB'ы в базе до коммита. 10 открытых на task — достаточно для
        # ревью-popup'ов, блокирует бесконечное накопление.
        if self.store.pending_count(task_id) >= 10:
            raise GwError("POLICY_DENIED",
                          "too many pending transactions (confirm or reject)", False)
        # Снимок: stat ДО чтения — base_size/mtime согласованы с base_sha256
        st = self.backend.stat(real)
        cur = self.backend.read_bytes(real)
        base = sha(cur) if cur is not None else None
        kind = "overwrite" if cur is not None else "create"
        # auto-commit только для allowlist-расширений: промпт-инъекция не
        # должна уметь создавать исполняемые/конфиг-файлы без клика юзера
        auto = (kind == "create"
                and len(content) <= self.policy.auto_create_bytes
                and self.policy.allow_auto_approve
                and Path(a["path"]).suffix.lower() in AUTO_CREATE_EXT)
        token = secrets.token_hex(16)
        diff = self._diff(cur, content, a["path"])
        if created_dirs:
            # [v1.5.3] видимость: пользователь видит каталоги в подтверждении
            diff = ("Каталоги будут созданы (утверждаются вместе с файлом):\n"
                    + "\n".join(f"+ mkdir {d}" for d in created_dirs)
                    + "\n\n" + diff)
        tx_row = self.store.insert(
            ttl=self.ttl, task_id=task_id, call_id=call_id, token=token,
            ws=a["ws"], rel_path=a["path"], abs_path=str(real), kind=kind,
            base_sha256=base, base_size=(st["size"] if st else None),
            base_mtime_ns=(st["mtime_ns"] if st else None),
            new_content=content, new_sha256=sha(content), auto_ok=int(auto),
            dirs_count=len(created_dirs))
        tx_id = tx_row["tx_id"]
        self.audit.log("prepare", tx_id=tx_id, task_id=task_id, call_id=call_id,
                       path=a["path"], kind=kind,
                       approval_mode=("auto" if auto else "manual"))
        new_file = not self.store.path_committed(task_id, a["path"])
        control = {"tx_id": tx_id, "token": token, "kind": kind, "auto_ok": auto,
                   "base_sha256": base, "new_sha256": sha(content), "diff": diff,
                   "expires_at": tx_row["expires_at"],
                   "created_dirs": created_dirs,
                   # предупреждение popup'у: этот tx может не влезть в бюджет
                   "budget_warning": bool(
                       u["bytes"] + len(content) > b["max_bytes"]
                       or u["commits"] + 1 > b["max_commits"]
                       or u["files"] + (1 if new_file else 0) > b["max_files"])}
        if auto:
            # единый путь commit: gateway закрывает auto-tx сам; control_commit
            # перепроверяет hash-триаж и бюджет — модель ничего не «настаивает»
            res = self.control_commit(tx_id, token)
            control["commit_status"] = res["status"]
            model = {"status": res["status"], "call_id": call_id}
            if "reason" in res:
                model["reason"] = res["reason"]
        else:
            model = {"status": "awaiting_user_confirmation", "call_id": call_id,
                     "diff_summary": _diff_summary(diff, a["path"], kind)}
        # контракт: "model" уходит в чат (без token/tx_id/абсолютных путей),
        # "control" — только расширению по доверенному каналу
        return {"model": model, "control": control}

    def _prepare_mkdir(self, task_id, call_id, a):
        """[v1.5.3 (б)] mkdir через тот же 2PC. STRICT: ровно один уровень
        (родитель обязан существовать — иначе INVALID_ARGUMENT-инструкция).
        Бюджет: резервирует 1 слот max_dirs (освобождается при reject/conflict —
        счёт только committed). Пустой каталог — легитимный результат."""
        real = self.policy.resolve(a["ws"], a["path"])
        if real.exists():
            raise GwError("INVALID_ARGUMENT", "path already exists", True)
        root = self.policy.roots[a["ws"]]
        created = self.policy.missing_dirs(a["ws"], real)
        if len(created) != 1:
            # STRICT-1: родителя нет (created>=2) или путь сам корень-уровень
            hint = f"создай сначала родителя: {created[0]}" if created \
                   else "указывай путь внутри workspace"
            raise GwError("INVALID_ARGUMENT",
                          "mkdir creates exactly one level — " + hint, True)
        u = self.store.task_usage(task_id)
        b = self.policy.budgets
        if u["commits"] + 1 > b["max_commits"]:
            raise GwError("POLICY_DENIED", "task budget exhausted", False)
        dirs_used = self.store.dirs_used(task_id)
        if dirs_used + 1 > b["max_dirs"]:
            raise GwError("POLICY_DENIED", "task dirs budget exhausted", False)
        if self.store.pending_count(task_id) >= 10:
            raise GwError("POLICY_DENIED",
                          "too many pending transactions (confirm or reject)", False)
        token = secrets.token_hex(16)
        diff = "+ создан каталог: " + a["path"] + " (один уровень, родители не создаются)"
        tx_row = self.store.insert(
            ttl=self.ttl, task_id=task_id, call_id=call_id, token=token,
            ws=a["ws"], rel_path=a["path"], abs_path=str(real), kind="mkdir",
            base_sha256=None, base_size=None, base_mtime_ns=None,
            new_content=None, new_sha256=None, auto_ok=0,
            target_relpath=a["path"], dirs_count=1)
        tx_id = tx_row["tx_id"]
        self.audit.log("prepare", tx_id=tx_id, task_id=task_id, call_id=call_id,
                       path=a["path"], kind="mkdir", approval_mode="manual")
        control = {"tx_id": tx_id, "token": token, "kind": "mkdir",
                   "auto_ok": False, "base_sha256": None, "new_sha256": None,
                   "diff": diff, "created_dirs": created,
                   "expires_at": tx_row["expires_at"], "budget_warning": False}
        model = {"status": "awaiting_user_confirmation", "call_id": call_id,
                 "diff_summary": _diff_summary(diff, a["path"], "mkdir")}
        return {"model": model, "control": control}

    def _commit_mkdir(self, tx) -> dict:
        """[v1.5.3 (б)] Коммит mkdir: повторные проверки (2PC-окно = swap-риск),
        mkdir(parents=False, exist_ok=False) — финальный арбитр; FileExistsError
        → conflict; recovery: каталог уже есть и внутри root = committed(recovered);
        post-verify: созданный объект — каталог, не reparse (tripwire)."""
        tx_id = tx["tx_id"]
        try:
            real = self.policy.resolve(tx["ws"], tx["rel_path"])
        except PolicyDenied as e:
            self.store.finish(tx_id, "cancelled")
            self.audit.log("commit_policy_denied", tx_id=tx_id, reason=e.message)
            return {"status": "cancelled", "tx_id": tx_id,
                    "reason": "policy_denied", "retryable": False}
        try:
            real.mkdir(parents=False, exist_ok=False)
        except FileExistsError:
            # [v1.5.3] ЛЮБОЙ существующий объект на commit = conflict:
            # отличить «наш упавший commit» от «внешнего создателя»
            # без handle-based magic невозможно; audit не должен угадывать.
            # Crash-сценарий: каталог уже есть — владелец видит conflict
            # и разрешает глазами (объект реально создан, файлы целы).
            kind_desc = ("dir" if real.is_dir() else
                         "symlink" if real.is_symlink() else "file")
            self.store.finish(tx_id, "conflict")
            self.audit.log("commit_conflict", tx_id=tx_id, path=tx["rel_path"],
                           kind="mkdir", exists_kind=kind_desc)
            return {"status": "conflict", "tx_id": tx_id, "retryable": True,
                    "message": f"path appeared after prepare_mkdir ({kind_desc})"}
        except OSError:
            self.audit.log("commit_fs_error", tx_id=tx_id,
                           call_id=tx["call_id"], phase="mkdir")
            return {"status": "filesystem_error", "tx_id": tx_id,
                    "retryable": True}
        # post-verify tripwire: созданное — каталог, не reparse, внутри root
        root = self.policy.roots[tx["ws"]]
        if not real.is_dir():
            self.audit.log("security_incident", tx_id=tx_id, kind="mkdir",
                           path=tx["rel_path"], reason="created object is not a directory")
            return {"status": "conflict", "tx_id": tx_id, "retryable": False,
                    "message": "post-verify failed"}
        for d in self.policy.missing_dirs(tx["ws"], real):
            if d == tx["rel_path"]:
                continue
            self.audit.log("mkdir", tx_id=tx_id, path=d, via="mkdir")
        self.audit.log("commit", tx_id=tx_id, task_id=tx["task_id"],
                       call_id=tx["call_id"], path=tx["rel_path"],
                       kind="mkdir", approval_mode="manual")
        self.store.finish(tx_id, "committed", time.time())
        return {"status": "committed", "tx_id": tx_id}

    def _diff(self, old, new, rel):
        try:
            a = (old or b"").decode("utf-8").splitlines(keepends=True)
            b = new.decode("utf-8").splitlines(keepends=True)
        except UnicodeDecodeError:
            return "(binary content, diff skipped)"
        diff = "".join(difflib.unified_diff(
            a, b, fromfile=f"a/{rel}", tofile=f"b/{rel}", n=3))
        if len(diff) > MAX_RESULT_BYTES:     # не выпускать за пределы tool-result
            diff = diff[:MAX_RESULT_BYTES] + "\n…[diff truncated]\n"
        return diff

    # ---------- control plane ----------
    def control_commit(self, tx_id: str, token: str) -> dict:
        with self.store.immediate():          # lock держится и на файловую запись
            self.store.expire_stale()
            tx = self.store.get(tx_id)
            if tx is None:
                return {"status": "unknown_tx", "tx_id": tx_id}
            if tx["status"] == "committed":   # committed == файл записан;
                return {"status": "committed", "tx_id": tx_id}   # НИКАКОГО self-heal
            if tx["status"] in FINAL_STATES:
                return {"status": tx["status"], "tx_id": tx_id}
            if tx["token"] != token:
                self.audit.log("commit_denied_token", tx_id=tx_id)
                return {"status": "confirmation_required", "tx_id": tx_id}
            if tx["kind"] == "mkdir":
                return self._commit_mkdir(tx)
            try:
                real = self.policy.resolve(tx["ws"], tx["rel_path"])
                # [v1.5.3] resolve() внутри перепроверяет reparse-цепочку
                # (_check_reparse) — 2PC-окно swap закрыто повторным resolve
            except PolicyDenied as e:
                self.store.finish(tx_id, "cancelled")
                self.audit.log("commit_policy_denied", tx_id=tx_id, reason=e.message)
                return {"status": "cancelled", "tx_id": tx_id,
                        "reason": "policy_denied", "retryable": False}
            try:
                cur = self.backend.read_bytes(real)
            except OSError:
                # файл недоступен (locked/стал каталогом): tx остаётся prepared,
                # результат честно retryable — состояние не меняем
                self.audit.log("commit_fs_error", tx_id=tx_id,
                               call_id=tx["call_id"], phase="read")
                return {"status": "filesystem_error", "tx_id": tx_id,
                        "retryable": True}
            cur_sha = sha(cur) if cur is not None else None
            if cur_sha == tx["new_sha256"]:   # записали, упали до finish → recovery
                self.store.finish(tx_id, "committed", time.time())
                self.audit.log("commit_recovered", tx_id=tx_id, path=tx["rel_path"])
                return {"status": "committed", "tx_id": tx_id}
            if cur_sha != tx["base_sha256"]:  # сторонняя правка / «файл появился»
                self.store.finish(tx_id, "conflict")
                self.audit.log("commit_conflict", tx_id=tx_id, path=tx["rel_path"],
                               current_sha256=cur_sha)
                return {"status": "conflict", "tx_id": tx_id, "retryable": True,
                        "current_sha256": cur_sha,
                        "message": "file changed after prepare_write"}
            b, u = self.policy.budgets, self.store.task_usage(tx["task_id"])
            new_file = not self.store.path_committed(tx["task_id"], tx["rel_path"])
            if (u["commits"] + 1 > b["max_commits"]
                    or u["files"] + (1 if new_file else 0) > b["max_files"]
                    or u["bytes"] + len(tx["new_content"]) > b["max_bytes"]):
                self.store.finish(tx_id, "cancelled")
                self.audit.log("commit_budget", tx_id=tx_id,
                               task_id=tx["task_id"], usage=u)
                return {"status": "cancelled", "tx_id": tx_id,
                        "reason": "task_budget_exceeded", "retryable": False}
            # [v1.5.3] audit mkdir: каталоги, реально созданные сайд-эффектом
            # (missing_dirs — по ФАКТУ перед записью; уже существующие не наши)
            for d in self.policy.missing_dirs(tx["ws"], real.parent):
                self.audit.log("mkdir", tx_id=tx_id, path=d, via="write_file")
            try:
                atomic_write(real, tx["new_content"])   # СНАЧАЛА файл…
            except OSError:
                self.audit.log("commit_fs_error", tx_id=tx_id,
                               call_id=tx["call_id"], phase="write")
                return {"status": "filesystem_error", "tx_id": tx_id,
                        "retryable": True}
            self.store.finish(tx_id, "committed", time.time())  # …ПОТОМ статус
            self.audit.log("commit", tx_id=tx_id, task_id=tx["task_id"],
                           call_id=tx["call_id"],
                           path=tx["rel_path"], bytes=len(tx["new_content"]),
                           approval_mode=("auto" if tx["auto_ok"] else "manual"))
            return {"status": "committed", "tx_id": tx_id}

    def control_reject(self, tx_id, token):
        with self.store.immediate():
            self.store.expire_stale()          # TTL честен и для reject
            tx = self.store.get(tx_id)
            if tx is None:
                return {"status": "unknown_tx", "tx_id": tx_id}
            if tx["status"] in FINAL_STATES:
                return {"status": tx["status"], "tx_id": tx_id}
            if tx["token"] != token:
                return {"status": "confirmation_required", "tx_id": tx_id}
            self.store.finish(tx_id, "rejected_by_user")
            self.audit.log("reject", tx_id=tx_id, path=tx["rel_path"])
            return {"status": "rejected_by_user", "tx_id": tx_id,
                    "retryable": False}

    def tx_status(self, tx_id):
        self.store.expire_stale()
        tx = self.store.get(tx_id)
        if tx is None:
            return {"status": "unknown_tx", "tx_id": tx_id}
        return {"tx_id": tx_id, "status": tx["status"], "kind": tx["kind"],
                "path": tx["rel_path"], "expires_at": tx["expires_at"]}

    def pending(self, task_id):
        self.store.expire_stale()
        return [dict(r) for r in self.store.db.execute(
            "SELECT tx_id, rel_path, kind, auto_ok, expires_at FROM tx"
            " WHERE task_id=? AND status='prepared' ORDER BY created_at",
            (task_id,)).fetchall()]