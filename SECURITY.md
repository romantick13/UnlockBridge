🔐 UnlockBridge — Security Policy / Политика Безопасности

UnlockBridge is a human-gated bridge between untrusted browser AI and trusted local filesystems. Every component is classified by trust level, and privileges are granted via the least-privilege principle.

UnlockBridge — гейт между недоверенным браузерным ИИ и доверенной локальной файловой системой. Каждый компонент классифицирован по уровню доверия, права выдаются по принципу наименьших привилегий.

Threat Model / Модель угроз

Core Principle: The model is an untrusted planner. Prompts are not security. Policy is security. Data is never instructions. Humans are the final authority for writes.

Ключевой принцип: Модель — недоверенный планировщик. Промпт — не защита. Политика — защита. Данные никогда не являются инструкциями. Человек — финальная инстанция для записей.

The contract / Контракт:

    Reads / Чтение — minimal protection: workspace allowlist + deny-lists + policy guard. Fast and simple.
    Writes / Запись — always the full human gate, nine independent layers (parser → nonce/dedup → origin → routing guard → 2PC prepare+diff → human → hash-triage → atomic write → audit+budgets).
    We are a lock, not a nanny / Мы — замок, а не нянька. Quality of model-written code is the owner's responsibility: review it, pentest it. Every approval is recorded in the audit log (tx_id, path, hashes, decision, timestamp) — / Качество кода модели — ответственность владельца: ревью, пентесты. Каждое подтверждение фиксируется в audit-логе (tx_id, путь, хеши, решение, время).
    Don't let strangers at your computer / Не пускайте к компу посторонних.

Trust Boundaries / Границы доверия

Component	Trust Level	Max Privileges
Chat page (z.ai, …) / Чат-страница	UNTRUSTED	Display text only / Только отображать текст
Model (any chat via adapter; currently GLM @ chat.z.ai) / Модель (любой чат через адаптер; сейчас GLM @ chat.z.ai) / UNTRUSTED / Write [mcp-call] blocks; read results / Писать блоки; читать результаты 
content.js (extension DOM)	SEMI-TRUSTED	Parse DOM, deliver to background
background.js (extension)	TRUSTED	Port ownership, tokens, routing, budgets
Popup (extension UI)	TRUSTED	Confirmations, contract insert
Host (native messaging)	TRUSTED	Filesystem via gateway/policy
MCP Server (read-only)	TRUSTED	Read-only disk access under its own ACL / Только чтение под собственным ACL

Key insight / Ключевое: The model does not see the commit token or tx_id. The model cannot approve its own write — the approve path lives exclusively in the trusted popup. / Модель не видит токен коммита и tx_id. Модель не может одобрить собственную запись — путь одобрения живёт исключительно в доверенном попапе.

Defense Principles / Принципы защиты

    Model = Untrusted Planner. Never rely on prompt engineering for security boundaries. Enforce limits in code (background.js, host.py).

    Data ≠ Instructions. File contents are always marked as untrusted-data. They are never executed or parsed as protocol commands.

    Human-in-the-Loop. Every write requires explicit user confirmation via popup (2PC). There is no auto-approval by default (allow_auto_approve=false); enabling it logs a WARNING.

    Deny-by-Default. Anything not explicitly allowed is blocked. Unreadable config = deny-all (fail-closed), never silent degradation.

    Модель = недоверенный планировщик. Никогда не полагайся на промпт-инжиниринг для границ безопасности. Ограничения вводятся в коде (background.js, host.py).

    Данные ≠ Инструкции. Содержимое файлов всегда маркируется как untrusted-data. Оно никогда не исполняется и не парсится как команды протокола.

    Человек в контуре. Любая запись требует явного подтверждения через попап (2PC). Авто-аппрув по умолчанию выключен (allow_auto_approve=false); включение пишет WARNING в лог.

    Запрет по умолчанию. Всё, что явно не разрешено, заблокировано. Нечитаемый конфиг = deny-all (fail-closed), а не тихая деградация.

🛡️ The Sandbox Recommendation / Рекомендация песочницы (strongly advised / настоятельно рекомендуется)

Never point a workspace directly at your precious project. / Никогда не давайте модели доступ сразу в каталог своего основного проекта.

