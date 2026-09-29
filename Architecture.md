🔐 UnlockBridge — Architecture

UnlockBridge — human-gated local tools for browser AI. The model proposes; the human disposes.

Current version: v1.5 (routing guard, read-only MCP server, config limits, full trace).

1. Purpose

A bridge between browser-based AI assistants (GLM, DeepSeek, Perplexity — browser-based chats without API keys) and local MCP-compatible servers. Gives AI access to local tools — file reading/writing, directory listing, search — with multi-layer protection against untrusted models.

Core principle: The model is an untrusted planner. Prompts are not security. All privileges are separated between independent components; every write goes through a human gate; every decision is recorded.

Product contract:

    Reads — minimal protection (allowlist + deny-lists + policy guard): fast and simple.
    Writes — always the full human gate, nine independent layers (see §5).
    We are a lock, not a nanny: quality of model-written code is the owner's responsibility.

2. System Diagram

┌─────────────────────────────────────────────────────────────┐
│ BROWSER AI (GLM @ chat.z.ai / DeepSeek / Perplexity —       │
│              browser-based chats via adapter, no API keys)  │
│                                                             │
│  Writes: [mcp-call] {pretty json} [/mcp-call]               │
│  Reads:  [tool-result call_id=…] … <<<BEGIN DATA>>> …       │
│          <<<END DATA>>>                                     │
└─────────────────────┬───────────────────────────────────────┘
                      │ (Untrusted side)
══════════════════════╪═══════════════════════════════════════
                      ▼ (Trust boundary)
