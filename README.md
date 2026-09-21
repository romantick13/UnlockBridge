UnlockBridge

    Give any browser AI safe, human-approved access to your local files.No API keys. No cloud. No copied prompts. The model proposes — the human disposes.

A local MCP file server (FileBridge) + a browser bridge (mcpbridge) that together let free web-based LLMs (chat.z.ai, DeepSeek, Perplexity, Qwen any chat) read and writelocal files — safely, through a human approval gate.
Why

Browser AIs are powerful — but blind. They cannot see your files, your documentation,your project structure. You copy-paste. They guess. They hallucinate.

UnlockBridge fixes this: your browser AI gets structured access to local filesthrough a security-hardened pipeline, while you stay in full control:

    Every write goes through a 2-phase commit: the model proposes a diff,you review it in a popup, you click "Apply" — or not.
    Every path is checked against a deny-by-default ACL before touching the disk.
    Budgets cap how much an autonomous agent can do even if it goes off the rails.

Works with any MCP-compatible client and any MCP-compatible server.
Components
Component	Role	Technology
server.py	File-access MCP server (SSE, JSON-RPC)	FastAPI
mcpbridge/	Native messaging host, 2PC gateway, policies	Python
mcpbridge/ext/	Browser extension: chat adapters, popup UI	JavaScript
Safety model
Layer	What it protects	How
ACL (server)	Paths	Deny-by-default; explicit read_allowed / write_allowed roots
2PC (bridge)	Write operations	prepare → diff → popup → commit; hash-triage (base/new/current)
Budgets (bridge)	Agent autonomy	max_commits / max_files / max_bytes per session
Auth (server)	Network	Optional Bearer token for LAN exposure
Auto-commit allowlist (bridge)	File types	Only new .md/.txt/.log/.rst ≤ 64 KiB auto-approved
Three budgets (why they exist)

    Looping agent — model calls read_file 500 times in a row; budget stops it.
    Drifting model — rewrites the same file 20 times; commit limit caps it.
    Indirect DoS — mass-reads large files; byte budget absorbs it.

Budgets are per-session (reset on bridge restart). Tune in bridge_config.json:

"budgets": { "max_commits": 50, "max_files": 100, "max_bytes": 1048576 }

Quick start (5 minutes)

1. Clone & install

git clone https://github.com/romantick13/UnlockBridge.git
cd UnlockBridge
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt -r requirements-bridge.txt

2. Configure ACL

copy config\acl.example.yaml config\acl.yaml

Edit config\acl.yaml — set your real paths:

disk_access:
  denied:
    - "C:\\Windows"
    - "C:\\Program Files"
    - "C:\\Program Files (x86)" 
    - "C:\\Users"
  read_allowed:
    - "D:\\Projects"           # ← what AI may READ
  write_allowed:
    - "D:\\Projects\\MyWorkApp"  # ← what AI may WRITE (keep narrow!)

3. Start the server (terminal A)

.venv\Scripts\python server.py

Expected: UnlockBridge file server: http://127.0.0.1:8790/sse
4. Start the bridge host (terminal B)

cd mcpbridge
..\.venv\Scripts\python host_main.py

5. Load the extension

Firefox: about:debugging → This Firefox → Load Temporary Add-on →
pick mcpbridge\ext\manifest.json
6. Test in your browser AI

Open any supported chat and ask:

     

    Read the file README.md from the project root.

Watch: popup shows the call → approve → result streams back into the chat.
Tools
FileBridge server (MCP)
Tool
	
Purpose
read_file	Read a file. Partial reads via offset/length for files > 2 MiB
read_many	Batch read up to 10 files, 1 MiB total budget, per-file ACL
write_file	Atomic write (tmp + fsync + os.replace)
 
 
mcpbridge (2PC gateway)

Tool
	
Purpose
read_file	Bridge-side read (workspace policy, popup optional)
write_file	Bridge-side write (always 2PC + popup)
list_dir	Directory listing (deny-filtered)
search	Regex search across workspace (ReDoS-guarded)
stat	File metadata (size, mtime, sha256, binary sniff)
 
 

