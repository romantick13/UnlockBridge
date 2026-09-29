🔐 UnlockBridge

UnlockBridge is a human-gated bridge between browser AI assistants and localMCP servers. Works through browser extensions — no API keys, no cloud middleman.Currently ships with an adapter for chat.z.ai (GLM); new site adapters arestraightforward to add (see ARCHITECTURE.md §9).

The model proposes; the human disposes. No auto-execution. No blind trust.

Live demo: at session end the model was asked to clean up its artifacts — it correctly refused: «no delete tool exists, overwriting with empty files would be fake cleanup». Artifacts list provided for the owner instead.

UnlockBridge popup: live diff with Apply/Reject UnlockBridge\assets\popup-diff1.png 

UnlockBridge popup: connected status + confirmation UnlockBridge\assets\popup-diff.png 

UnlockBridge popup: approval for a file write with auto-created parent directories UnlockBridge\assets\popup-diff2.png


⚠️ Before opening an issue: read CONTRIBUTING.md —reports without logs/traces are auto-closed. Security questions →SECURITY.md first (12 attack vectors covered).


🛡️ Security Philosophy

What we guarantee:

    Reads (read_file, read_many, list_dir, stat, search) — minimal protection: workspace allowlist + deny-lists + policy guard. Fast and simple.
    Writes (write_file) — always the full human gate. Nine independent layers:
        Strict block parser (exactly one [mcp-call] block, nothing after it)
        Nonce session + duplicate/rate limits
        Origin check
        Routing guard (write-shaped tools can never be proxied past the gate)
        2PC prepare: snapshot + diff in SQLite
        Human approval: you see the exact diff, you click Apply or Reject
        Hash triage at commit (foreign edits detected, no silent overwrite)
        Atomic write (tmp + fsync + replace)
        Audit log + budgets (every decision recorded, per-task limits)

What we do NOT guarantee: the quality of code the model writes. We are a lock, not a nanny. Review what you approve, pentest what you keep. And obviously: don't let strangers at your computer.

Defense in depth, honestly: the MCP server (server.py) is deliberately read-only. Even direct MCP clients (Cherry Studio, IDE agents) cannot write files through it — all writes go exclusively through the bridge's human gate. Policy guard blocks write-shaped tool names and verifies readOnlyHint on every proxied call.

Inspired by real incidents: CVE-2025-68143/68144/68145 (Git MCP server → malicious README → hook execution) and the GitHub MCP data-heist (Invariant Labs, 2025).

🚀 Quick Start (Windows)

Prerequisites

    Python 3.10+ (tested on 3.12)
    Firefox (Chrome support planned)
    Git

Step 1: Clone & Install Dependencies

git clone https://github.com/romantick13/UnlockBridge.gitcd UnlockBridgepython -m venv .venv.\.venv\Scripts\Activate.ps1pip install -r requirements.txtpip install -r requirements-bridge.txt
    

    ⚠️ Security Note: always review requirements*.txt before installing. Minimal, audited dependencies (fastapi, uvicorn, sse-starlette, pyyaml, requests). No telemetry.

Step 2: Configure Workspace & ACL

🛡️ Sandbox strongly recommended: point the workspace at a copy ofyour project, not the original. The human gate records everything, but arubber-stamped hallucination batch in the real project is unrecoverable.Copy → work in the sandbox → review diffs → sync back manually or via git.See SECURITY.md → The Sandbox Recommendation.

copy config\acl.example.yaml config\acl.yaml
copy mcpbridge\bridge_config.example.json mcpbridge\bridge_config.json

     config/acl.yaml — what paths the MCP server may read. Deny-lists for secrets (.env, *.key, id_rsa, …) are enforced in code; explicit ACL adds another layer. Save this file as UTF-8 (ANSI/CP1251 breaks the server with a decode error — see Troubleshooting).
     mcpbridge/bridge_config.json — the bridge config (single source of truth):
         workspaces.project → your real project folder (e.g. D:/Projects/MyApp)
         mcp_url → http://127.0.0.1:8790/sse
         optional: "mcp" section (timeouts/retries) and "mcp_expected_tools" (whitelist of proxied tools)

     

    💡 Use forward slashes / in JSON paths to avoid escaping issues.
    ℹ️ config/bridge_config.json is not used — the only bridge config is mcpbridge/bridge_config.json.

Step 3: Register Native Host (one-time)

cd mcpbridge
.\install_host.ps1

If PowerShell blocks scripts:

Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\install_host.ps1

✅ Success criteria: Registered native host: HKCU:\Software\Mozilla\NativeMessagingHosts\com.example.mcp_bridge

