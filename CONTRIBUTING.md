> Русская версия: [CONTRIBUTING_RU.md](CONTRIBUTING_RU.md)

# Contributing to UnlockBridge

Thank you for your interest in UnlockBridge.

This is a security-sensitive project: it connects an untrusted browser-based AI
chat to local tools and the filesystem. For that reason, high-quality artifacts,
reproducibility, and a clear threat model matter more than the number of Issues.

These guidelines are intended to make reproducible problems easier to investigate,
avoid spending contributors' time on speculation, and prevent regressions in the
security boundary.

> **In short:** include artifacts, describe the scenario, check the documentation,
> add tests for code changes, and never disclose vulnerabilities in public Issues
> or Pull Requests.

---

## What may be closed

**In short:** include artifacts, describe the scenario, check the documentation,
add tests for code changes, and never disclose vulnerabilities in public Issues
or Pull Requests.

Issues may be automatically closed by repository automation without further
investigation if they lack the required reproduction artifacts, do not contain
enough information to reproduce the problem, or are already answered in the
project documentation.

Security vulnerabilities must not be reported in public Issues. Follow the
reporting procedure in [SECURITY.md](SECURITY.md).

### Bug reports without artifacts

Messages such as “it does not work”, “I got an error”, or “the model did nothing”
without logs, traces, and reproduction steps cannot be diagnosed reliably.

Minimum requirements for a bug report:

- UnlockBridge version or commit hash.
- Windows, Python, and Firefox versions.
- Exact reproduction steps.
- Expected and actual results.
- The tail of `host_debug.log`.
- A `__dumpTrace()` export.
- The original `[mcp-call]` block, if the model produced one.

Security vulnerabilities must not be reported in public Issues. Follow [SECURITY.md](SECURITY.md).

### Feature requests without a problem statement

Do not start with only a proposed implementation:

```text
Add Chrome support.
Add tool X.
Add automatic approval.
```

Describe the task and constraints first:

```text
I use <scenario>.
I need <outcome>.
The current workflow does not work because <reason>.
Relevant constraints and risks: <data / workspace / trust boundary>.
```

The maintainer may propose a different implementation or reject the feature if it
conflicts with the project's security model.

Before opening a feature request, check [TODO.md](TODO.md). Some features may
already be on the roadmap, while others are intentionally not supported because
they weaken the human gate or introduce disproportionate risk.

### Questions already answered by the documentation

Before opening an Issue, check:

- [README.md](README.md) — installation, quick start, and troubleshooting.
- [ARCHITECTURE.md](ARCHITECTURE.md) — architecture, protocol, and trust boundaries.
- [SECURITY.md](SECURITY.md) — threat model, attack vectors, and residual risks.
- [CONFIG_MAP.md](CONFIG_MAP.md) — configuration and runtime-file ownership.
- [TODO.md](TODO.md) — roadmap and planned features.

An Issue whose answer is already documented may be closed with a link to the
relevant section.

### Security discussions without a threat model

The question “what if an attacker does X?” is not sufficient for a security issue
or design change.

Read [SECURITY.md](SECURITY.md) first. If your scenario is not covered, describe:

- The attacker and their capabilities.
- The entry point.
- The preconditions.
- A step-by-step exploitation scenario.
- The expected impact.
- Why the existing protection layers do not prevent the attack.
- A PoC, test case, or minimal example, if available.

A reproducible new attack or an uncovered trust boundary is especially valuable.

### Off-topic and non-constructive content

Issues and Pull Requests must be related to UnlockBridge: its code, documentation,
tests, architecture, security, or roadmap.

Insults, spam, political or religious disputes, and discussions without
verifiable technical content may be closed or removed.

---

## 🐛 Bug report: required template

Copy this template into a new Issue and fill in all applicable fields.

```markdown
## Environment

- Windows version:
- Python version: output of `python --version`
- Firefox version:
- UnlockBridge version:
- Git commit hash:
- Adapter/site: `chat.z.ai` / GLM, or another tested adapter:
- MCP server status:
- `MCP_REQUIRE_TOKEN` value:

## What I did

Exact reproduction steps:

1.
2.
3.

Example:

1. Started `.\start_server.cmd`.
2. Loaded `mcpbridge/ext/manifest.json` through `about:debugging`.
3. Inserted the contract through the UnlockBridge popup.
4. Sent: `Read the first 500 bytes of README.md.`
5. The model returned an `[mcp-call]` block with `call_id: "call-1"`.

## Expected result

Describe the expected behavior.

Example:

```text
The read result is inserted into the browser chat input field.
```

## Actual result

Describe the observed behavior.

Example:

```text
No result appeared. The popup showed connected. The MCP server was running.
```

## Artifacts

### 1. `host_debug.log`, last 30 lines

```powershell
Get-Content mcpbridge\host_debug.log -Tail 30
```

Paste the output here:

```text
...
```

### 2. Extension trace

Open:

```text
Firefox → about:debugging → Inspect → background → Console
```

Run:

```javascript
copy(JSON.stringify(await __dumpTrace(), null, 1))
```

Paste the resulting JSON here:

```json
{}
```

### 3. Model output

Paste the exact `[mcp-call]` block produced by the model, if one was produced:

```text
[mcp-call]
...
[/mcp-call]
```

## Additional context

Include screenshots, relevant configuration fragments with secrets removed, or
any recent changes to the environment.
```

> ⚠️ Before posting, remove secrets: bearer tokens, absolute paths containing
> personal information, `.env` contents, keys, passwords, private source files,
> and any personal data.

---

## 🔒 Reporting security vulnerabilities

