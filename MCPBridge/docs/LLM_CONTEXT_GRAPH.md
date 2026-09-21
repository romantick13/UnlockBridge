# LLM Context: Python Dependency Graph

- Generated: 2026-09-20 19:08:36
- Project root: `D:\MCPBridge`
- Modules: 21 · Edges: 30 · Cycles: 0

_Файл автогенерирован `python_graph_builder.py` — не редактировать вручную._

## Modules

| Module | Classes | Functions | Methods | Constants | Thread calls |
|---|---|---|---|---|---|
| `conftest` | 0 | 2 | 0 | 1 | 0 |
| `host_main` | 0 | 0 | 0 | 0 | 0 |
| `serve_mock` | 1 | 0 | 1 | 0 | 0 |
| `src` | 0 | 0 | 0 | 0 | 0 |
| `src.audit` | 1 | 0 | 3 | 0 | 0 |
| `src.backend` | 1 | 0 | 4 | 0 | 0 |
| `src.fsops` | 0 | 1 | 0 | 1 | 0 |
| `src.gateway` | 2 | 3 | 13 | 4 | 0 |
| `src.host` | 1 | 3 | 11 | 8 | 2 |
| `src.mcp_client` | 1 | 0 | 12 | 0 | 1 |
| `src.policy` | 2 | 1 | 5 | 3 | 0 |
| `src.protocol` | 1 | 2 | 0 | 2 | 0 |
| `src.schema` | 0 | 0 | 0 | 10 | 0 |
| `src.store` | 2 | 2 | 16 | 5 | 0 |
| `tests` | 0 | 0 | 0 | 0 | 0 |
| `tests.helpers` | 0 | 3 | 0 | 0 | 0 |
| `tests.test_m1` | 0 | 24 | 0 | 1 | 0 |
| `tests.test_m1b` | 0 | 28 | 0 | 0 | 0 |
| `tests.test_m2` | 0 | 10 | 0 | 2 | 0 |
| `tests.test_mcp_smoke` | 0 | 1 | 0 | 3 | 0 |
| `tests.test_store_lock` | 0 | 6 | 0 | 3 | 0 |

## Graph

```mermaid
graph LR
  conftest["conftest"]
  host_main["host_main"]
  serve_mock["serve_mock"]
  src["src"]
  src_audit["src.audit"]
  src_backend["src.backend"]
  src_fsops["src.fsops"]
  src_gateway["src.gateway"]
  src_host["src.host"]
  src_mcp_client["src.mcp_client"]
  src_policy["src.policy"]
  src_protocol["src.protocol"]
  src_schema["src.schema"]
  src_store["src.store"]
  tests["tests"]
  tests_helpers["tests.helpers"]
  tests_test_m1["tests.test_m1"]
  tests_test_m1b["tests.test_m1b"]
  tests_test_m2["tests.test_m2"]
  tests_test_mcp_smoke["tests.test_mcp_smoke"]
  tests_test_store_lock["tests.test_store_lock"]
  conftest --> src_audit
  conftest --> src_backend
  conftest --> src_gateway
  conftest --> src_policy
  conftest --> src_store
  host_main --> src_host
  src_gateway --> src_fsops
  src_gateway --> src_policy
  src_gateway --> src_schema
  src_host --> src_audit
  src_host --> src_backend
  src_host --> src_gateway
  src_host --> src_mcp_client
  src_host --> src_policy
  src_host --> src_protocol
  src_host --> src_schema
  src_host --> src_store
  src_policy --> src_schema
  tests_helpers --> src_gateway
  tests_test_m1 --> src_gateway
  tests_test_m1 --> src_schema
  tests_test_m1 --> src_store
  tests_test_m1 --> tests_helpers
  tests_test_m1b --> src_gateway
  tests_test_m1b --> src_policy
  tests_test_m1b --> src_store
  tests_test_m1b --> tests_helpers
  tests_test_m2 --> src_protocol
  tests_test_mcp_smoke --> src_mcp_client
  tests_test_store_lock --> src_store
```

## Edges

- `conftest` → `src.audit`
- `conftest` → `src.backend`
- `conftest` → `src.gateway`
- `conftest` → `src.policy`
- `conftest` → `src.store`
- `host_main` → `src.host`
- `src.gateway` → `src.fsops`
- `src.gateway` → `src.policy`
- `src.gateway` → `src.schema`
- `src.host` → `src.audit`
- `src.host` → `src.backend`
- `src.host` → `src.gateway`
- `src.host` → `src.mcp_client`
- `src.host` → `src.policy`
- `src.host` → `src.protocol`
- `src.host` → `src.schema`
- `src.host` → `src.store`
- `src.policy` → `src.schema`
- `tests.helpers` → `src.gateway`
- `tests.test_m1` → `src.gateway`
- `tests.test_m1` → `src.schema`
- `tests.test_m1` → `src.store`
- `tests.test_m1` → `tests.helpers`
- `tests.test_m1b` → `src.gateway`
- `tests.test_m1b` → `src.policy`
- `tests.test_m1b` → `src.store`
- `tests.test_m1b` → `tests.helpers`
- `tests.test_m2` → `src.protocol`
- `tests.test_mcp_smoke` → `src.mcp_client`
- `tests.test_store_lock` → `src.store`

## Entry points / orphans (10)

Модули без входящих рёбер (запускаемые, тесты или неиспользуемые):

- `conftest`
- `host_main`
- `serve_mock`
- `src`
- `tests`
- `tests.test_m1`
- `tests.test_m1b`
- `tests.test_m2`
- `tests.test_mcp_smoke`
- `tests.test_store_lock`

## Cycles

Циклов не обнаружено.

## External dependencies (8)

- `_winapi`
- `atexit`
- `ctypes`
- `difflib`
- `fnmatch`
- `http`
- `msvcrt`
- `requests`
