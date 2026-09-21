# mcpbridge/backend.py
# src/backend.py
import os
from pathlib import Path


class LocalFSBackend:
    def read_bytes(self, p: Path):
        try:
            return p.read_bytes()
        except FileNotFoundError:
            return None

    def iter_lines(self, p: Path):
        if not p.is_file():
            raise FileNotFoundError(str(p))
        with p.open("r", encoding="utf-8", errors="replace", newline="") as f:
            yield from f

    def stat(self, p: Path):
        try:
            s = p.stat()
        except FileNotFoundError:
            return None                # create: файла ещё нет — норма, не ошибка
        return {"size": s.st_size, "mtime_ns": s.st_mtime_ns}

    def list_dir(self, p: Path):
        out = []
        for e in sorted(p.iterdir(), key=lambda x: x.name):
            if e.is_symlink() or (hasattr(os, "isjunction")
                                  and os.path.isjunction(e)):
                kind = "reparse"      # честный kind; resolve() всё равно не пустит
            elif e.is_dir():
                kind = "dir"
            else:
                kind = "file"
            out.append((e.name, kind))
        return out