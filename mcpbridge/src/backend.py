# mcpbridge/backend.py
# src/backend.py
import os
from pathlib import Path


def _safe_decode_bytes(raw: bytes) -> tuple[str, str]:
    """
    Пытается декодировать байты в текст, перебирая популярные кодировки.
    Возвращает кортеж (текст, имя_использованной_кодировки).
    Если ничего не подошло строго — возвращает текст с заменой ошибок (utf-8-replace).
    """
    # Список кодировок для RuEn Windows/Linux mix
    encodings = [
        'utf-8',       # Стандарт де-факто
        'cp1251',      # Windows Cyrillic (ANSI RU)
        'koi8-r',      # Old Linux Cyrillic
        'iso-8859-1',  # Latin-1 (часто встречается в старых README)
        'utf-16-le',   # UTF-16 Little Endian
        'utf-16-be',
    ]
    
    last_err = None
    
    for enc in encodings:
        try:
            # Пробуем строгое декодирование
            text = raw.decode(enc, errors='strict')
            
            # Проверка на BOM для UTF-8 (хотя Python обычно сам его ест при utf-8-sig, 
            # но здесь мы пробуем чистый utf-8 первым)
            if enc == 'utf-8' and raw.startswith(b'\xef\xbb\xbf'):
                return raw[3:].decode('utf-8'), 'utf-8-sig'
                
            return text, enc
            
        except UnicodeDecodeError as e:
            last_err = e
            continue
        except LookupError:
            continue
            
    # Последний шанс: replace, чтобы не ронять процесс
    try:
        return raw.decode('utf-8', errors='replace'), 'utf-8-replace'
    except Exception:
        raise ValueError(f"Cannot decode content after trying multiple encodings. Last error: {last_err}")


class LocalFSBackend:
    def read_bytes(self, p: Path):
        try:
            return p.read_bytes()
        except FileNotFoundError:
            return None

    def iter_lines(self, p: Path):
        """
        Читает файл построчно с автодетектом кодировки.
        Генерирует строки без переводов строк (\n/\r\n уже обработаны splitlines).
        """
        if not p.is_file():
            raise FileNotFoundError(str(p))
        
        raw = p.read_bytes()
        text, encoding_used = _safe_decode_bytes(raw)
        
        # Используем splitlines(keepends=False), чтобы получить чистые строки
        # keepends=True оставит \n, что может мешать некоторым парсерам, 
        # но для general purpose лучше clean lines.
        # Однако, оригинальный код использовал newline="", что сохраняет \r\n.
        # Давайте сохраним совместимость: splitlines(True) вернет строки с концами.
        lines = text.splitlines(keepends=True)
        
        yield from lines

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