ARCHITECTURE.md 

MCPBridge v1.3.3 — Архитектурная сводка

1. Назначение

Мост между браузерными ИИ-ассистентами (работающими в чат-интерфейсах без API) и локальным MCP-сервером (ContextBridge), дающий ИИ доступ к инструментам: чтение/запись файлов, поиск по базе знаний, суммаризация — с многоуровневой защитой от недоверенной модели.

Ключевой принцип: модель — недоверенный планировщик. Промпт — не защита. Все полномочия разделены между независимыми компонентами.

2. Схема системы

┌─────────────────────────────────────────────────────────────┐
│ БРАУЗЕРНЫЙ ИИ (GLM-5.3 @ chat.z.ai / Claude / Perplexity /  │
│                 любой чат через clipboard или адаптер)      │
│                                                             │
│  Пишет: [mcp-call] {json} [/mcp-call]                       │
│  Читает: [tool-result call_id=…] … <<<BEGIN DATA>>> …       │
│          <<<END DATA>>>                                     │
└─────────────────────┬───────────────────────────────────────┘
                      │ (недоверенная сторона)
══════════════════════╪════════════════════════════════════════
                      ▼ (граница доверия)
┌─────────────────────────────────────────────────────────────┐
│ FIREFOX EXTENSION (доверенная сторона)                      │
│                                                             │
│  content.js (на странице чата)                              │
│    - MutationObserver: ловит ЗАВЕРШЁННЫЕ ответы модели      │
│    - Стратегия «все необработанные снизу вверх»             │
│    - reload-replay защита: существующие при загрузке =      │
│      история, не команды                                    │
│    - Пустышки (SPA-заготовки) НЕ помечаются handled         │
│                                                             │
│  adapters/parser.js (общий для всех сайтов)                 │
│    - STRICT: ровно один блок, ничего после                  │
│    - Два формата: [mcp-call] (markdown-safe) + ```mcp-call  │
│    - unterminated → ждать окончания стриминга               │
│    - 2+ блока / битый JSON / пропущенные поля → отказ       │
│                                                             │
│  background.js (единый владелец порта + токенов)            │
│    - Эксклюзивный native-messaging порт                     │
│    - Nonce-сессия, seenCallIds (FIFO cap 10k, replay-защита)│
│    - taskCalls (15 вызовов/30 мин на task)                  │
│    - per-tab доставка результатов (не broadcast)            │
│    - Экспоненциальный backoff реконнекта 1с→30с             │
│                                                             │
│  popup (доверенный UI)                                      │
│    - Diff-просмотр + кнопки «Применить»/«Отклонить»         │
│    - TTL-индикатор (⏰ истёк)                               │
│    - Бюджет-предупреждения (badge «B»)                      │
│    - MCP status (connected/WAITING) + health-сверка         │
│    - Clipboard-мост: «выполнить из буфера» / «скопировать»  │
└─────────────────────┬───────────────────────────────────────┘
                      │ Native Messaging (4B len + JSON, ≤1 MiB)
                      ▼
┌─────────────────────────────────────────────────────────────┐
│ PYTHON NATIVE HOST (доверенная сторона)                     │
│                                                             │
│  host.py — оркестратор                                      │
│    - Routing: gateway-инструменты ПЕРВЫМИ (анти-перехват)   │
│    - MCP-прокси (без правок) для серверных тула             │
│    - Фоновый воркер: коннект к MCP с retry 15с + watchdog   │
│    - Cleanup-поток: expired-tx старше суток                 │
│    - Health-сверка тула сервера при каждом коннекте         │
│                                                             │
│  gateway.py — 2PC для записи                                │
│    - prepare_write: budget pre-check → diff → insert tx     │
│    - control_commit: hash-триаж → atomic_write              │
│    - control_reject: статус rejected_by_user                │
│                                                             │
│  policy.py — граница угроз                                  │
│    - Workspace allowlist (MDC, TechDocTrans)                │
│    - Deny: .git/.ssh/.aws/.env/*.pem/*.key/*.db/*.sqlite    │
│    - Win32: RESERVED names, trailing dots, ::$DATA          │
│    - Junction/symlink: fail-fast на корне (raw-path check), │
│      отклонение внутри пути                                 │
│    - Auto-commit allowlist: .md/.txt/.log/.rst ≤64 KiB      │
│                                                             │
│  store.py — SQLite (WAL, FULL sync, busy_timeout 10s)       │
│    - Таблица tx: prepared→committed/rejected/conflict/      │
│      expired/cancelled                                      │
│    - new_content обнуляется при финале (schema v3)          │
│    - singleton-lock (PID-file) для эксклюзивного хоста      │
│    - Миграции: user_version, rebuild при schema-изменениях  │
│                                                             │
│  mcp_client.py — SSE-клиент к ContextBridge                 │
│    - Bearer на /sse И на /messages                          │
│    - Read timeout 300s (сервер пингует каждые 30с)          │
│    - is_dead() + on_error для watchdog хоста                │
│    - Своё соединение для cleanup-потока (sqlite thread-safe)│
└─────────────────────┬───────────────────────────────────────┘
                      │ HTTP SSE (localhost:8765)
                      ▼
┌─────────────────────────────────────────────────────────────┐
│ CONTEXTBRIDGE MCP-SERVER (FastAPI, собственный)             │
│ - ctx_search_context (RAG: dotnet10, avalonia12, qdrant)    │
│ - ctx_read_file / ctx_write_file (свой ACL, offset/length)  │
│ - ctx_read_many (пакетное чтение)                           │
│ - ctx_list_skills / ctx_get_skill                           │
│ - ctx_summarize_with_local (LM Studio)                      │
│ - Собственная авторизация: .bridge_token, CORS whitelist    │
└─────────────────────────────────────────────────────────────┘

3. Поток данных (жизненный цикл вызова)

1. Пользователь ставит задачу в чат
2. Модель (GLM/Claude) анализирует и выдаёт [mcp-call] {json} [/mcp-call]
3. content.js ловит ЗАКРЫТЫЙ блок после стабилизации стриминга (2с тишины)
4. strict-парсер: валидация формата, полей, args — один блок, никакой другой
5. background: origin-check → task-limit → nonce-check → duplicate-check
6. Native messaging → host → routing (gateway или ctx_* → MCP-сервер)
7. Для read/list/search/stat: сразу результат
8. Для write_file: 2PC
   а) gateway: prepare (budget pre-check, diff, insert tx, статус prepared)
   б) model: awaiting_user_confirmation (без token/tx_id!)
   в) extension: показывает diff в popup, юзер кликает «Применить»
   г) gateway: control_commit → hash-триаж (cur==new → recovery; 
      cur!=base → conflict; else → atomic_write tmp+fsync+replace)
   д) model получает committed / conflict / rejected_by_user
9. Result → в поле ввода сайта (prefill-only, юзер сам жмёт Send)
10. Модель читает результат → следующий вызов или финальный ответ

4. Границы доверия
Компонент
	
Статус
	
Что может
Чат-страница (z.ai и т.п.)	НЕдоверенная	Ничего. Только отображать текст
Модель (GLM/Claude/…)	НЕдоверенная	Писать текстовые блоки; читать результаты
content.js	Полу-доверенный	Парсить DOM, отправлять в background
background.js	ДОВЕРЕННЫЙ	Всё: порт, токены, бюджет, маршрут
popup	ДОВЕРЕННЫЙ	Всё: подтверждения записей, clipboard
Python host	ДОВЕРЕННЫЙ	Всё: файловая система, MCP
ContextBridge	ДОВЕРЕННЫЙ	Свои ACL, свои данные
 
 

Ключевое: модель не видит токен и tx_id. Страница не видит ничего из background. Page-JS не имеет доступа к browser.* (isolated world).
5. Многослойная защита
Против prompt-инъекции из файлов

     «Данные ≠ инструкции» в скилле
     Strict-парсер: только ровно один блок
     Инъекция через содержимое файлов не может изменить протокол, nonce, call_id

Против подмены сообщений (DOM-манипуляции)

     reload-replay: только новые сообщения после загрузки
     handled по element identity + дедуп по call_id
     strict-формат: подделать неявно нельзя
     Человек в цикле (prefill-only, ручной Send)

Против слишком активной модели

     TASK_CALL_LIMIT: 15 вызовов / 30 минут на task
     Бюджеты на запись: max_commits / max_files / max_bytes
     Бюджет pre-check на prepare + финальная инстанция на commit

Против записи с скрытыми правками

     2PC: diff показывается пользователю ДО commit
     Hash-триаж: base_sha256 vs cur_sha256 vs new_sha256
         cur==base → committed
         cur==new → recovery (crash после записи)
         cur!=base → conflict (чужая правка, не перезаписываем)

Против утечки секретов

     Deny-листы: .env, *.pem, *.key, id_rsa, credentials, *.sqlite, *.db
     RESERVED Win32-имена
     Проверка junction/symlink (на корне и внутри пути)
     Workspace allowlist — жёсткое ограничение путей

Против replay и повторов

     Nonce-сессия (ротация при рестарте расширения)
     seenCallIds: FIFO-cap 10k, глобальная уникальность call_id
     TTL 600s на prepared-tx, popup показывает «⏰ истёк»

Против деградации/сбоев

     Экспоненциальный backoff реконнекта (не DDoS сам себя)
     Watchdog MCP-соединения + health-сверка тулов
     _assert_v3_shape на старте: битая миграция = мгновенный отказ
     Cleanup-поток чистит expired-tx (своё SQLite-соединение)
     Audit log: все события в SQLite (call/prepare/commit/reject/…)

6. Протокол вызова (кратко)

Запрос (модель → мост):

[mcp-call]
{"nonce":"hex16","task_id":"task-1","call_id":"call-N","tool":"…","args":{...}}
[/mcp-call]

Ответ (мост → модель):

[tool-result call_id=call-N]
status: ok
tool: ctx_read_file · path: docs/handoff.md
<<<BEGIN DATA>>>
…содержимое…
<<<END DATA>>>

Инструменты:

     Серверные (по ACL): ctx_search_context, ctx_read_file, ctx_write_file, ctx_read_many, ctx_list_skills, ctx_get_skill, ctx_summarize_with_local
     Мост (gateway, 2PC): read_file, write_file, stat, list_dir, search

Выбор формата [mcp-call] вместо ```mcp-call`: triple-backtick исчезает при markdown-рендеринге и копировании; [mcp-call] выживает в обоих случаях. Это решало реальную проблему при clipboard-режиме.
7. Ошибки и реакция модели
Код
	
Retryable
	
Реакция модели
INVALID_ARGUMENT	да, 1 раз	исправить args, повторить
PAYLOAD_TOO_LARGE	да	уменьшить limit / читать частями
POLICY_DENIED	нет	сменить план
REJECTED_BY_USER	нет	сменить план
CONFLICT	да	перечитать файл, повторить
EXPIRED	да	новый prepare
MCP_TIMEOUT / MCP_UNAVAILABLE	да	повторить позже
transport_lost	—	сказать владельцу проверить мост
 
 
8. Метрики и статус

     Python: ~1700 строк (src/) + ~2000 строк тестов
     JavaScript: ~1100 строк (ext/)
     Тесты: 72 pytest + 17 JS asserts
     Битв: 4 reconnect-шторма (конфиг JSON / lock-зомби / missing workspace / IndentationError) — все пережиты и профиксены
     Боевых багов найдено: 12+ (включая junction-дыру v1.2, markdown-съедание fence, SPA-гонку пустышек, sqlite-thread-cleanup)
     Успешный e2e: GLM-5.3-Flash из chat.z.ai (без API, безлимитный) читает и пишет файлы проектов через мост

9. Отличия от аналогов

     Не «внешний агент управляет браузером» (WebBrain, Vessel, Comet — обратное направление)
     Не подписка на API (Claude/OpenAI API — платный лимит)
     Не Docker-требовательный
     Собственный security-слой: 2PC + hash-триаж + popup-подтверждение
     Работа с БЕСПЛАТНЫМИ браузерными чатами (chat.z.ai и любой другой с адаптером)
     Мульти-чат в одной сессии (per-tab delivery, global call_id)
     Живой оттестированный протокол с собственным форматом, выживающим markdown