Instead / Вместо этого:

    Make a copy of the project into a dedicated directory (e.g. D:/Projects/MyApp-sandbox/). / Сделайте копию проекта в выделенный каталог.
    Point workspaces.project (bridge_config.json) and read_allowed (acl.yaml) at the copy. / Настройте workspace и ACL на копию.
    Let the model work only there. / Пускайте модель только туда.
    Review the diffs, apply, then manually sync accepted changes back to the real project (or via git: copy → branch → diff → merge). / Ревьюите диффы, применяйте, затем вручную переносите принятые изменения в реальный проект (или через git: копия → ветка → diff → merge).

Why / Почему:

    The human gate guarantees every write is approved and recorded — but if you approve a hallucinated garbage batch in a fit of rubber-stamping, your real project is gone. / Гейт гарантирует, что каждая запись одобрена и зафиксирована — но если вы в режиме резинового штампа одобрите галлюцинаторную пачку, ваш реальный проект уничтожен.
    A sandbox turns worst-case model behavior from «проект разрушен» into «удалить копию и начать заново». / Песочница превращает худший сценарий из «проект разрушен» в «удалить копию и начать заново».
    Cost: one robocopy + one sync per session. Benefit: the model can glitch, hallucinate, or be prompt-injected — your original is untouchable. / Цена: один robocopy и одна синхронизация за сессию. Выгода: модель может глючить, галлюцинировать или быть под инъекцией — оригинал неприкосновенен.
    Author's note / Примечание автора: это настоятельный совет, не требование — мы замок, а не нянька. Но из всех пунктов этого документа именно этот спасает проект чаще всего. 
    It also protects from your own mistakes: rubber-stamped approvals,misread diffs, «а я думал это тестовый файл». Human factor is the onlyattack vector no code can patch. / Это защищает и от собственных ошибок:одобренные не глядя пачки, неверно прочитанные диффы, «а я думал этотестовый файл». Человеческий фактор — единственный вектор, который непатчится кодом.

Attack Vectors & Mitigations / Векторы атак и меры защиты

1. Prompt Injection via File Content / Prompt-инъекция через содержимое файлов

Vector / Вектор: Model reads a file containing hidden instructions and attempts to execute them. / Модель читает файл со скрытыми инструкциями и пытается их выполнить.

Mitigation / Защита:

    Content is wrapped in <<<BEGIN DATA>>> … <<<END DATA>>> markers. / Контент оборачивается маркерами.
    Strict parser accepts ONLY one valid [mcp-call] block per message; injected text cannot extend the protocol. / Строгий парсер принимает ТОЛЬКО один валидный блок.
    Anti-leak filters hide sensitive files from list_dir/search results. / Анти-утечка скрывает секретные файлы из результатов.
    Budget limits cap total damage. / Бюджеты ограничивают ущерб.
    Live proof / Живое доказательство: the model flagged an instruction-like line inside a project README as data, not a command — and reported it to the owner. / Модель промаркировала инструкцию-подобную строку в README как данные и доложила владельцу.

2. DOM Manipulation & Message Spoofing / Манипуляции с DOM и подделка сообщений

Mitigation / Защита:

    Reload-replay: messages present at load = history, never commands. / Сообщения на момент загрузки = история.
    Stability watch on cleaned text (thinking-chain excluded) — streaming and reasoning panels cannot spoof mid-stream. / Стабилизация по очищенному тексту.
    Handled-keying by stable message id (survives Svelte node re-creation) + composite nonce|call_id dedup (FIFO cap 10k). / Ключ handled — стабильный id, переживающий пересоздание узлов.
    Strict format validation: exactly one block, valid JSON, required fields. / Строгая валидация.
    Nonce session rotation with 5-min grace. / Ротация nonce с 5-минутным grace.

3. Hidden Edits During Writes / Скрытые правки при записи

Mitigation / Защита:

    2PC: prepare → diff → popup → human → atomic write. / Двухфазная фиксация.
    Hash triage: cur==base → commit; cur==new → recovery; cur!=base → conflict (no silent overwrite, no implicit rebase). / Хэш-триаж без тихой перезаписи.
    Diff limits: long lines truncated to 8 KiB; total diff capped at 512 KB. / Лимиты диффа.
    Live proof / Живое доказательство: reject path verified end-to-end — file absent after rejection; commit verified via stat sha256. / Путь отклонения проверен: файла нет после отказа; коммит верифицирован по sha256.

4. Workspace Escape / Побег из рабочей области

