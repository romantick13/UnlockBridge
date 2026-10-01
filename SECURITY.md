# 🔐 UnlockBridge Security Policy

> Russian version: [SECURITY_RU.md](SECURITY_RU.md)

UnlockBridge is a human-gated bridge between an untrusted browser-based AI chat
and local filesystem tools.

The model may propose operations. It does not receive direct filesystem authority.
By default, every write is prepared, shown to a human as a diff, and performed
only after an explicit **Apply** decision.

This document describes the threat model, security boundaries, mitigations,
known limitations, and vulnerability-reporting process.

---

## Supported Versions

| Version | Supported |
|---|---:|
| v1.5.x | Yes |
| Earlier versions | No; upgrade to the latest release |

Security fixes are made against the current supported release line.

---

## Reporting a Vulnerability

**Do not report security vulnerabilities in public GitHub Issues, Discussions,
or Pull Requests.**

Use GitHub Private Vulnerability Reporting for this repository:

```text
Repository → Security → Advisories → Report a vulnerability
```

If private reporting is unavailable, contact the maintainer through the GitHub
profile and request a private reporting channel. Do not include exploit details
in a public Issue.

Please include, where possible:

- Vulnerability type.
- Affected version, tag, or commit hash.
- Affected files and functions.
- Preconditions.
- Step-by-step reproduction instructions.
- Minimal proof of concept.
- Expected security impact.
- Suggested mitigation, if available.

We aim to acknowledge reports within **7 days**. Credit may be included in the
changelog after a fix is released; anonymous credit is available on request.

GitHub supports private vulnerability reporting for repositories that enable the
feature, allowing maintainers to triage, request clarification, accept, or reject
a report before disclosure. [70][72]

---

## Security Model

### Core principle

> **The model is an untrusted planner. Prompts are not security boundaries.**
>
> Policy enforced in trusted code is the security boundary. File data is not
> treated as protocol instructions. The human is the final authority for writes.

### Product contract

- **Reads:** restricted by workspace allowlists, hard deny-lists, and policy checks.
- **Writes:** require explicit human approval by default and pass through multiple
  independent controls.
- **Code quality:** UnlockBridge is a lock, not a nanny. It does not establish
  that a model-generated change is correct, safe, or desirable.
- **Local-device trust:** the local OS, Firefox profile, Native Host, and physical
  access to the machine are assumed to be trusted.

### Write path: nine controls

A `write_file` operation passes through:

1. Strict parsing: exactly one complete `[mcp-call]` block.
2. Nonce session, duplicate suppression, and rate limits.
3. Browser origin validation.
4. Routing guard: write-like tools cannot bypass the gateway.
5. 2PC preparation: snapshot and diff stored before write.
6. Human review: the user explicitly chooses **Apply** or **Reject**.
7. Hash triage at commit: external changes create a conflict instead of a silent overwrite.
8. Atomic write: temporary file → `fsync` → replace.
9. Audit log and task budgets.

### Auto-approval exception

`allow_auto_approve=false` is the default and recommended configuration.

Setting `allow_auto_approve=true` explicitly weakens the main security contract:
a write may proceed without interactive human review. It is intended only for
isolated automated tests with disposable data, never for real projects or
untrusted browser models.

---

## Trust Boundaries

| Component | Trust level | Maximum capability |
|---|---|---|
| Browser chat page | Untrusted | Display text |
| Browser AI model | Untrusted | Produce text blocks; read delivered results |
| `content.js` | Semi-trusted | Parse site DOM; send candidate calls to background |
| `background.js` | Trusted | Own Native Messaging port, nonce, tokens, budgets, routing |
| Popup | Trusted UI | Show diffs, collect human decisions, insert contract |
| Python Native Host | Trusted | Enforce policy, operate gateway, proxy eligible MCP reads |
| MCP server | Trusted | Read-only filesystem access under its own ACL |

### Key security property

The model never receives the commit token or prepared transaction identifier
(`tx_id`). It cannot approve its own write:

- The approval path exists only in the trusted popup.
- Browser page JavaScript has no `browser.*` access through the extension's
  isolated-world boundary.
- A result is only prefilled into the chat composer; the user manually presses
  **Send**.

---

## Security Principles

1. **Model = untrusted planner**  
   Prompt engineering is not an authorization mechanism. Limits are enforced by
   `background.js`, `host.py`, gateway, and policy code.

2. **Data ≠ instructions**  
   File content is framed as untrusted data and is never accepted as a protocol
   command.

3. **Human in the loop by default**  
   Writes use 2PC and require an explicit popup decision.

4. **Deny by default**  
   Unknown tools, invalid paths, unreadable ACL files, and invalid policy states
   result in denial or loud failure, not an implicit allow.

5. **Defense in depth**  
   No single parser check, token, manifest property, or UI step is the sole
   control protecting a write.

6. **Fail closed over silent degradation**  
   Invalid security configuration must stop or restrict operation visibly.

---

## Sandbox Recommendation

**Use a copy of the project, not the original project, as the workspace.**

Recommended workflow:

```text
Project copy → sandbox workspace → model proposal → diff review → Apply/Reject
→ test → manual synchronization or Git merge into the real project
```

Configure both of the following against the sandbox copy:

- `workspaces.project` in `mcpbridge/bridge_config.json`.
- `read_allowed` in `config/acl.yaml`.

### Why this matters

Human approval proves that a user made and recorded a decision. It does not prove
that the decision was correct.

A sandbox limits the consequence of prompt injection, a model hallucination,
rubber-stamped approval, a misunderstood diff, or accidental work against the
wrong project. The worst case becomes “discard the copy and start again” rather
than “recover the original project.”

This is a recommendation rather than an enforcement mechanism, but it is the
single strongest operational mitigation available to most users.

---

## Attack Vectors

### 1. Prompt injection through file content

**Threat:** The model reads a file containing malicious or instruction-like text
and attempts to treat that content as an instruction.

**Mitigations:**

- Tool results use `<<<BEGIN DATA>>>` and `<<<END DATA>>>` framing.
- The response parser accepts exactly one valid `[mcp-call]` block.
- File data cannot extend the protocol through additional blocks.
- Hard deny rules and filtered directory/search output reduce exposure to secrets.
- Task budgets limit the scope of proposed operations.
- The skill instructs the model to treat file contents as data, not authority.

**Residual risk:** A model can still be influenced by malicious content. The human
gate and sandbox reduce the impact of that influence but do not make the model
reliable.

### 2. DOM manipulation and message spoofing

**Threat:** A malicious page, dynamic UI behavior, or DOM mutation attempts to
turn history or partial streaming output into an executable bridge command.

**Mitigations:**

- Messages present at page load are treated as history, not new commands.
- Candidate parsing waits for stability of cleaned text; reasoning/thinking panels
  are excluded.
- A stable message identifier is used across Svelte node recreation.
- Composite `nonce|call_id` deduplication prevents replay.
- The parser requires exactly one complete block with valid JSON and required fields.
- Nonce rotation includes a limited grace period.

### 3. Hidden edits during writes

**Threat:** A file changes between review and commit, or a model attempts to hide
changes from the reviewer.

**Mitigations:**

- 2PC prepares a file snapshot and a visible diff before a write.
- Hash triage at commit:
  - `cur == base` → write may proceed.
  - `cur == new` → recovery state.
  - `cur != base` → conflict; no silent overwrite or implicit rebase.
- Diff limits prevent the UI from rendering unbounded content:
  - Long lines are truncated at 8 KiB.
  - Total diff size is capped at 512 KiB.
- Writes use an atomic temporary-file → `fsync` → replace sequence.

### 4. Workspace escape

**Threat:** The model attempts `../` traversal, absolute paths, UNC paths, ADS,
symlinks, or junctions to access data outside an approved workspace.

**Mitigations:**

- Gateway tools accept only relative paths inside a named workspace.
- Absolute paths, drive prefixes, `..` components, ADS syntax, reserved Win32
  names, and trailing dot/space forms are rejected before filesystem access.
