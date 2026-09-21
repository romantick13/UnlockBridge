# mcpbridge/fsops.py — atomic_write, Windows
# src/fsops.py — atomic_write, Windows
import os, tempfile, time
from pathlib import Path

_REPLACE_DELAYS = (0.05, 0.15, 0.5)   # AV, индексатор, редактор держат файл


def atomic_write(target: Path, data: bytes) -> None:
    """Same-volume os.replace: атомарная замена в пределах тома; fsync файла;
    durability метаданных каталога НЕ гарантируется (платформа).
    Вызывается под SQLite write-lock. Sharing violation → retry с backoff."""
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(target.parent), prefix=".mcp-tmp-")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        for delay in (0.0, *_REPLACE_DELAYS):
            if delay:
                time.sleep(delay)
            try:
                os.replace(tmp, str(target))
                return
            except PermissionError:      # WinError 32: файл занят — подождать
                continue
        raise PermissionError("replace failed after retries")
    finally:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass