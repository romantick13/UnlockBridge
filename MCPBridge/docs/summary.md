summary.md 

Итоги MCPBridge v1.2

Что построено

Полный конвейер от AI-модели в браузере до локальной файловой системыи базы документации, с транзакционной безопасностью и подтверждениямичерез UI. Включая интеграцию с внешним MCP-сервером (ContextBridge).

Плюс: python_graph_builder.py — генератор docs/LLM_CONTEXT_GRAPH.md(модули, mermaid-граф, циклы, внешние зависимости) для скармливания LLM.
Вехи
Фаза	Статус	Описание
M1	✅	Gateway + SQLite (crash-recovery, injection, budget)
M2	✅	Native Messaging host (Windows, реестр, reconnect)
M3	✅	Мок-чат: полный цикл read/write/confirm
MCP	✅	SSE-клиент к ContextBridge: search_context, skills, summarize
Hard v1.2	✅	Allowlist auto-commit, budget pre-check, schema v3, tests/helpers
M4.1    ✅ — браузерный ИИ (GLM/Claude/любой) работает с локальными инструментами напрямую, через собственный Firefox-мост с security-моделью «модель недоверенна, владелец подтверждает».
M5	⬜	Hardening: reparse, delete, PyInstaller, signed extension

Ключевые решения

    Модель = недоверенный планировщик. Gateway — единственныйисполнитель с независимой политикой. Промпт — не защита.

    Токен подтверждения не покидает background.js. Страница чата(полу-доверенная) получает только model-проекцию. Расширение —единственный держатель control plane.

    Hash-триаж вместо self-heal. Committed = файл записан.Если файл изменился после commit — не трогаем (это пользовательскаяправка, не наша забота).

    SSE read timeout 300с. Изначально был 15с — меньше интервалапингов сервера (30с). Reader умирал молча между пингами.Поймано по таймингам в host_debug.log.

    Windows-only. Linux-ветка исключена по решению пользователя.reparse points (junctions) проверяются, полный харденинг — M5.

    Auto-commit = allowlist, а не только размер. Create ≤64 KiBкоммитится без клика только для .md/.txt/.log/.rst. Промпт-инъекциячерез read_file не может создать conftest.py / sitecustomize.py /.git/hooks/* без подтверждения пользователя.

    Бюджет проверяется на prepare, исполняется на commit. Исчерпан —prepare отказывает сразу (нет мёртвых кликов «Применить»).Переполняющий tx проходит с budget_warning и отменяется на commit —он финальная инстанция (и защита при гонке двух host-процессов).

    Схема v3: контент tx — временный. После финального статуса BLOBобнуляется, для бюджетной статистики хранится new_size. SQLite не умеетALTER COLUMN → миграция = rebuild таблицы; _assert_v3_shape ловитбитую миграцию на открытии, а не тихим IntegrityError в рантайме.

Найденные и исправленные баги
Баг	Симптом	Фикс
stat() без guard	FileNotFoundError на create	try/except в backend.py
Отсутствие "ws" в args	KeyError → timeout 30с	Валидация в gateway.call()
SSE read timeout 15с	Reader умирает между пингами	(15, 300) в mcp_client.py
Двойной /sse в URL	404 от MCP-сервера	auto-strip в MCPClient.init
CSP блокирует inline script	Кнопка мока мертва	Вынос в chat.js
Manifest без }	Firefox не грузит extension	JSON-валидатор в PowerShell
requests не установлен	MCP connect failed	pip install requests
_is_subpath case-sensitive	d:\docs обходит D:\Docs	os.path.normcase()
Auto-commit любых create	Инъекция может создать .py/.cmd без клика	Allowlist AUTO_CREATE_EXT в gateway
Budget отказ ПОСЛЕ клика	Юзер жал «Применить» в мёртвый tx	Pre-check на prepare + budget_warning
search.truncated врал	Лимит файлов → truncated: False	Флаг stopped_files
import test_m1 из test_m1b	Двойная загрузка модуля в pytest	tests/init.py + tests/helpers.py
new_content NOT NULL в v3-миграции	IntegrityError на каждом commit	Rebuild в _migrate_v3 + _assert_v3_shape
Фантомный \n в read_file	Последняя строка без \n получала \n от маркера	Маркер наследует наличие \n
stat ПОСЛЕ read в prepare	base_size/mtime могли не совпасть с base_sha256	stat → до read
Схема (кратко, v3)

tx: tx_id PK, task_id, call_id, token, ws, rel_path, abs_path,    kind(create|overwrite), base_sha256/size/mtime_ns,    new_content BLOB,      -- NULL после финального статуса (cleanup)    new_sha256, new_size,  -- бюджетная статистика живёт здесь    auto_ok,               -- ≤64 KiB create И расширение в allowlist    status(prepared|committed|rejected_by_user|conflict|expired|cancelled),    created_at, expires_at, committed_at

PRAGMA: journal_mode=WAL, synchronous=FULL, busy_timeout=10000.Миграции: user_version, _MIGRATIONS = {2: DDL, 3: rebuild+backfill}.Control-ответ: tx_id, token, diff, expires_at, budget_warning.

| Junction как КОРЕНЬ workspace пропускался | Policy.resolve проверял reparse только внутри; корень разворачивался resolve() до проверки | Проверка raw-пути до resolve (policy.init) — найдено тестом test_missing_root_reparse_still_fails |

Метрики

    Python: ~1600 строк (src/ + tests/ + python_graph_builder.py)
    JavaScript: ~500 строк (ext/)
    Тесты: 65 (22 + 37 + 6)
    Инструментов для модели: 9 (5 gateway + 4 MCP)
    Файлов в проекте: ~25
    Сессий ревью с AI: 4 + сессия хардинга (allowlist, budget, schema v3)
    Singleton-guard host (два живых процесса на одну базу) — в очереди

Ограничения v1.2

    Windows-only (Linux/POSIX не поддерживается)
    Временный аддон (слетает при перезапуске Firefox)
    run_host.cmd может показывать консольное окно
    Reparse points: обнаруживаются, но не харденятся (M5)
    Delete не реализован (v1.2 не включает)
    Один workspace (несколько — v1.3)
    Unit-тесты mcp_client.py (mock SSE) и e2e mock→host→gateway — в долге

    """Граница угроз v1.2: недоверенная модель и prompt injection.
    НЕ локальный конкурирующий процесс (reparse-hardening — M5).
    Инвариант развёртывания: workspace не содержит junction/symlink переходов.
    Отсутствующие корни workspace допустимы (создаются при первой записи);
    reparse point на корне — fail-fast."""