Server tools (ctx_*): search_context, read_file, write_file,
read_many, summarize_with_local, list_skills, get_skill.

Configuration
bridge_config.json (bridge)

{
  "workspaces": { "project": "D:\\YourProject" },
  "db_path": "D:\\UnlockBridge\\mcpbridge\\bridge.db",
  "mcp_url": "http://127.0.0.1:8790/sse",
  "mcp_token_file": "D:\\UnlockBridge\\config\\.bridge_token",
  "mcp_timeouts": { "connect_s": 15, "sse_read_s": 300,
                    "post_connect_s": 10, "post_read_s": 150, "call_s": 150 },
  "allow_auto_approve": false,
  "budgets": { "max_commits": 50, "max_files": 100, "max_bytes": 1048576 },
  "ttl": 600
}

allow_auto_approve: false — recommended default: every write needs
popup confirmation. Set true only for the auto-allowlist case
(new .md/.txt/.log/.rst ≤ 64 KiB).
Tiers (tune by trust level)
Scenario
	
max_commits
	
max_files
	
max_bytes
Cautious (new project)	10	20	256 KB
Standard	50	100	1 MiB
Trusted (long-running)	200	500	8 MiB
 
 
Architecture (summary)

Full details — see ARCHITECTURE.md.

Browser AI (untrusted)
      │  [mcp-call] blocks parsed by extension
      ▼
Firefox Extension ── popup: approve/reject ──┐
      │ Native Messaging (≤1 MiB)            │ 2PC + budgets
      ▼                                      ▼
Python Host ── routing ──┬── Gateway (2PC, ACL, deny-lists)
                         └── MCP proxy ──▶ MCP-compatible server
                                              │
                                              ▼
                                        Local files (ACL'd)

Testing

# Server smoke (requires server running):
.venv\Scripts\python tests\test_smoke.py

# Bridge full suite:
cd mcpbridge
..\.venv\Scripts\python -m pytest tests\ -v

Security notes

     Listens on 127.0.0.1 only. For LAN exposure: MCP_REQUIRE_TOKEN=1,
    token auto-generated at config\.bridge_token, restrict
    config\bridge_origins.json to your bridge origins.
     config/acl.yaml, .bridge_token, bridge_config.json, host_debug.log
    are git-ignored — never commit them.
     host_debug.log contains the content of your documents — it is a local
    debug artifact, never ship it anywhere.
     Windows junctions/symlinks inside workspaces are rejected (M5 hardening).
     ReDoS guard on search patterns (nested quantifiers rejected).

Disclaimer

UnlockBridge is not an official implementation of Model Context Protocol
and is not affiliated with Anthropic or the Linux Foundation. It provides a
security gateway for selected MCP-compatible tools and independent local
tool backends.
License

MIT — see LICENSE.



Русская секция — быстрый старт

Что это

Мост между браузерным ИИ (бесплатные чаты: chat.z.ai, DeepSeek, Perplexity)
и твоими локальными файлами. ИИ читает и пишет файлы — только после твоего
подтверждения в popup.

Установка (5 минут)

git clone https://github.com/romantick13/UnlockBridge.git
cd UnlockBridge
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt -r requirements-bridge.txt
copy config\acl.example.yaml config\acl.yaml
# ОТКРОЙ config\acl.yaml и подставь СВОИ пути (что можно читать/писать)
.venv\Scripts\python server.py        # терминал A — сервер
cd mcpbridge
..\.venv\Scripts\python host_main.py  # терминал B — мост
# Firefox: about:debugging → Load Temporary Add-on → mcpbridge\ext\manifest.json

Три уровня защиты

    ACL — пути жёстко ограничены (deny-by-default, C:\Users закрыт)
    2PC + popup — каждая запись через diff-подтверждение
    Бюджеты — лимиты автономности на сессию (50 записей / 100 файлов / 1 MiB)

Первый запрос

Открой чат (chat.z.ai и т.п.) и спроси:

     

    Прочитай файл README.md и перескажи, что это за проект

Подтверди вызов в popup — и модель ответит по твоим локальным данным.

