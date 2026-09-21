README.md 

MCPBridge

Локальный мост между AI-моделью в браузере (Firefox) и файловой системой / MCP-сервером.Модель видит инструменты, вызывает их через текстовый протокол, получает результатыследующим сообщением. Файловые операции проходят через транзакционный конвейерс diff-предпросмотром и подтверждением через UI расширения.
Компоненты
Компонент	Файлы	Назначение
Firefox Extension	ext/	Парсер mcp-call, trusted UI, confirmations
Native Host	host_main.py, src/host.py	Транспорт Firefox ↔ Python
Gateway	src/gateway.py	Политика, 2PC, budget, аудит
MCP Client	src/mcp_client.py	SSE-прокси к внешнему MCP-серверу
ContextBridge	D:\ContextBridge\	Qdrant + LM Studio + skills (внешний)
Быстрый старт
Предусловия

    Python 3.12+
    Firefox (последняя версия)
    (опционально) ContextBridge MCP-сервер на 127.0.0.1:8765
    (опционально) LM Studio на 127.0.0.1:1234
    (опционально) Qdrant на 127.0.0.1:6333

Установка

cd /d D:\MCPBridgepy -3.12 -m venv .venv.venv\Scripts\pip install pytest requests.venv\Scripts\python -m pytest tests -q        :: 54 passedpowershell -ExecutionPolicy Bypass -File install_host.ps1

Настройка

Отредактируй bridge_config.json:

{
  "workspaces": {
    "project": "C:\\путь\\к\\твоему\\проекту"
  },
  "db_path": "D:\\MCPBridge\\bridge.db",
  "mcp_url": "http://127.0.0.1:8765",
  "mcp_token": "токен_из_консоли_ContextBridge",
  "ttl": 600,
  "allow_auto_approve": true,
  "budgets": {"max_commits": 20, "max_files": 50, "max_bytes": 5242880}
}

Запуск моста

    Запусти ContextBridge (если используется MCP): python D:\ContextBridge\mcp_server.py
    Firefox → about:debugging#/runtime/this-firefox
    Load Temporary Add-on → выбери D:\MCPBridge\ext\manifest.json
    Кликни иконку MCP Bridge на панели → «Открыть мок-чат»

После перезапуска Firefox временный аддон слетает — это нормально для дев-режима.
Просто снова Load Temporary Add-on.
Использование

Модель (в мок-чате ты играешь её роль) отправляет сообщение с блоком:

```mcp-call
{"nonce":"из_первого_сообщения","task_id":"task-1","call_id":"call-1",
 "tool":"read_file","args":{"ws":"project","path":"src/main.py"}}
```


Ответ приходит как `[tool-result]` следующим сообщением.

**Инструменты (9):**

| Инструмент | Источник | Args |
|-----------|----------|------|
| `list_dir` | Gateway | `ws, path` |
| `read_file` | Gateway | `ws, path, offset?, limit?` |
| `stat` | Gateway | `ws, path` |
| `search` | Gateway | `ws, path?, pattern` |
| `write_file` | Gateway | `ws, path, content` |
| `search_context` | MCP | `query, framework?, limit?` |
| `list_skills` | MCP | — |
| `get_skill` | MCP | `name` |
| `summarize_with_local` | MCP | `text` |

**Файловые операции (Gateway):**
- `read_file` — до 200 строк, до 256 KiB, постранично (offset/limit)
- `write_file` — новый файл ≤64 KiB → auto-commit; иначе → diff → подтверждение в popup
- `search` — regex по workspace, до 50 совпадений
- `stat` — size, mtime, sha256, binary-флаг

**MCP-инструменты (ContextBridge):**
- `search_context` — семантический поиск по Qdrant (доки .NET10, Avalonia 12)
- `list_skills` / `get_skill` — официальные инструкции
- `summarize_with_local` — сжатие через LM Studio (локальная модель)

## Примеры

### Чтение файла

```mcp-call
{"nonce":"NONCE","task_id":"t1","call_id":"c1","tool":"read_file",
 "args":{"ws":"project","path":"src/main.py","offset":0,"limit":100}}
```

### Запись нового файла (auto-commit)

```mcp-call
{"nonce":"NONCE","task_id":"t1","call_id":"c2","tool":"write_file",
 "args":{"ws":"project","path":"new_file.py","content":"print('hello')\n"}}
```

### Перезапись существующего (diff + confirmation)

