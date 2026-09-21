UnlockBridge — Architecture

Компоненты

Часть	Роль	Технология

server.py	File-access MCP server (SSE, JSON-RPC)	FastAPI
bridge/host	Native messaging host, orchestration	Python
bridge/ext	Browser extension: adapters, popup	JS (Chrome/Firefox)
Поток данных (из живой системы)

Browser AI → adapter → native host → MCP server (ACL) → файлы                     ↑ popup: approve/deny (2PC) ↑

Границы доверия

    Браузерный ИИ — недоверенный: только через гейт
    Native host — доверенный: единственный, кто исполняет
    MCP-сервер — отдалённый: работает с файлами через ACL