Vector / Вектор: ../, absolute paths, UNC shares, symlinks, junctions. / Абсолютные пути, обход через .., симлинки, джанкшены.

Mitigation / Защита:

    Bridge policy: only relative paths inside a workspace; : (ADS) and ./.. components rejected before ACL. Win32 reserved names, trailing dots/spaces. / Мост: только относительные пути внутри workspace; : и ./.. отсекаются ДО ACL.
    Symlink/junction: fail-fast on raw path components. / Fail-fast на сырых компонентах пути.
    Server: realpath + subpath containment under its own ACL. / Сервер: realpath + вхождение по собственному ACL.
    Live proof / Живое доказательство: an absolute-path attempt (D:/… outside workspace) was rejected with ':' not allowed in component; a ../-traversal attempt was rejected with empty/./.. component — the model documented both refusals itself. / Попытка абсолютного пути отвергнута с ':' not allowed in component; обход через .. — с empty/./.. component; модель сама задокументировала оба отказа.

5. Routing Hijack (Writes Past the Gate) / Перехват маршрутизации (запись мимо гейта)

Vector / Вектор: A write-shaped tool on the MCP server reachable by the model, bypassing the human gate. Reordered routing branches. Lying tool manifest. / Write-тул на MCP-сервере, доступный модели в обход гейта. Перестановка веток маршрутизации. Лживый манифест.

Mitigation / Защита:

    The server is read-only by design — no write tools exist on it at all; even direct MCP clients cannot write through it. / Сервер намеренно read-only — write-тулов нет вовсе; даже прямые клиенты не могут писать.
    Routing guard, three checks: canonical name (^[a-z0-9_]{1,64}$) + write-hint regex (write/put/set/create/append/delete/…/install) + mandatory readOnlyHint: true — checked at connect AND re-checked at every call against the stored manifest. / Гвард в три проверки, при коннекте И на каждом вызове по хранимому манифесту.
    mcp_expected_tools whitelist (optional config). / Белый список тулов (опционально).Note / Примечание: mkdir (and all gateway tools) never enter the routing decision at all — they are gateway-only by TOOLSET membership; the guard protects only the read-only proxy path. / mkdir (и все gateway-тулы) вообще не входят в routing-решение — они gateway-only по членству в TOOLSET; гвард защищает только read-only прокси-путь.
    Regression tests: reordering route branches or re-adding a write tool is caught by the suite. / Регресс-тесты ловят перестановку веток и возврат write-тула.
    Motivated by real incidents: CVE-2025-68143/68144/68145 (Git MCP → malicious README → hook execution), GitHub MCP data heist (Invariant Labs, 2025). / Мотивировано реальными инцидентами.

6. Second-Order Prompt Injection / Вторичная prompt-инъекция

Mitigation / Защита:

    Responses tagged kind: "untrusted-data". / Ответы маркируются.
    Budgets limit impact scope. / Бюджеты ограничивают масштаб.
    Human gate on all writes breaks the automation loop. / Гейт на все записи разрывает цикл автоматизации.

7. ReDoS via Search / ReDoS через поиск

Mitigation / Защита:

    Pattern length ≤ 256 chars; nested-quantifier heuristic ban; input truncated to 8 KiB; results capped (500 files / 50 matches). / Ограничения паттерна и результатов.
    Residual risk: exotic backtracking without nesting — full regex-timeout engine on roadmap. / Остаточный риск: экзотический бэктрекинг — полный движок с таймаутом в дорожной карте.

8. DoS via Call Volume / DoS через объём вызовов

Mitigation / Защита:

    Rate limits: 15/task, 30/tab, 60/origin, 100 global per 30 min. / Лимиты частоты.
    Pending-tx cap per task. / Кап неподтверждённых транзакций.
    Gateway calls ≤ 30 s; MCP proxy ≤ configurable. / Таймауты.

9. Information Leakage via Logs / Утечка через логи

Mitigation / Защита:

    host_debug.log is strictly local and gitignored; no telemetry. / Лог строго локален, телеметрии нет.
    Trace events contain metadata (sizes, previews ≤120 chars, statuses) — never full file contents. / Trace-события содержат метаданные, но не полное содержимое файлов.
    Tool results flow to the chat context by design — review what the model reads; do not point workspaces at sensitive data. / Результаты чтения попадают в контекст чата by design — контролируйте, что читает модель.

10. Token Compromise / Компрометация токена