```mcp-call
{"nonce":"NONCE","task_id":"t1","call_id":"c3","tool":"write_file",
 "args":{"ws":"project","path":"src/main.py","content":"# updated\n"}}
```

→ в чате `awaiting_user_confirmation`
→ бейдж "1" на иконке расширения
→ popup → diff → «Применить» / «Отклонить»

### Поиск по документации

```mcp-call
{"nonce":"NONCE","task_id":"t1","call_id":"c4","tool":"search_context",
 "args":{"query":"Avalonia button styling","framework":"avalonia12"}}
```

## Безопасность

- **Confirmation token** — живёт только в background.js, никогда не попадает на страницу
- **Two-phase commit** — файл пишется атомарно (tmp+fsync+os.replace), потом статус
- **Hash-триаж** — если файл изменился между prepare и commit → conflict, чужие данные не затираются
- **Budget** — max_commits, max_files, max_bytes на задачу
- **Deny-политика** — .env, .ssh, *.pem, .git и др. недоступны даже для чтения
- **Prompt injection** — содержимое файлов помечается как DATA, не исполняется

## Структура проекта


D:\MCPBridge
├── host_main.py              — точка входа native host
├── bridge_config.json        — конфигурация
├── com.example.mcp_bridge.json — manifest для Firefox
├── run_host.cmd              — лаунчер для Firefox
├── install_host.ps1          — регистрация в реестре Windows
├── ext/                      — Firefox extension
│   ├── manifest.json
│   ├── background.js         — trusted channel, токены, confirmations
│   ├── adapter.js            — парсер mcp-call, DOM-адаптер
│   ├── chat.js               — мок-чат (стриминг)
│   ├── mock.html             — мок-страница
│   ├── popup.html / popup.js — UI: статус, diff, подтверждения
├── src/                      — Python-пакет
│   ├── host.py               — native host: маршрутизация gateway/MCP
│   ├── gateway.py            — 2PC, policy, budget, tools
│   ├── mcp_client.py         — SSE-клиент к ContextBridge
│   ├── policy.py             — путь-резолвер, deny-правила, reparse points
│   ├── store.py              — SQLite WAL: транзакции, аудит
│   ├── audit.py              — JSONL события в SQLite
│   ├── backend.py            — LocalFS: read/write/list
│   ├── fsops.py              — atomic_write с retry
│   ├── protocol.py           — framing @I, 1MiB лимит
│   └── schema.py             — константы, TOOLSET
├── tests/                    — 54 pytest
│   ├── test_m1.py            — gateway core + crash recovery
│   ├── test_m1b.py           — blocking fixes: split, search, OSError
│   └── test_m2.py            — host через stdin/stdout, reconnect
└── docs/
    ├── README.md             — этот файл
    ├── ARCHITECTURE.md       — архитектура, протоколы, security
    ├── SUMMARY.md            — итоги, статусы, решения
    └── TODO.md               — роадмап, известные проблемы

 Reserved names закрыты: CON, NUL.txt, file.txt::$DATA, C::\file — всё в тестах. Deny case-insensitive — тоже.
 «committed == файл записан, никакого self-heal» — комментарий в control_commit прекрасен, и код ему соответствует: recovery по new_sha256, conflict по чужой правке, идемпотентный повторный commit.
 store.immediate() держит lock на всю файловую запись — сериализация commit'ов правильная, второго писателя в окно между триажем и replace не пустить.
 PermissionError в call() → POLICY_DENIED, а в commit → filesystem_error retryable — разные сценарии (политика ОС vs AV держит файл), маппинг осознанный.


## Troubleshooting

| Симптом | Причина | Фикс |
|---------|---------|------|
| Popup: `waiting for hello` | Host не запущен | Reload в about:debugging |
| `CONFIG_ERROR` | bridge_config.json битый | Проверь JSON: `Get-Content ... \| ConvertFrom-Json` |
| `timeout` на MCP-инструменте | SSE read timeout (был 15с < ping 30с) | Обновлён до 300с в mcp_client.py |
| `KeyError: 'ws'` | MCP-вызов без ws (для gateway) | MCP-инструменты не требуют ws |
| Мок: кнопка не работает | Старый popup.js / нет Reload | Reload + новая вкладка мока |
| Кириллица в output как \uXXXX | JSON.stringify вместо content | Патч adapter.js (kind=untrusted-data) |

