# tests/helpers.py — общие хелперы тестов gateway. Единственный источник
# prepare/commit, чтобы тестовые файлы не импортировали друг друга.
from src.gateway import GwError  # noqa: F401  (реэкспорт для удобства)


def call(gw, tool, args, call_id="c", task="task-1"):
    return gw.call(task_id=task, call_id=call_id, tool=tool, args=args)


def prepare(gw, path, content, *, call_id="c", task="task-1"):
    """write_file → control-часть ответа (tx_id, token, diff...)."""
    r = gw.call(task_id=task, call_id=call_id, tool="write_file",
                args={"ws": "project", "path": path, "content": content})
    return r["control"]


def commit(gw, control):
    """control_commit по control-словарю из prepare()."""
    return gw.control_commit(control["tx_id"], control["token"])