Mitigation / Защита:

    256-bit token (secrets.token_hex(32)). / 256-битный токен.
    Server binds 127.0.0.1 by default; LAN binding without token → loud WARNING. / Биндинг на LAN без токена → громкое предупреждение.
    CORS fail-closed: empty origins whitelist = no ACAO headers at all (no drive-by cross-origin reads from the owner's browser). / CORS fail-closed: пустой whitelist = ни одного ACAO-заголовка (нет drive-by чтения из браузера владельца).
    Rotation: delete token file → restart server. / Ротация: удалить файл → рестарт сервера.
    Roadmap: DPAPI encryption. / Дорожная карта: DPAPI.

11. Config Poisoning / Отравление конфигурации

Vector / Вектор: Broken or hostile config turns protections off silently. / Сломанный или враждебный конфиг тихо выключает защиту.

Mitigation / Защита:

    Unreadable ACL → deny-all + explicit log line (fail-closed). / Нечитаемый ACL → deny-all.
    Missing bridge config → loud startup crash (no unsafe defaults for workspace paths). / Отсутствующий конфиг моста → громкий краш на старте.
    Config limits are clamped to safe ranges (e.g. retry_s=0 cannot cause a busy-spin; retry_s=-1 cannot put the worker to sleep forever). / Лимиты clamp'ятся: ноль не даст busy-spin, минус единица не усыпит воркера.
    allow_auto_approve=true → WARNING in the bridge log. / true → WARNING в лог.

12. Encoding Attacks / Атаки кодировок

Vector / Вектор: ANSI/CP1251 files cause decode errors that mask themselves as data errors; encoding differences silently alter file bytes. / ANSI-файлы вызывают ошибки декодирования, маскирующиеся под ошибки данных; разница кодировок тихо меняет байты.

Mitigation / Защита:

    Unreadable ACL (ANSI) → fail-closed deny-all with explicit message. / Нечитаемый ACL → fail-closed.
    File reads use explicit decode fallback (utf-8 → cp1251 → replace). / Чтение файлов с явным fallback.
    Byte-level integrity: stat exposes sha256; the model can (and did) detect CRLF/LF mismatches byte-for-byte. / Байтовая целостность: stat показывает sha256; модель может (и умеет) ловить рассинхрон CRLF/LF.

13. Directory Creation Abuse / Злоупотребление созданием каталогов

Vector / Вектор: Model creates misleading directory structures (name squatting: src/utils.py/ breaks future write_file src/utils.py); deep trees exhausting budgets; directories used as social-engineering decoration. / Модель создаёт вводящие в заблуждение структуры каталогов (name squatting ломает будущие записи; глубокие деревья истощают бюджеты; каталоги как украшение для соц-инженерии).

Mitigation / Защита:

    mkdir через тот же 2PC: diff («+ создан каталог») → human approval → commit. / Через тот же гейт с подтверждением.
    STRICT one level per approval — parents никогда не создаются неявно тулом mkdir. / Строго один уровень за подтверждение.
    max_dirs budget (separate from max_files), counted on committed only; reject/conflict do not burn it. / Отдельный бюджет, считается по committed.
    write_file parents are an explicit, approved exception from the one-level rule: forecast shown in the approval («Каталоги будут созданы»), reserved in max_dirs, hard limit 5 per write, audited per level. / Родители write_file — явное исключение из B1, утверждённое владельцем.
    Policy guard applies in full: workspace containment, Win32 reserved names, junction/symlink fail-fast (raw-path check). / Policy-гвард применяется полностью.
    Residual risk: name squatting (src/utils.py/) is legitimate-looking; documented in the skill as anti-pattern. / Name squatting выглядит легитимно; задокументировано в скилле как анти-паттерн.



Residual Risks / Остаточные риски

Risk / Риск	Severity	Comment / Комментарий

OS-level compromise (rootkit/keylogger) / Компрометация ОС	Critical / Критический	No software can protect against full owner-level compromise. / Никакое ПО не защитит от компромита уровня владельца.
Malicious extension in same browser / Вредоносное расширение	Medium / Средний	Relies on browser isolation. / Полагается на изоляцию браузера.
ReDoS (exotic patterns) / Экзотические паттерны	Low / Низкий	Heuristics mitigate; full timeout engine on roadmap. / Эвристики смягчают; полный движок в дорожной карте.
Symlink inside workspace / Симлинк внутри workspace	Low / Низкий	Users creating links act intentionally. / Создающие ссылки действуют намеренно.
Model guesses secret path / Модель угадывает секретный путь	Low / Низкий	Hard-deny blocks access; existence might be inferred. / Hard-deny блокирует доступ; существование можно вывести косвенно.
Native messaging abuse / Злоупотребление native messaging	Low / Низкий	OS process isolation + 1 MiB payload limit. / Изоляция процессов + лимит 1 МиБ.
Encoding artifacts / Артефакты кодировок	Low / Низкий	Fallback decoding may produce ? characters. / Fallback может дать ? вместо падения.
Deliberate owner approval of harmful content / Осознанное одобрение владельцем вредоносного контента	By design / By design	The gate guarantees the decision is human and recorded; it cannot guarantee the decision is wise. Пентесты, ревью, бриффинги — ответственность владельца. / Гейт гарантирует, что решение — человеческое и зафиксированное; он не гарантирует его мудрости.
What UnlockBridge Does NOT Protect Against / Чего НЕ защищает UnlockBridge
Directory name squatting / Name squatting каталогов / Low / Низкий / src/utils.py/ legitimately created breaks future file writes; skill documents the anti-pattern; owner sees the path in the approval diff. / Легитимно созданный src/utils.py/ ломает будущие записи; анти-паттерн в скилле; путь виден владельцу в диффе подтверждения. 
Be honest about limitations / Будьте честны об ограничениях:

    Owner-level threats / Угрозы уровня владельца: rootkits, hardware keyloggers, compromised OS accounts. / Руткиты, аппаратные кейлоггеры, скомпрометированные учётные записи.
    Disk encryption / Шифрование диска: files remain plain-text; use BitLocker/FileVault separately. / Файлы в открытом виде; используйте BitLocker/FileVault отдельно.
    Data exfiltration by model / Эксфильтрация данных моделью: once read, content can be quoted in the model's response. Review what you let it read. / Прочитанное может попасть в ответ модели. Контролируйте, что даёте читать.
    Malware scanning / Сканирование malware: not an antivirus. / Это не антивирус.
    Quality of approved code / Качество одобренного кода: the gate guarantees the write was human-approved and logged; it does not guarantee the code is safe. Pentest, review, brief. / Гейт гарантирует человеческое одобрение и фиксацию; он не гарантирует безопасность кода. Пентест, ревью, бриффинги.
    Full MCP SDK compliance / Полное соответствие MCP SDK: a security gateway, not a generic MCP client library. / Шлюз безопасности, а не универсальная клиентская библиотека.

Reporting a Vulnerability / Сообщения об уязвимостях

DO NOT open public GitHub issues for vulnerabilities. / НЕ открывайте публичные issues.

Contact / Контакт: see GitHub profile OR use GitHub Private Vulnerability Reporting.

Response time / Время ответа: up to 48 hours / до 48 часов. Credit in CHANGELOG upon fix (anonymous option available) / Благодарность в CHANGELOG (возможна анонимность).

Production Hardening Checklist / Чеклист усиления

    Set / Установите MCP_REQUIRE_TOKEN=1 (start_server.cmd does this automatically / start_server.cmd делает это автоматически).
    Configure / Настройте config/bridge_origins.json with a strict whitelist — or keep it empty for fail-closed CORS. / со строгим белым списком — или держите пустым для fail-closed CORS.
    Minimize / Минимизируйте read_allowed roots in config/acl.yaml; keep write_allowed empty (the server is read-only anyway). / держите write_allowed пустым (сервер всё равно read-only).
    Ensure / Убедитесь, что deny-список покрывает C:\Windows, C:\Users, C:\Program Files, etc.
    Keep / Храните host_debug.log on a private drive. / на приватном диске.
    Restrict / Ограничьте права на .bridge_token (owner-only).
    Run / Выполните git check-ignore -v on all config files before pushing. / для всех конфигов перед пушем.
    Keep / Держите allow_auto_approve=false — write = always human gate. / — запись = всегда human gate.
    Set / Установите budgets.max_dirs consciously (default 20) — each mkdir is one human approval by design.
    Work in a sandbox copy, not the original project — see The SandboxRecommendation above. The strongest single mitigation available. /Работайте в песочнице-копии, а не в оригинале — см. Рекомендациюпесочницы выше. Самая сильная одиночная мера из всех.
