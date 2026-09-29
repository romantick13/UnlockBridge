# src/policy.py — граница угроз v1.5.3: недоверенная модель и prompt injection.
# НЕ локальный конкурирующий процесс (reparse-hardening — M5).
# Инвариант развёртывания: workspace не содержит junction/symlink переходов.
# Отсутствующие корни workspace допустимы (создаются при первой записи);
# reparse point на корне — fail-fast (проверка на СЫРОМ пути, до resolve:
# resolve() развернул бы junction в цель, и проверка прошла бы мимо).
#
# v1.5.3 [mkdir/created_dirs]:
#  - MAX_COMPONENT / MAX_REL_PATH — лимиты длины (владелец: 100/200);
#  - 8.3-numeric-tail (con~1 — да, backup~2.txt — нет) — запрет в resolve;
#  - missing_dirs(ws, real) — публичный хелпер для gateway:
#    несуществующие каталоги цепочки от корня (created_dirs для write,
#    STRICT-1-уровень для mkdir);
#  - max_dirs в budgets (merge с дефолтами).
import fnmatch, os, re
from pathlib import Path
from .schema import AUTO_CREATE_BYTES, MAX_WRITE_BYTES, DEFAULT_BUDGETS, \
    MAX_COMPONENT, MAX_REL_PATH