- Symlink and junction components fail closed before path resolution.
- The read-only MCP server applies realpath/subpath containment under its own ACL.
- `read_many` accepts an absolute `workspace_root` only if it exactly matches a
  configured approved workspace root; arbitrary absolute paths are denied.

### 5. Routing hijack: writes past the human gate

**Threat:** A write-capable MCP tool becomes reachable through the read-only proxy
path, routing branches are reordered, or tool metadata is misleading.

**Mitigations:**

- The bundled MCP server is read-only and exposes no write tools.
- Gateway tools, including `write_file` and `mkdir`, are routed by explicit
  tool-set membership and do not enter the proxy decision path.
- The proxy accepts only tools from the expected trusted local server manifest.
- Proxy tool names must match the canonical-name policy, pass a write-like-name
  deny rule, and have `readOnlyHint=true`.
- These checks run at MCP connection time and again for every proxied call.
- `mcp_expected_tools` can enforce a stricter explicit allowlist.
- `readOnlyHint` is defense-in-depth metadata, not the sole trust decision.
- Regression tests cover route-branch reordering and reintroduction of write tools.

MCP tool annotations are server-provided hints and should not be the only basis
for authorization; the policy combines them with trusted-server and allowlist
controls. [78][80]

### 6. Second-order prompt injection

**Threat:** Untrusted data returned by a tool influences later model planning.

**Mitigations:**

- Tool responses are labeled and framed as untrusted data.
- Task budgets bound the number and size of proposed changes.
- The human gate breaks automatic write execution.

### 7. ReDoS through search

**Threat:** A crafted regular expression consumes excessive CPU through catastrophic
backtracking.

**Mitigations:**

- Pattern length is limited to 256 characters.
- A nested-quantifier heuristic rejects common catastrophic patterns.
- Input is truncated to 8 KiB.
- Results are capped at 500 files and 50 matches.

**Residual risk:** Some exotic backtracking patterns may bypass simple heuristics.
A regex engine with hard timeouts is planned.

### 8. DoS through call volume

**Threat:** The model floods the bridge with calls or leaves many transactions pending.

**Mitigations:**

- Rate limits: 15 per task, 30 per tab, 60 per origin, and 100 global per
  30-minute window.
- A pending-transaction cap applies per task.
- Gateway calls have a 30-second timeout.
- MCP proxy calls use configurable timeouts.

### 9. Information leakage through logs or tool results

**Threat:** Local logs or returned tool data expose sensitive content.

**Mitigations:**

- `host_debug.log` is local and should be ignored by Git.
- The project contains no telemetry.
- Trace events contain metadata, status, and previews up to 120 characters, not
  full file contents.
- Secret deny rules restrict many known secret-file classes.

**Residual risk:** Tool output is intentionally delivered to the browser chat.
Once a model reads content, it may quote or transmit it in its response. Do not
allow a browser model to read sensitive workspace data.

### 10. Token compromise

**Threat:** An attacker obtains the MCP bearer token or accesses the server from
an unintended network origin.

**Mitigations:**

- The token is 256-bit: `secrets.token_hex(32)`.
- The server binds to `127.0.0.1` by default.
- LAN binding without token protection emits a loud warning.
- CORS fails closed: no configured origin means no ACAO headers.
- Token rotation: delete the token file, restart the MCP server, then restart
  the Native Host.
- DPAPI-protected token storage is planned.

### 11. Configuration poisoning

**Threat:** A malformed or hostile configuration silently disables protections.

**Mitigations:**

- An unreadable ACL causes explicit `deny-all`.
- Missing bridge configuration causes a loud startup failure; no unsafe workspace
  default exists.
- Configured limits are clamped to safe ranges.
- `retry_s=0` cannot create a busy loop; invalid negative values cannot suspend
  the worker indefinitely.
- `allow_auto_approve=true` produces a warning in the bridge log.

### 12. Encoding attacks and byte-level drift

**Threat:** ANSI/CP1251 decoding errors masquerade as data errors, or newline and
encoding transformations alter file bytes unexpectedly.

**Mitigations:**