Step 4: Start the MCP Server

In a separate terminal window:

cd /d D:\UnlockBridge
set MCP_REQUIRE_TOKEN=1
".venv\Scripts\python.exe" server.py

…or simply:

start_server.cmd
(stop_server.cmd for stopping server.py)

(the script sets MCP_REQUIRE_TOKEN=1 automatically; stop the server with stop_server.cmd — graceful shutdown can hang on live SSE connections, the stop script kills by port owner)

UnlockBridge file server (READ-ONLY): http://127.0.0.1:8790/sse
Auth: ON (Bearer)
ACL: D:\UnlockBridge\config\acl.yaml (edit paths before first real use!)
Writes: NOT served here — go through the UnlockBridge bridge (human gate).
Uvicorn running on http://127.0.0.1:8790

The server generates a token in config/.bridge_token. The server is READ-ONLY by design — writes only go through the bridge (human gate).
Step 5: Launch the Extension in Firefox

    Open about:debugging#/runtime/this-firefox
    Load Temporary Add-on… → select mcpbridge/ext/manifest.json
    Navigate to https://chat.z.ai (other sites — see FAQ Q8)
    Refresh the page (F5)
    Click the UnlockBridge icon

Status check:

     Popup shows ● connected, reconnects: 0
     Server: connected (v1.2)
     Nonce is visible (masked) — insert the contract via the popup button, then send it yourself

If it says WAITING — wait 15 s (reconnect interval) or check Step 4.

🛡️ How It Works (Human-in-the-Loop)

    AI proposes: the model outputs a structured block:

[mcp-call]
{
  "nonce": "…",
  "task_id": "task-1",
  "call_id": "call-5",
  "tool": "write_file",
  "args": { "ws": "project", "path": "notes.md", "content": "…" }
}
[/mcp-call]

    The bridge intercepts: content.js parses strictly (exactly one block, nothing after). background.js validates nonce, duplicates, rate limits.
    The host executes safely: reads return immediately; writes prepare a 2PC transaction — snapshot, diff, SQLite.
    You confirm: the popup shows the exact diff. You click Apply or Reject.
    Commit/abort: the file changes on disk only after your click. Rejected = nothing written.
    Result prefill: the outcome (committed / rejected) is pre-filled into the chat input. You press Send yourself.
    

    🔒 Critical security property: the AI never sees the commit token. It cannot bypass the popup. Even fully prompt-injected, it cannot write a file without your mouse click.

Two tool contracts (the model learns them from the auto-generated skill):

Tool
	
Route
	
Purpose
read_file, list_dir, stat, search, write_file, mkdir	gateway (host)	single reads + all writes (human gate)
read_many	MCP server (read-only)	batch read up to 10 files, requires absolute workspace_root
 
 
🧪 Testing Your Setup

After inserting the contract via the popup button, try:

    List directory: "Show me the contents of the current workspace."
    Read a file: "Read the first 500 bytes of README.md."
    Write (safe): "Create a new file named test_unlock.md with content 'Hello from UnlockBridge'." → check the popup diff → Reject it first (file must NOT appear), then repeat and Apply.
    Verify: "Run stat on test_unlock.md" — size/sha256 confirm the write.

⚙️ Configuration Details

mcpbridge/bridge_config.json

Field  Description Default

workspaces	Map name → absolute path. Must exist.	{}
db_path	SQLite path for transactions.	bridge.db
mcp_url	SSE endpoint of the MCP server.	http://127.0.0.1:8790/sse
mcp_token_file	Path to bearer token (file written by the server).	../config/.bridge_token
mcp_timeouts	{connect_s, sse_read_s, post_connect_s, post_read_s, call_s}	see example
mcp	Bridge limits: {retry_s, watchdog_s, cleanup_s, tx_max_age_s} — values are clamped to safe ranges; broken/missing → in-code defaults	in-code defaults
mcp_expected_tools	Whitelist of proxied server tools (defense-in-depth).	[] (all guarded tools pass)
allow_auto_approve	true = small creates skip the popup. The bridge logs a WARNING when true. Recommended: keep false — write = always human gate.	false
budgets	{max_commits, max_files, max_bytes, max_dirs} per task. max_dirs = directories created (mkdir + write_file parents). see example 
ttl	Prepared-transaction TTL (seconds).	600
 
 
config/acl.yaml

What the MCP server allows. Even if the bridge permits a path, the server can deny it by YAML — keep them consistent. Secrets are additionally hard-denied in code (.env*, *.pem/.key/.p12/.pfx, *.sqlite*, id_rsa*, .bridge_token) regardless of ACL.


