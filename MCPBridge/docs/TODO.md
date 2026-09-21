TODO.md 

TODO / Roadmap
M4.1 — Реальный AI-сайт (следующий)

Content script для конкретного сайта (ChatGPT / Claude / другой):

    ловит mcp-call блоки из ответов модели в DOM
    отправляет через background → host → gateway/MCP
    возвращает [tool-result] следующим сообщением
    confirmation через popup (как в моке)

Готово к старту: весь парсер, протокол, gateway уже работают.Нужно только: content_scripts в manifest + адаптер DOM конкретного сайта.

Выбор сайта: пользователь ещё не определился (ChatGPT / Claude / другой).
M5 — Hardening (когда-нибудь)
Задача	Приоритет	Сложность
Reparse point hardening (FILE_FLAG_OPEN_REPARSE_POINT)	Средний	Высокая
Delete + quarantine (корзина вместо unlink)	Средний	Средняя
PyInstaller .exe вместо run_host.cmd	Низкий	Низкая
Подписанное расширение (AMO)	Низкий	Средняя
Multiple workspaces	Низкий	Низкая
Hash-chain audit (tamper-evidence)	Низкий	Низкая
Search в отдельном процессе (ReDoS-изоляция)	Низкий	Средняя
MV3 event page (Firefox)	Низкий	Средняя
Известные проблемы
Проблема	Влияние	Workaround
Временный аддон слетает при рестарте Firefox	Нужно перезагружать	Load Temporary Add-on
Консольное окно от run_host.cmd	Косметика	PyInstaller в M5
CALL_TIMEOUT 30с для MCP-инструментов	LM Studio может не успеть	Увеличить до 180с
Один workspace	Только один проект	Добавить несколько в config
get_skill формат вывода	JSON.stringify (некрасиво)	Патч adapter.js (done)
Технический долг

     Unit-тесты для mcp_client.py (mock SSE)
     e2e-тест: mock chat → real host → real gateway → real file
     CI (GitHub Actions): pytest on Windows
     Type hints для всех публичных методов
     Docstrings для модулей
     Версионирование: теги в git

Проверить:

 Read по умолчанию везде, Write — по белым спискам каталогов (src/ — только через дифф-подтверждение, bin/obj/.git — никогда);
 Каждая запись = журналируемая транзакция (что, куда, чем вызвано — это наш FileLog, но для записей головы);
 Kill-switch одним жестом (панель/хоткей: «голова — руки прочь от диска»);
 Diff-before-write обязательный: голова показывает «было → стало» ДО применения — ровно наш режим диффов, только автоматом;
 И поверх всего — тот же Owner-gate: «го» на пакет = разрешение на батч операций, не на каждую строчку.


Что дальше (M5, не спешим)

     Sidebar-чат — панель управления в расширении (лог вызовов, confirm-очередь, health)
     Постоянный nonce — storage.local вместо ротации при рестарте
     Reparse-hardening, delete+quarantine, PyInstaller, signed extension
     Больше адаптеров сайтов — каждый = один файл по образцу zai.js
     ctx_read_many в скилле GLM — уже на сервере, осталось модель обучить

Что делаем по его рекомендациям (приоритезирую)

При публикации (M5+), до заявления о новизне:

     GitHub Code Search по его точным фразам: "prepare_write" "control_commit", "base_sha256" "cur_sha256" "new_sha256", "awaiting_user_confirmation" — это exact-phrase поиск, он находит даже непроиндексированное, потому что ищет по коду, а не по описаниям. Два поисковика по README пропустили бы.
     MCP-каталоги (Smithery, Glama, mcp.so) — 30 минут.
     Точные имена: MCPBridge, seenCallIds, hash triage — если где-то уже используются, узнаем и про брендинг-коллизию.

