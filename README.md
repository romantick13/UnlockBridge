FileBridge — MCP file server with human-in-the-loop safety

Local MCP server exposing safe file operations to any MCP-compatibleLLM client (Cherry Studio, bridges, IDE agents).

    Forked from a private knowledge-bridge stack; the search/RAG layer wasintentionally removed — this is the file-access core.

Safety model

    ACL deny-by-default — explicit allowed roots, Windows case-insensitive
    Atomic writes — tmp → fsync → os.replace (no partial files on crash)
    Read limits — 2 MiB per call, partial reads via offset/length
    Batch reads — up to 10 files, 1 MiB total budget, per-file ACL check
    Optional Bearer auth — for LAN exposure (MCP_REQUIRE_TOKEN=1)

Quick start

pip install -r requirements.txtcopy config\acl.example.yaml config\acl.yaml   # then EDIT your pathspython server.py                                # http://127.0.0.1:8765/sse

Tools
Tool
	
Purpose
ctx_read_file	Read a file (partial reads via offset/length for files > 2 MiB)
ctx_read_many	Batch read up to 10 files, 1 MiB total budget
ctx_write_file	Atomic write (tmp + replace)
ctx_list_skills / ctx_get_skill	Optional instruction packs (if enabled)
 
 
Security

     Listens on 127.0.0.1 only. For LAN exposure: set MCP_REQUIRE_TOKEN=1,
    token auto-generated at config\.bridge_token, restrict
    config\bridge_origins.json to your bridge origins.
     config/acl.yaml and .bridge_token are git-ignored — never commit them.


**`requirements` установки для запуска на рабочей машине** (когда доедешь):

```powershell
cd D:\MCPServer
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt

«debug log содержит содержимое ваших документов».