class PolicyDenied(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code, self.message = code, message

DENY_DIRS  = {".git", ".ssh", ".aws", ".gnupg", ".cache", "__pycache__"}
DENY_NAMES = [".env", ".env.*", "*.pem", "*.key", "id_rsa*", "id_ed25519*",
              "credentials*", "secrets*", "*.kdbx", "*.sqlite",
              "*.sqlite-wal", "*.db"]
RESERVED = ({"con", "prn", "aux", "nul"}
            | {f"com{i}" for i in range(1, 10)}
            | {f"lpt{i}" for i in range(1, 10)})

def _isjunction(p) -> bool:
    return hasattr(os.path, "isjunction") and os.path.isjunction(p)  # py3.12+

# [v1.5.3] 8.3-numeric-tail: base~N или base~N.ext (N=1-3 цифры).
# backup~2.txt — НЕ 8.3 (base "backup~2" не оканчивается на ~N); con~1 — да.

class Policy:
    def __init__(self, workspaces: dict, budgets=None, allow_auto_approve=True):
        self.roots = {}
        self.missing_roots = []   # диагностика для host: корни, которых пока нет
        for logical, raw in workspaces.items():
            raw_path = Path(raw)
            # 1) reparse-проверка на СЫРОМ пути (до resolve: resolve развернул
            #    бы junction в цель, и проверка прошла бы мимо — поймано тестом)
            if raw_path.is_symlink() or _isjunction(raw_path):
                raise PolicyDenied("POLICY_DENIED",
                                   "workspace root is a reparse point")
            # 2) нормализация после reparse-проверки
            root = raw_path.resolve(strict=False)
            if not root.exists():
                # Отсутствующий каталог — состояние мира, не ошибка конфига:
                # первая write_file создаст его через atomic_write(mkdir).
                # Не роняем host; тула по нему честно вернут not found.
                self.missing_roots.append((logical, str(root)))
            self.roots[logical] = root
        self.deny_dirs  = {d.lower() for d in DENY_DIRS}
        self.deny_names = [p.lower() for p in DENY_NAMES]
        self.budgets = dict(DEFAULT_BUDGETS)   # дефолты — база
        if budgets:                            # config.json переопределяет ПО КЛЮЧАМ,
            self.budgets.update(budgets)       # недостающие — от дефолтов (единый источник)
        self.allow_auto_approve = allow_auto_approve
        self.auto_create_bytes = AUTO_CREATE_BYTES
        self.max_write_bytes = MAX_WRITE_BYTES

    def resolve(self, ws: str, rel: str) -> Path:
        if ws not in self.roots:
            raise PolicyDenied("POLICY_DENIED", f"unknown workspace {ws!r}")
        if not isinstance(rel, str):
            raise PolicyDenied("INVALID_ARGUMENT", "path must be a string")
        if rel in ("", "."):
            return self.roots[ws]
        if len(rel) > MAX_REL_PATH:
            raise PolicyDenied("INVALID_ARGUMENT",
                               f"path too long (>{MAX_REL_PATH})")
        if "\\" in rel:
            raise PolicyDenied("INVALID_ARGUMENT", "path must use '/' separator")
        if rel.startswith("/"):
            raise PolicyDenied("INVALID_ARGUMENT", "path must be workspace-relative")
        parts = rel.split("/")
        for p in parts:
            if p in ("", ".", ".."):
                raise PolicyDenied("INVALID_ARGUMENT", "empty/./.. component")
            if ":" in p:   # drive-letters и NTFS alternate data streams
                raise PolicyDenied("INVALID_ARGUMENT", "':' not allowed in component")
            if p != p.strip() or p.endswith("."):
                raise PolicyDenied("INVALID_ARGUMENT",
                                   "trailing dots/spaces not allowed (Win32)")
            if len(p) > MAX_COMPONENT:
                raise PolicyDenied("INVALID_ARGUMENT",
                                   f"component too long (>{MAX_COMPONENT})")
            if p.split(".", 1)[0].lower() in RESERVED:
                raise PolicyDenied("INVALID_ARGUMENT", f"reserved device name {p!r}")
            # 8.3-numeric-tail НЕ блокируем (v1.5.3): 'backup~2.txt' (юзерский)
            # и 'BACKUP~2.TXT' (8.3-тень) неразличимы эвристикой; решение Session 8
        if any(p.lower() in self.deny_dirs for p in parts):
            raise PolicyDenied("POLICY_DENIED", "denied directory in path")
        if any(fnmatch.fnmatch(parts[-1].lower(), pat) for pat in self.deny_names):
            raise PolicyDenied("POLICY_DENIED", "denied filename pattern")
        root = self.roots[ws]
        target = root.joinpath(*parts)
        self._check_reparse(root, target)
        real = target.resolve(strict=False)     # realpath разворачивает junctions
        if not self.contained(real, root):
            raise PolicyDenied("POLICY_DENIED", "path escapes workspace")
        return real

    def missing_dirs(self, ws: str, real: Path) -> list:
        """[v1.5.3] Несуществующие каталоги цепочки от корня workspace до real
        (включая real для mkdir; write использует real.parent — caller решает).
        Пути — posix-style от корня. Для created_dirs (write) и STRICT-1
        (mkdir: len()==1)."""
        root = self.roots[ws]
        rel = real.relative_to(root)
        out, cur = [], root
        for part in rel.parts:
            cur = cur / part
            if not cur.exists():
                out.append(cur.relative_to(root).as_posix())
        return out

    def missing_dirs(self, ws: str, real: Path) -> list:
        """[v1.5.3] Несуществующие каталоги цепочки от корня workspace до real
        (для created_dirs в write и STRICT-1-уровень в mkdir)."""
        root = self.roots[ws]
        rel = real.relative_to(root)
        out, cur = [], root
        for part in rel.parts:
            cur = cur / part
            if not cur.exists():
                out.append(cur.relative_to(root).as_posix())
        return out

    def contained(self, child: Path, root: Path) -> bool:
        c, r = os.path.normcase(str(child)), os.path.normcase(str(root))
        try:
            return os.path.commonpath([c, r]) == r   # case-insensitive, same volume
        except ValueError:                            # разные диски
            return False

    def _check_reparse(self, root: Path, target: Path):
        cur = root
        for p in target.relative_to(root).parts:
            cur = cur / p
            if os.path.lexists(cur) and (cur.is_symlink() or _isjunction(cur)):
                raise PolicyDenied("POLICY_DENIED",
                                   f"reparse point at {p!r} is out of scope for v1.2 (M5)")