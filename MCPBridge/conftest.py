# conftest.py — в D:\MCPBridge\
# даёт import mcpbridge.* при запуске pytest из любого cwd
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.audit import Audit
from src.backend import LocalFSBackend
from src.gateway import Gateway
from src.policy import Policy
from src.store import TxStore


@pytest.fixture
def ws(tmp_path):
    root = tmp_path / "project"
    (root / "src").mkdir(parents=True)
    (root / "src" / "main.py").write_bytes(b"print('hi')\n")
    return root


@pytest.fixture
def env(ws, tmp_path):
    policy = Policy({"project": ws})
    store = TxStore(tmp_path / "bridge.db")
    gw = Gateway(policy, LocalFSBackend(), store, Audit(store))
    return gw, store, policy