┌─────────────────────────────────────────────────────────────┐
│ FIREFOX EXTENSION (Trusted side)                            │
│                                                             │
│  content.js (on chat page)                                  │
│    - MutationObserver → debounce 300ms → oldest-first scan  │
│    - Stub-safe: empty shells NEVER marked handled           │
│      (Svelte re-renders nodes; message id outlives element) │
│    - Stability watch on CLEANED text (thinking-chain        │
│      excluded) + one-shot forced parse after 90s            │
│    - Delivery engine: undelivered cache, retries,           │
│      lost-placeholder, markHandled only AFTER delivery      │
│    - TRACE: S1-scan/S1-parse/S2-exec/S8-back/S10-prefill    │
│      → ring buffer (300) in background, dump: _dumpTrace()  │
│                                                             │
│  adapters/parser.js (shared for all sites)                  │
│    - STRICT: exactly one block, nothing after               │
│    - Two formats: [mcp-call] (markdown-safe) + ```mcp-call  │
│    - unterminated → wait for streaming end                  │
│    - 2+ blocks / broken JSON / missing fields → reject      │
│                                                             │
│  background.js (sole owner of port + tokens)                │
│    - Exclusive native-messaging port                        │
│    - Nonce-session (storage, grace 5 min), seenCallIds      │
│      (composite nonce|call_id, FIFO cap 10k)                │
│    - Rate limits: 15/task, 30/tab, 60/origin, 100 global    │
│      per 30 min                                             │
│    - Per-tab result delivery (no broadcast)                 │
│    - Exponential backoff reconnect 1s→30s                   │
│                                                             │
│  popup (Trusted UI)                                         │
│    - Diff view + «Apply»/«Reject»                           │
│    - TTL indicator (⏰ expired)                              │
│    - Budget warnings (badge «B»)                            │
│    - MCP status (connected/WAITING) + health check          │
│    - Contract insert (skill.md with live nonce)             │
└─────────────────────┬───────────────────────────────────────┘
                      │ Native Messaging (4B len + JSON, ≤1 MiB)
                      ▼
┌─────────────────────────────────────────────────────────────┐
│ PYTHON NATIVE HOST (Trusted side)                           │
│                                                             │
│  host.py — orchestrator + ROUTING GUARD                     │
│    - Gateway tools FIRST (policy always wins)               │
│    - Proxy tools: canonical name check (a-z0-9, ≤64),       │
│      readOnlyHint MUST be true, write-hint names denied —   │
│      checked at connect AND at every call                   │
│    - mcp_expected_tools whitelist (if configured)           │
│    - Background worker: connect w/ retry (config) +         │
│      watchdog; cleanup thread for expired-tx                │
│    - TRACE: S4-recv/S5-route/S6-exec/S7-reply               │
│    - Config limits: clamp-validated, config-first,          │
│      in-code defaults (retry_s, watchdog_s, cleanup_s,      │
│      tx_max_age_s)                                          │
│                                                             │
│  gateway.py — 2PC for writes                                │
│    - prepare_write: budget pre-check → diff → insert tx     │
│    - control_commit: hash-triage → atomic_write             │
│    - control_reject: status rejected_by_user                │
│                                                             │
│  policy.py — threat boundary                                │
│    - Workspace allowlist (user projects)                    │
│    - Win32: RESERVED names, trailing dots, ::$DATA          │
│    - Junction/symlink: fail-fast on root, reject inside     │
│    - allow_auto_approve: default FALSE (contract: write     │
│      = always human gate)                                   │
│                                                             │
│  store.py — SQLite (WAL, FULL sync, busy_timeout 10s)       │
│    - tx: prepared→committed/rejected/conflict/expired       │
│    - new_content zeroed on final state (schema v3)          │
│    - singleton-lock (PID-file), migrations by user_version  │
│                                                             │
│  mcp_client.py — SSE client                                 │
│    - Bearer on /sse AND /messages                           │
│    - Phase timeouts from config (sse_read 300s)             │
│    - is_dead() + watchdog integration                       │
└─────────────────────┬───────────────────────────────────────┘
                      │ HTTP SSE (127.0.0.1:8790)
                      ▼
┌─────────────────────────────────────────────────────────────┐
│ MCP SERVER — server.py (READ-ONLY, v1.2)                    │
│                                                             │
│  Tools: read_file (+offset/length), read_many (batch ≤10,   │
│          ≤1 MiB budget, absolute workspace_root)            │
│  ALL tools carry annotations: {readOnlyHint: true}          │
│  write tools: NONE — writes only via the bridge (human      │
│  gate); even direct MCP clients cannot write                │
│                                                             │
│  ACL: deny-by-default (config/acl.yaml, UTF-8 required;     │
│       unreadable ACL = deny-all, fail-closed)               │
│  HARD-DENY in code: .env*, .pem/.key/.p12/.pfx,             │
│       .sqlite, id_rsa, .bridge_token                        │
│  CORS: fail-closed (empty whitelist = no ACAO headers at    │
│       all — no drive-by cross-origin reads)                 │
│  Auth: Bearer (MCP_REQUIRE_TOKEN=1), 256-bit token          │
└─────────────────────────────────────────────────────────────┘


---

## 3. Data Flow (Lifecycle of a Call)

1. User inserts the contract (skill.md with live nonce) into the chat and sets a task.
2. Model outputs a three-line `[mcp-call] {json} [/mcp-call]` block.
3. content.js catches the CLOSED block after text stabilization (2 s silence on cleaned text; thinking-chain excluded; one-shot forced parse after 90 s).
4. Strict parser: exactly one block, valid JSON, required fields, `args` object.
5. background.js: origin check → rate limits → nonce check → duplicate check → send via native messaging.
6. Host routing:
   - gateway tools (`read_file`, `write_file`, `stat`, `list_dir`, `search`) → gateway;
   - whitelisted read-only server tools → MCP proxy (third guard check against the stored manifest);
   - everything else → denied.
7. For reads: immediate result. For `write_file`: **2PC**:
   - a) `prepare_write`: budget pre-check → snapshot (base_sha256, mtime) → diff → tx `prepared`;
   - b) model receives `awaiting_user_confirmation` (no token, no tx_id);
   - c) popup shows the diff; user clicks Apply or Reject;
   - d) `control_commit`: hash-triage (`cur==base` → write; `cur==new` → recovery; `cur!=base` → conflict) → atomic write; or `control_reject`;
   - e) model receives `committed` / `conflict` / `rejected_by_user`.
8. Result is pre-filled into the chat input — user presses Send manually.
9. Model reads the result → next call or final answer.

Every stage leaves a trace event (S1…S10 extension-side, S4…S7 host-side) in the ring buffer — a hung call always shows exactly where it stopped.

---

## 4. Trust Boundaries

| Component | Status | Capabilities |
|---|---|---|
| Chat page (z.ai etc.) | UNTRUSTED | Display text only |
| Model (GLM/…) | UNTRUSTED | Write text blocks; read results |
| content.js | Semi-trusted | Parse DOM, deliver to background |
| background.js | TRUSTED | Port, tokens, budgets, routing |
| Popup | TRUSTED | Confirmations, contract insert |
| Python host | TRUSTED | Filesystem (via gateway/policy), MCP proxy |
| MCP server | TRUSTED | Read-only disk access under its own ACL |

**Key insight:** the model never sees the commit token or tx_id. The page sees nothing from background. Page-JS has no access to `browser.*` (isolated world). The model cannot approve its own write — the approve path lives in the trusted popup only.

---

## 5. Multi-Layer Protection

**Against prompt injection from files**

- "Data ≠ Instructions" enforced in the skill and by response framing (`<<<BEGIN DATA>>>…`).
- Strict parser: exactly one block; injected text cannot extend the protocol.
- Live proof: the model flagged an instruction-like line inside a README as data, not a command.

**Against message spoofing (DOM manipulation)**

- Reload-replay: messages present at load = history, never commands.
- Handled-keying by stable message id (survives Svelte node re-creation) + composite `nonce|call_id` dedup.
- Human in the loop: prefill-only, manual Send.

**Against runaway models**

- Rate limits: 15/task, 30/tab, 60/origin, 100 global per 30 min.
- Write budgets: max_commits / max_files / max_bytes, pre-checked on prepare and enforced at commit.
- Pending-transaction cap per task.

**Against hidden edits**

- 2PC: diff shown before commit.
- Hash triage: `cur==base` → commit; `cur==new` → recovery; `cur!=base` → conflict (no silent overwrite, no implicit rebase).

**Against secret leakage**

- Hard-deny in code on both sides: bridge policy (`.git/.ssh/.env/*.pem/*.key/*.db`…) and server (`*.pem/.key/.p12/.pfx/*.sqlite*`, `id_rsa*`, `.bridge_token`).
- Win32 traps: reserved names, ADS (`::$DATA`), trailing dots/space.
- Junction/symlink: fail-fast on raw path before resolution.
- Workspace allowlist: absolute-path containment.

**Against workspace escape**

- Policy guard: only relative paths inside a workspace; `:` and `./..` components rejected before ACL.
- Live proof: absolute path and `../`-traversal attempts were both blocked, and the model documented the refusal.

**Against routing hijack (writes past the gate)**

- Server is read-only: no write tools exist on it at all.
- Routing guard: canonical-name check + write-hint regex + mandatory `readOnlyHint`, evaluated at connect **and** at every call.
- `mcp_expected_tools` whitelist (optional, config).
- Regression test: reordering route branches is caught by the test suite.

**Against replay & duplicates**

- Nonce session with 5-min grace on rotation; composite dedup keys.
- TTL 600 s on prepared transactions; popup shows «⏰ expired».

**Against degradation / failures**

- Exponential backoff reconnect (no self-DDoS).
- MCP watchdog + reconnect with full state reset.
- Broken ACL/config = fail-closed (deny-all / loud crash), never silent degradation.
- Cleanup thread removes expired transactions (own SQLite connection).
- Audit log: every call, prepare, commit, reject in SQLite.

**Observability**

- Full call trace S1–S10 (extension) + S4–S7 (host): parse, validate, send, route, execute, reply, deliver — correlated by call_id.
- Ring buffer (300 events) survives crashes; dump via `__dumpTrace()`.
- host_debug.log: lifecycle of every call, config limits at start, thread crashes (threading.excepthook).

---

## 6. Call Protocol (Brief)

Request (Model → Bridge):

[mcp-call]
{
  "nonce": "hex16",
  "task_id": "task-1",
  "call_id": "call-N",
  "tool": "…",
  "args": { … }
}
[/mcp-call]


Response (Bridge → Model):

[tool-result call_id=call-N]
status: ok
tool: … · path: …
<<<BEGIN DATA>>>
…content…
<<<END DATA>>>


**Tools:**

| Tool | Route | Notes |
|---|---|---|
| `read_file` | gateway | single read; `offset`/`length` in bytes for files >2 MiB |
| `list_dir` | gateway | deny-filtered listing |
| `stat` | gateway | size, mtime_ns, sha256, binary sniff |
| `search` | gateway | regex with ReDoS guard |
| `write_file` | gateway | **full replacement only**, 2PC, human gate |
| `read_many` | server (read-only) | batch ≤10 files, ≤1 MiB budget, absolute `workspace_root` required |

Format note: `[mcp-call]` brackets instead of triple backticks — backticks disappear during markdown rendering/copying; brackets survive both. Pretty (multi-line) JSON is the canonical block form.

---

## 7. Errors & Model Reaction

| Code | Retryable | Model reaction |
|---|---|---|
| INVALID_ARGUMENT | Yes, once | Fix args, repeat |
| PAYLOAD_TOO_LARGE | Yes | Reduce limit / read in parts |
| POLICY_DENIED | No | Change plan |
| REJECTED_BY_USER | No | Change plan |
| CONFLICT | Yes | Re-read file, new prepare |
| EXPIRED | Yes | New prepare |
| MCP_TIMEOUT / MCP_UNAVAILABLE | Yes | Repeat later |
| transport_lost | — | Tell owner to check the bridge |

---

## 8. Metrics & Status

- Python: ~1,900 lines (`src/`) + ~2,400 lines of tests.
- JavaScript: ~1,500 lines (`ext/`).
- Tests: 79 pytest (all green) + JS parser asserts.
- Trace stages: S0–S10 across both bridge sides.
- E2E: GLM-5.3-Flash via chat.z.ai (free tier, no API key) reads, writes, verifies (stat/sha256) and restores project files through the bridge; all writes human-approved; workspace-escape attempts blocked and documented by the model itself.

---

## 9. Why Not Alternatives

| Solution                  | Why not                                                                                     |
|---------------------------|---------------------------------------------------------------------------------------------|
| Claude Code / Copilot     | Paid subscription; doesn't work with free browser chats                                     |
| WebBrain / Vessel / Comet | "External agent controls the browser" — opposite direction                                  |
| Full MCP SDK servers      | Require Docker/Python stack; we are a GUI app with browser AI                               |
| Direct MCP write servers  | No human gate — violates the core contract (see CVE-2025-68143/44/45, GitHub MCP data heist)|
| Docker-required stacks    | UnlockBridge is lightweight, local, no Docker needed                                        |

---

## 10. Roadmap

- ✅ v1.3 — 2PC write pipeline, three-layer security
- ✅ v1.4 — nonce sessions, budgets, delivery engine, full trace S1–S10
- ✅ v1.5 — routing guard, read-only MCP server, config limits, workspace_roots from config
- 🔲 Chrome native messaging (currently Firefox-only)
- 🔲 Streaming responses (real-time LLM output in popup)
- 🔲 Multi-workspace UI in popup
- 🔲 Delete/move tools (separate risk tier, dedicated confirmation)
- 🔲 Manifest pinning + NFKC name normalization (vault-grade hardening)
- 🔲 JS test harness for the delivery engine

---

## 11. Installation

See [README.md](README.md) — Quick Start in 5 steps.

## 12. Related Documents

- [README.md](README.md) — installation and quick start
- [SECURITY.md](SECURITY.md) — threat model
- [LICENSE](LICENSE) — MIT