**Do not publish security vulnerabilities in public Issues, Discussions, or Pull Requests.**

Use the procedure described in [SECURITY.md](SECURITY.md).

Where possible, include:

- Vulnerability type.
- Affected version, tag, or commit.
- Affected files and functions.
- Preconditions.
- Step-by-step reproduction scenario.
- Minimal proof of concept.
- Expected impact.
- Suggested mitigation, if available.

Public disclosure before a fix has been coordinated may put project users at risk
and make coordinated disclosure more difficult.

---

## 💡 Feature requests

A feature request should describe a problem, not only a preferred technical
solution.

A useful request answers these questions:

```markdown
## Problem

What specific workflow is currently impossible or inconvenient?

## Desired outcome

What result does the user need?

## Constraints

Which platform, browser, workspace, trust-boundary, or security constraints matter?

## Security impact

Would the feature weaken the human gate, workspace isolation, token isolation,
auditability, budgets, or routing policy?

## Alternatives considered

Which workarounds have already been tried, and why are they insufficient?
```

Not every feature request will be accepted. A feature may be rejected if it:

- Weakens mandatory human approval.
- Gives the model a bypass path to filesystem writes.
- Increases the risk of secret leakage.
- Requires unverified trust in browser DOM or an external MCP server.
- Does not have a sufficiently clear user scenario.
- Adds permanent maintenance cost without enough benefit.

Examples of intentionally restricted or postponed features include:

- `delete` and `move` — a separate risk tier and confirmation model.
- `allow_auto_approve=true` — isolated test data only; not a production mode.
- CORS wildcard `["*"]` — prohibited.
- Untested browser adapters — not considered supported.

---

## 🧭 Project philosophy

Please read these principles before contributing:

1. **The model is an untrusted planner.**  
   A prompt is not a security boundary.

2. **The human is the final authority for writes.**  
   Changes that weaken the human gate are rejected by default.

3. **UnlockBridge is a lock, not a nanny.**  
   The project controls the path to the filesystem, but does not guarantee the
   quality, correctness, or security of code proposed by the model.

4. **Artifacts are more important than promises.**  
   Code without a reproducible scenario and tests is a hypothesis, not a finished patch.

5. **Fail closed is better than silent degradation.**  
   An unclear ACL, corrupted configuration, unknown tool, or policy violation must
   result in denial rather than an implicit allow.

6. **New capabilities require security review.**  
   “It is just a small change” is not sufficient justification for modifying
   security-sensitive components.

---

## 🔀 Pull Request rules

### Before opening a PR

1. Check whether an Issue or roadmap task already exists.
2. For security-sensitive changes, open an Issue with a design proposal first.
3. Do not include unrelated refactoring.
4. Do not add local files, secrets, database files, or debug logs.
5. Update the documentation if the protocol, configuration, tool surface,
   trust boundary, or user-visible behavior changes.

### One PR — one coherent task

One Pull Request should implement one bug fix, one feature, or one logically
coherent documentation update.

In the PR description, explain:

- Which problem the change solves.
- Why this approach was chosen.
- What changed in the trust boundary, policy, or protocol, if anything.
- Which tests were added or updated.
- Which risks or limitations remain.

### Tests are required

Run at least:

```powershell
pytest mcpbridge/tests
```

All tests must pass.

If the change affects the JavaScript parser, delivery engine, popup workflow, or
DOM adapter, add or update the relevant JavaScript assertions or test harness.

If the change affects:

```text
gateway
policy
path guard
routing guard
store
transaction state machine
token handling
ACL
workspace validation
```

tests must cover both the successful path and policy-denial paths.

### Security-sensitive changes

Changes to the following components require an Issue with an agreed design
proposal **before** opening a Pull Request:

```text
gateway.py
policy.py
host.py routing logic
path validation
symlink / junction handling
store.py and transaction state transitions
commit / reject controls
token handling
ACL behavior
Native Messaging boundary
browser adapter trust assumptions
```

The Issue must describe:

- The threat model.
- Existing behavior.
- The proposed change.
- Possible bypass scenarios.
- Negative tests.
- Rollback or migration strategy, if applicable.

### Style and documentation

- Comments and internal operational documentation are written in Russian.
- Public README, Architecture, and Security documentation are maintained in
  English; Russian versions must preserve technical identifiers and section numbers.
- Do not translate file names, APIs, configuration keys, MCP tools, error codes,
  trace stages, or JSON fields.
- Use terminology consistently: `workspace`, `human gate`, `Native Host`,
  `routing guard`, `prepared transaction`, `commit token`, `readOnlyHint`.

### Dependencies

Do not add a new dependency without prior discussion.

Current minimum verified dependency set:

```text
fastapi
uvicorn
sse-starlette
pyyaml
requests
```

An Issue or PR that proposes a new dependency must explain:

- Why it is needed.
- Why the task cannot be solved with the standard library or existing dependencies.
- Security and supply-chain impact.
- License.
- Size and runtime impact.
- What happens if the dependency is unavailable or compromised.

---

## PR checklist

Before submitting, verify:

```markdown
- [ ] The PR addresses one coherent task.
- [ ] I checked README, ARCHITECTURE, SECURITY, and TODO.
- [ ] I did not add secrets, tokens, local configuration files, SQLite databases, or logs.
- [ ] I added or updated tests.
- [ ] `pytest mcpbridge/tests` passes.
- [ ] I updated the documentation if I changed the protocol, configuration, tools, or behavior.
- [ ] The security-sensitive change was discussed in an Issue first.
- [ ] I described the risks, limitations, and verification method.
```

Thank you for contributing to UnlockBridge.

