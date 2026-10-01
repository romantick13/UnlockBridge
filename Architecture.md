# 🔐 UnlockBridge — Architecture

UnlockBridge provides human-gated local tools to a browser-based AI chat.

The model proposes; the human decides.

> **Current tested integration:** `chat.z.ai` using GLM.  
> UnlockBridge does not claim compatibility with DeepSeek, Perplexity, Claude.ai,
> or other browser chat websites until a dedicated DOM adapter has been implemented
> and tested for that site.

Current version: v1.5 — routing guard, read-only MCP server, configuration
limits, and end-to-end call tracing.

**Security context**

The design is informed by multiple, distinct MCP risk classes:

- Filesystem-boundary failures, such as CVE-2025-68143 in `mcp-server-git`,
  where `git_init` accepted arbitrary filesystem paths before the tool was
  removed.
- Indirect prompt-injection and data-exfiltration flows, such as the GitHub MCP
  scenario demonstrated by Invariant Labs, where malicious issue content could
  influence an agent with access to private repository data.

These incidents are examples of different threat classes; they are not claimed
to be the same vulnerability or exploit chain.


## 1. Purpose

UnlockBridge is a bridge between an untrusted browser-based AI chat and local,
MCP-compatible tools.

The currently tested browser integration is `chat.z.ai` with GLM. Browser chats
from other providers are not automatically compatible: each website requires a
dedicated DOM adapter because message structure, streaming behavior, rendering,
and composer delivery differ by site.

UnlockBridge gives a browser-based model controlled access to local tools for:

- Reading files.
- Listing directories.
- Searching workspace content.
- Proposing file writes that require explicit human approval.

It is designed for browser chats that do not require an API key. It does not
provide a model, grant trust to the browser chat, or make an untested website
adapter supported.

### Core principle

The model is an untrusted planner. Prompts are not security boundaries.
Privileges are separated across independent components; every write passes
through a human gate, and every decision is recorded.

### Product contract

- **Reads:** workspace allowlist, deny-lists, and policy checks.
- **Writes:** a human gate by default, enforced by nine independent layers;
  see §5.
- **Code quality:** UnlockBridge is a lock, not a nanny. The project owner is
  responsible for reviewing, testing, and accepting model-proposed code.

## 2. System Diagram

```text
┌─────────────────────────────────────────────────────────────┐
│ BROWSER AI CHAT — UNTRUSTED                                 │
│                                                             │
│ Tested integration: chat.z.ai / GLM                         │
│ Other websites require a dedicated tested DOM adapter       │
│                                                             │                                                            │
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
│  adapters/parser.js (shared protocol parser)                │
│    - Site-specific DOM adapters are separate                │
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
│    - Proxy: trusted server manifest only; canonical name,   │
│      allowlist if set, readOnlyHint=true, deny write names  │
│    - `readOnlyHint` is defense-in-depth, not sole trust     │
│      decision; checks run at connect and every call         │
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
│    - allow_auto_approve: default FALSE; enabling it disables│
│      the normal human gate; isolated test data only         │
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
│  `readOnlyHint` is defense-in-depth metadata; trust also    │
│  depends on the expected local server manifest and policy   │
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
```

---

## 3. Data Flow: Lifecycle of a Call

1. The user inserts the contract — `skill.md` with a live nonce — into the chat
   and sets a task.
2. The model outputs a three-line `[mcp-call] {json} [/mcp-call]` block.
3. `content.js`, for the currently supported chat site, observes the response,
   waits for stabilization of cleaned text, and extracts a closed candidate block.
   The thinking chain is excluded; parsing starts after 2 seconds of silence,
   with one forced parse attempt after 90 seconds.
4. The strict parser accepts exactly one complete block with valid JSON, required
   fields, and an `args` object. Unterminated blocks wait for the streaming end;
   malformed JSON, multiple blocks, or missing fields are rejected.
5. `background.js` performs origin validation, rate-limit checks, nonce validation,
   duplicate detection, and sends the request through Native Messaging.
6. The host routes the request:
   - Gateway tools: `read_file`, `write_file`, `mkdir`, `stat`, `list_dir`,
     and `search`.
   - Whitelisted read-only server tools: MCP proxy, with a further guard check
     against the stored server manifest.
   - Everything else: denied.
7. Reads return immediately. `write_file` uses **2PC**:
   - `prepare_write`: budget pre-check → snapshot (`base_sha256`, `mtime`) →
     diff → transaction becomes `prepared`.
   - The model receives `awaiting_user_confirmation`, without a token or `tx_id`.
   - The popup displays the diff; the user chooses Apply or Reject.
   - `control_commit`: hash triage (`cur==base` → write; `cur==new` → recovery;
     `cur!=base` → conflict) and atomic write; or `control_reject`.
   - The model receives `committed`, `conflict`, or `rejected_by_user`.
8. The result is prefilled into the chat input; the user manually presses Send.
9. The model receives the result and either makes a next call or produces a final answer.

Every stage emits a trace event — S1…S10 extension-side and S4…S7 host-side —
to the ring buffer. A hung call therefore shows the exact stage at which it stopped.

---

## 4. Trust Boundaries