- An unreadable ANSI-encoded ACL fails closed with an explicit error.
- File reads use an explicit decoding fallback: UTF-8 → CP1251 → replacement.
- `stat` exposes `sha256`, allowing byte-level verification.
- The E2E test detected and corrected a CRLF/LF mismatch through the standard
  human-gated write path.

**Residual risk:** Fallback decoding may produce replacement characters and cannot
restore the original byte sequence for arbitrary encodings.

### 13. Directory creation abuse

**Threat:** The model creates misleading directory trees, exhausts directory
budgets, or performs name squatting such as creating `src/utils.py/` so that
later writes to `src/utils.py` fail.

**Mitigations:**

- `mkdir` uses the same 2PC flow: visible diff → human approval → commit.
- `mkdir` creates only one directory level per approval; it does not implicitly
  create parent directories.
- `max_dirs` is separate from `max_files` and counts only committed directories.
  Rejected or conflicting transactions do not consume it.
- Parent directories created by `write_file` are an explicit exception:
  the forecast appears in the approval UI, is reserved against `max_dirs`,
  is limited to five per write, and is audited per level.
- Full path policy applies: workspace containment, Win32 validation, and
  symlink/junction fail-closed checks.

**Residual risk:** Name squatting can look legitimate. The skill documents it as
an anti-pattern, and the owner must review paths in the approval diff.

---

## Residual Risks

| Risk | Severity | Notes |
|---|---|---|
| OS-level compromise: rootkit, keylogger, compromised owner account | Critical | No application can protect against a fully compromised owner-level environment |
| Malicious extension in the same browser profile | Medium | Protection relies on browser extension isolation and trustworthy installed extensions |
| ReDoS with exotic patterns | Low | Heuristics mitigate common cases; hard regex timeouts are planned |
| Symlink or junction inside a workspace | Low | The bridge fails closed, but users with local filesystem control can create hostile layouts |
| Model guesses a secret path | Low | Hard deny blocks reads; some metadata or existence may still be inferable |
| Native Messaging abuse | Low | Mitigated by OS process isolation and a 1 MiB payload limit |
| Encoding artifacts | Low | Fallback decoding can produce replacement characters |
| Deliberate approval of harmful content | By design | The bridge proves that the decision was human and recorded; it cannot prove that the decision was wise |
| Directory name squatting | Low | The approval diff shows the path, but the owner must recognize the future collision risk |

---

## What UnlockBridge Does Not Protect Against

UnlockBridge is not:

- A defense against rootkits, hardware keyloggers, compromised OS accounts, or
  full owner-level compromise.
- Full-disk encryption. Use BitLocker, FileVault, or another OS-level solution.
- A data-loss-prevention system. Content read by the browser model can be included
  in the model's response.
- An antivirus or malware scanner.
- A substitute for code review, testing, backups, pentesting, or user training.
- A generic, complete MCP SDK client library. It is a security gateway with a
  deliberately limited tool surface.

---

## Production Hardening Checklist

Before using UnlockBridge with real project data:

- [ ] Start the server with `MCP_REQUIRE_TOKEN=1`. `start_server.cmd` does this automatically.
- [ ] Keep the MCP server bound to `127.0.0.1` unless you have a reviewed reason not to.
- [ ] Configure `config/bridge_origins.json` with a strict allowlist, or leave it
      empty for fail-closed CORS.
- [ ] Minimize `read_allowed` roots in `config/acl.yaml`.
- [ ] Keep `write_allowed` empty; the bundled MCP server is read-only.
- [ ] Verify deny rules cover sensitive locations and secret-file patterns.
- [ ] Restrict `config/.bridge_token` file permissions to the local owner.
- [ ] Keep `host_debug.log`, `bridge.db`, tokens, and local config out of Git.
- [ ] Run `git check-ignore -v` against local config and runtime files before pushing.
- [ ] Keep `allow_auto_approve=false`.
- [ ] Set `budgets.max_dirs` deliberately; every `mkdir` requires human approval.
- [ ] Use a sandbox copy, not the original project, as the workspace.
- [ ] Review every diff and test approved changes before synchronizing them into
      a primary branch.
