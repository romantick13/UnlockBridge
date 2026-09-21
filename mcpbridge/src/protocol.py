# src/protocol.py — framing Native Messaging: uint32 native byte order + JSON
import json
import struct
import sys

MAX_OUT = 1_048_576           # host→browser: выше браузер убивает host (whole message)
MAX_IN = 64 * 1024 * 1024     # browser→host: теоретический потолок 4 GiB, режем здраво


class ProtocolError(Exception):
    pass


def send_msg(obj, out=None) -> None:
    out = out if out is not None else sys.stdout.buffer
    data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
    if len(data) > MAX_OUT:
        raise ProtocolError(f"serialized {len(data)} bytes > {MAX_OUT}")
    out.write(struct.pack("<I", len(data)))     # uint32 LE, Native Messaging framing
    out.write(data)
    out.flush()


def read_msg(inp=None):
    inp = inp if inp is not None else sys.stdin.buffer
    header = inp.read(4)
    if not header or len(header) < 4:
        return None                              # EOF: порт закрыт — штатный выход
    (n,) = struct.unpack("<I", header)
    if n == 0 or n > MAX_IN:
        raise ProtocolError(f"bad incoming length {n}")
    body = inp.read(n)
    if body is None or len(body) < n:
        return None
    return json.loads(body.decode("utf-8"))