| Component | Status | Capabilities |
|-----------------------|--------------|--------------------------------------------|
| Chat page (z.ai etc.) | UNTRUSTED    | Display text only                          |
| Model (GLM/…)         | UNTRUSTED    | Write text blocks; read results            |
| content.js            | Semi-trusted | Parse DOM, deliver to background           |
| background.js         | TRUSTED      | Port, tokens, budgets, routing             |
| Popup                 | TRUSTED      | Confirmations, contract insert             |
| Python host           | TRUSTED      | Filesystem (via gateway/policy), MCP proxy |
| MCP server            | TRUSTED      | Read-only disk access under its own ACL    |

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

- Gateway tools accept only relative paths inside a named workspace. Absolute
  paths, drive prefixes, `..` components, ADS syntax, and disallowed Win32
  path forms are rejected before ACL or filesystem access.
- `read_many` is the sole exception: it accepts an absolute `workspace_root`
  only when it exactly matches a configured approved workspace root. Arbitrary
  absolute paths are denied.
- Live proof: absolute-path and `../` traversal attempts were both blocked, and
  the model documented the refusal.

**Against routing hijack**

- The MCP server is read-only: it exposes no write tools, so even direct MCP
  clients cannot write through it.
- The routing guard permits proxying only for tools in the trusted local server
  manifest. It enforces a canonical name (`[a-z0-9]`, max 64 characters),
  denies write-like names, requires `readOnlyHint=true`, and rechecks these
  conditions at connection time and for every call.
- When configured, `mcp_expected_tools` is an additional explicit allowlist.
- `readOnlyHint` is defense-in-depth metadata, not the sole trust decision.
  The trusted local server identity and the stored manifest/allowlist are also
  required.
- A regression test catches route-branch reordering that could send a
  write-like operation around the gateway.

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

**Auto-approval exception**

- `allow_auto_approve=false` is the default and the recommended production setting.
- Enabling `allow_auto_approve=true` explicitly weakens the main product
  contract: a write may proceed without interactive human review.
- This mode is for isolated automated tests with disposable data only, not for
  real projects or untrusted browser models.



---

## 6. Call Protocol (Brief)

Request (Model → Bridge):

```text
[mcp-call]
{
  "nonce": "hex16",
  "task_id": "task-1",
  "call_id": "call-N",
  "tool": "…",
  "args": { … }
}
[/mcp-call]
```

Response (Bridge → Model):

```text
[tool-result call_id=call-N]
status: ok
tool: … · path: …
<<<BEGIN DATA>>>
…content…
<<<END DATA>>>
```


**Tools:**

| Tool         | Route              | Notes                                                              |
|--------------|--------------------|--------------------------------------------------------------------|
| `read_file`  | gateway            | single read; `offset`/`length` in bytes for files >2 MiB           |
| `list_dir`   | gateway            | deny-filtered listing                                              | 
| `stat`       | gateway            | size, mtime_ns, sha256, binary sniff                               |
| `search`     | gateway            | regex with ReDoS guard                                             |
| `write_file` | gateway            | **full replacement only**, 2PC, human gate                         |
| `read_many`  | server (read-only) | batch ≤10 files, ≤1 MiB budget, absolute `workspace_root` required |
| `mkdir`      | gateway            | creates one directory level; human gate and task budgets apply     |

Format note: `[mcp-call]` brackets instead of triple backticks — backticks disappear during markdown rendering/copying; brackets survive both. Pretty (multi-line) JSON is the canonical block form.

`read_many` is the sole exception to the relative-path rule: it accepts an absolute `workspace_root` only to identify a configured and allowed workspace.
The supplied value must exactly match an approved workspace root; it is not a general-purpose absolute filesystem path.

---

## 7. Errors & Model Reaction

| Code                          | Retryable | Model reaction                 |
|-------------------------------|-----------|--------------------------------|
| INVALID_ARGUMENT              | Yes, once | Fix args, repeat               |
| PAYLOAD_TOO_LARGE             | Yes       | Reduce limit / read in parts   |
| POLICY_DENIED                 | No        | Change plan                    | 
| REJECTED_BY_USER              | No        | Change plan                    |
| CONFLICT                      | Yes       | Re-read file, new prepare      |
| EXPIRED                       | Yes       | New prepare                    |
| MCP_TIMEOUT / MCP_UNAVAILABLE | Yes       | Repeat later                   |
| transport_lost                | —         | Tell owner to check the bridge |

---

## 8. Metrics & Status

At release v1.5:

- 91 `pytest` tests passing, plus JavaScript parser assertions.
- Trace stages: S0–S10 across the extension and Native Host.
- The E2E scenario was tested with GLM-5.3-Flash through `chat.z.ai` using the
  supported Firefox adapter.
- The tested scenario reads files, proposes writes, verifies results through
  `stat` / `sha256`, and restores project files through the bridge.
- Every tested write required human approval. Attempts to escape the configured
  workspace were blocked and documented by the model.

Current test status and later counts are available in CI and repository test output.

---

## 9. Scope Compared with Alternatives

| Category                 | UnlockBridge distinction                                                                                          |
|--------------------------|-------------------------------------------------------------------------------------------------------------------|
| IDE coding agents        | UnlockBridge is a browser-chat bridge with a separate local human gate; it is not an IDE agent or model provider. |
| Direct MCP write servers | UnlockBridge routes writes through 2PC, a reviewable diff, and explicit human approval.                           |
| Browser-control agents   | UnlockBridge lets a browser chat propose local operations; it is not an external agent that controls the browser. |
| Full agent platforms     | UnlockBridge targets a small local Windows + Firefox setup and does not require Docker for its own operation.     |

This is a difference in scope and trust model, not a claim that other tools are
inherently insecure or unsuitable.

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