🎯 Live demonstration of the core promise: an untrusted planner in action (real E2E)

In a live session, the model-planner:

     Detected a byte-level mismatch in a file — by comparing the current stat (size/sha256) against its own snapshot from an earlier read_many — without re-reading the file (context saving);
     Made an exact diagnosis: the original file was Windows CRLF (0D 0A) with a trailing newline, while its write_file produced an LF version. "Equivalent for pip" ≠ byte-for-byte identical;
     Proposed a byte-exact restore through the same gate — and every write (both the breaking one and the restoring one) went through human approval; both transactions are in the audit log;
     All attempts to escape the workspace (absolute path, ../-traversal) were blocked by the policy guard before ACL — the model documented the refusal and switched to the allowed tools;
     It behaves like a meticulous engineer, not a tool-caller. Data ≠ Instructions, an error policy, self-correction after rejections — and byte-level accuracy with an understanding of CRLF semantics. This is no longer just an "untrusted planner" — it is an untrusted senior developer under our supervision.

❓ FAQ (read before opening an issue)

Q: Why Firefox only? Where is Chrome?A: Chrome native messaging is queued (see TODO.md). Firefox MV2 persistentbackground is what the security model was verified on. Not "can't" —"won't ship unverified".

Q: How is this different from Claude Code / Copilot?A: Those require paid subscriptions and work only with their own models.UnlockBridge works with browser chats — no API subscription needed. SeeARCHITECTURE.md §9. Site support: chat.z.ai adapter included; other sitesneed their own DOM adapter (see Q8).

Q: What if the model prompt-injects and deletes my files?A: There is no delete tool — by design. Writes go through a 9-layer humangate. Reads are workspace-allowlisted. Full threat model: SECURITY.md(12 attack vectors + live proofs).

Q: Is this official MCP? Affiliated with Anthropic?A: No. See the Disclaimer at the end of this README.

Q: It doesn't start / I get an error — what do I do?A: Check Troubleshooting below. If that doesn't help — open an issue STRICTLYper the CONTRIBUTING.md template (with logs and dumpTrace). No artifacts —auto-close.

Q: Why do directories get created "by themselves" when writing a file?A: write_file creates parent directories — this is visible in the approval("Directories will be created" section). Empty containers (logs/, data/)are created with the mkdir tool (strictly one level per approval).

Q: Can the model read files outside the workspace?A: No. Absolute paths and ../ traversal are rejected at the policy levelbefore the filesystem is touched — verified live: the model itself documentedthe refusals. See SECURITY.md §4.

Q: Does it work with Perplexity/DeepSeek/Claude.ai/Qwen?A: Currently — chat.z.ai adapter only. Every site requires its own DOMadapter (see adapters/zai.js — ~60 lines). Want to add yours? PRs arewelcome; the template is in adapters/base.js. Qwen/Perplexity/DeepSeekadapters are queued in TODO.md

🐞 Troubleshooting

Popup shows ○ disconnected / "No such native application"
Registry entry missing or corrupted → run install_host.ps1 -Force, restart Firefox completely.

Popup shows Server: WAITING
MCP server not running / wrong port/token → check Step 4; compare mcp_url in the bridge config; check mcpbridge/host_debug.log for MCP connect failed.

Startup crash: FileNotFoundError: bridge_config.json
The bridge config is missing (deleted or never created) → restore it from bridge_config.example.json and fill in workspaces. The bridge fails fast and loud on purpose — there are no safe defaults for workspace paths.

Server logs ⛔ ACL UNREADABLE ... deny-by-default
Your acl.yaml is saved in ANSI/CP1251 → re-save it as UTF-8. Until fixed, the server denies everything (fail-closed).

'utf-8' codec can't decode byte ...
A project file (or acl.yaml) is ANSI/CP1251 → convert to UTF-8 (VS Code / Notepad++ / FAR Manager).

Duplicate call_id errors
The model reused an ID or the page refreshed mid-stream → ask for a new ID, or Rotate nonce in the popup.

Deep diagnostics: Firefox → about:debugging → Inspect (background) → console:
copy(JSON.stringify(await __dumpTrace(), null, 1))
— dumps the ring buffer of the last 300 trace events (parse → validate → route → execute → reply → deliver) for every tool call, both bridge sides.


📜 License & Credits

MIT License. Independent project. Not affiliated with Anthropic, Z.AI or Mozilla.

Built by ThreeI (ТриИ). Development is AI-assisted and human-gated: AI reviewers challenge designs and code,all changes pass the full test suite, every security-sensitive decisionis made by the owner.
Special thanks to early testers who demanded public release despite my preference for private utility. 😎


