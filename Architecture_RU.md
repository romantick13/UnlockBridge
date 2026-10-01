# 🔐 UnlockBridge — Архитектура

UnlockBridge предоставляет локальные инструменты с обязательным человеческим
гейтом для браузерного ИИ-чата.

Модель предлагает; человек решает.

> **Текущая протестированная интеграция:** `chat.z.ai` с GLM. 
> UnlockBridge не заявляет о совместимости с DeepSeek, Perplexity, Claude.ai
> или другими сайтами браузерных чатов до тех пор, пока для соответствующего
> сайта не будет реализован и протестирован отдельный DOM-адаптер.

Текущая версия: v1.5 — routing guard, read-only MCP-сервер, конфигурационные
лимиты и сквозная трассировка вызовов.

**Контекст безопасности**

Дизайн учитывает несколько различных классов рисков MCP:

- Нарушения границ файловой системы, например CVE-2025-68143 в
  `mcp-server-git`, где `git_init` принимал произвольные пути файловой системы
  до удаления инструмента.
- Потоки непрямой prompt injection и утечки данных, например сценарий GitHub MCP,
  продемонстрированный Invariant Labs: вредоносное содержимое issue могло
  повлиять на агента, имеющего доступ к данным приватных репозиториев.

Эти инциденты являются примерами разных классов угроз; они не заявляются как
одна и та же уязвимость или единая цепочка эксплуатации.

> English version: [ARCHITECTURE.md](ARCHITECTURE.md)

## 1. Назначение

UnlockBridge — мост между недоверенным браузерным ИИ-чатом и локальными
MCP-совместимыми инструментами.

Текущая протестированная браузерная интеграция — `chat.z.ai` с GLM. Браузерные
чаты других провайдеров не становятся совместимыми автоматически: для каждого
сайта требуется отдельный DOM-адаптер, потому что структура сообщений,
streaming-поведение, рендеринг и доставка результата в composer различаются
между сайтами.

UnlockBridge даёт браузерной модели контролируемый доступ к локальным
инструментам для:

- Чтения файлов.
- Просмотра каталогов.
- Поиска по содержимому workspace.
- Предложения записи файлов, требующей явного человеческого подтверждения.

Проект предназначен для браузерных чатов, не требующих API-ключа. Он не
предоставляет модель, не считает браузерный чат доверенным и не объявляет
непротестированный адаптер сайта поддерживаемым.

### Основной принцип

Модель — недоверенный планировщик. Prompts не являются границей безопасности.
Привилегии разделены между независимыми компонентами; каждая запись проходит
через human gate, а каждое решение фиксируется.

### Контракт продукта

- **Чтение:** workspace allowlist, deny-листы и policy-проверки.
- **Запись:** human gate по умолчанию, обеспеченный девятью независимыми слоями;
  см. §5.
- **Качество кода:** UnlockBridge — замок, а не нянька. Владелец проекта отвечает
  за review, тестирование и принятие кода, предложенного моделью.

## 2. Схема системы

```text
┌─────────────────────────────────────────────────────────────┐
│ BROWSER AI CHAT — НЕДОВЕРЕННАЯ СТОРОНА                      │
│                                                             │
│ Протестированная интеграция: chat.z.ai / GLM                │
│ Другим сайтам нужен отдельный протестированный DOM-адаптер  │
│                                                             │
│  Записи: [mcp-call] {pretty json} [/mcp-call]               │
│  Чтение: [tool-result call_id=…] … <<<BEGIN DATA>>> …       │
│           <<<END DATA>>>                                    │
└─────────────────────┬───────────────────────────────────────┘
                      │ (Недоверенная сторона)
══════════════════════╪═══════════════════════════════════════
                      ▼ (Граница доверия)
┌─────────────────────────────────────────────────────────────┐
│ FIREFOX EXTENSION (Доверенная сторона)                      │
│                                                             │
│  content.js (на странице чата)                              │
│    - MutationObserver → debounce 300ms → oldest-first scan  │
│    - Stub-safe: пустые оболочки НИКОГДА не помечаются       │
│      обработанными                                           │
│      (Svelte пересоздаёт nodes; message id переживает элемент)│
│    - Stability watch по CLEANED text                        │
│      (thinking-chain исключена) + one-shot forced parse     │
│      через 90 секунд                                        │
│    - Delivery engine: undelivered cache, retries,           │
│      lost-placeholder, markHandled только ПОСЛЕ delivery    │
│    - TRACE: S1-scan/S1-parse/S2-exec/S8-back/S10-prefill    │
│      → ring buffer (300) в background, dump: _dumpTrace()   │
│                                                             │
│  adapters/parser.js (общий protocol parser)                 │
│    - DOM-адаптеры сайтов существуют отдельно                │
│    - STRICT: ровно один блок, после него ничего             │
│    - Два формата: [mcp-call] (markdown-safe) + ```mcp-call  │
│    - незавершённый блок → ждать окончания streaming          │
│    - 2+ блоков / сломанный JSON / нет обязательных полей    │
│      → reject                                               │
│                                                             │
│  background.js (единственный владелец port + tokens)        │
│    - Exclusive native-messaging port                        │
│    - Nonce-session (storage, grace 5 мин), seenCallIds      │
│      (composite nonce|call_id, FIFO cap 10k)                │
│    - Rate limits: 15/task, 30/tab, 60/origin, 100 global    │
│      за 30 минут                                            │
│    - Per-tab result delivery, без broadcast                 │
│    - Exponential backoff reconnect 1s→30s                   │
│                                                             │
│  popup (Доверенный UI)                                      │
│    - Diff view + «Apply»/«Reject»                           │
│    - TTL indicator (⏰ expired)                              │
│    - Budget warnings (badge «B»)                            │
│    - MCP status (connected/WAITING) + health check          │
│    - Contract insert (skill.md с live nonce)                │
└─────────────────────┬───────────────────────────────────────┘
                      │ Native Messaging (4B len + JSON, ≤1 MiB)
                      ▼
┌─────────────────────────────────────────────────────────────┐
│ PYTHON NATIVE HOST (Доверенная сторона)                     │
│                                                             │
│  host.py — orchestrator + ROUTING GUARD                     │
│    - Gateway tools ПЕРВЫМИ (policy всегда имеет приоритет)  │
│    - Proxy: только trusted server manifest; canonical name, │
│      allowlist при наличии, readOnlyHint=true,               │
│      write-подобные имена запрещены                         │
│    - `readOnlyHint` — defense-in-depth, а не единственное   │
│      основание доверия; проверки при connect и каждом call  │
│    - mcp_expected_tools whitelist, если настроен            │
│    - Background worker: connect с retry (config) +          │
│      watchdog; cleanup thread для expired-tx                │
│    - TRACE: S4-recv/S5-route/S6-exec/S7-reply               │
│    - Config limits: clamp-validated, config-first,          │
│      in-code defaults (retry_s, watchdog_s, cleanup_s,      │
│      tx_max_age_s)                                          │
│                                                             │
│  gateway.py — 2PC для записей                               │
│    - prepare_write: budget pre-check → diff → insert tx     │
│    - control_commit: hash-triage → atomic_write             │
│    - control_reject: status rejected_by_user                │
│                                                             │
│  policy.py — граница угроз                                  │
│    - Workspace allowlist (проекты пользователя)             │
│    - Win32: RESERVED names, trailing dots, ::$DATA          │
│    - Junction/symlink: fail-fast на root, reject внутри     │
│    - allow_auto_approve: default FALSE; включение отключает │
│      обычный human gate; только изолированные test data     │
│                                                             │
│  store.py — SQLite (WAL, FULL sync, busy_timeout 10s)       │
│    - tx: prepared→committed/rejected/conflict/expired       │
│    - new_content обнуляется в final state (schema v3)       │
│    - singleton-lock (PID-file), migrations по user_version  │
│                                                             │
│  mcp_client.py — SSE client                                 │
│    - Bearer на /sse И /messages                             │
│    - Phase timeouts из config (sse_read 300s)                │
│    - is_dead() + watchdog integration                       │
└─────────────────────┬───────────────────────────────────────┘
                      │ HTTP SSE (127.0.0.1:8790)
                      ▼
┌─────────────────────────────────────────────────────────────┐
│ MCP SERVER — server.py (READ-ONLY, v1.2)                    │
│                                                             │
│  Tools: read_file (+offset/length), read_many (batch ≤10,   │
│          ≤1 MiB budget, absolute workspace_root)            │
│  ВСЕ tools имеют annotations: {readOnlyHint: true}          │
│  `readOnlyHint` — defense-in-depth metadata; доверие также  │
│  зависит от expected local server manifest и policy         │
│  write tools: НЕТ — запись только через bridge (human gate);│
│  даже direct MCP clients не могут писать                    │
│                                                             │
│  ACL: deny-by-default (config/acl.yaml, UTF-8 обязателен;   │
│       нечитаемый ACL = deny-all, fail-closed)               │
│  HARD-DENY в коде: .env*, .pem/.key/.p12/.pfx,              │
│       .sqlite, id_rsa, .bridge_token                        │
│  CORS: fail-closed (пустой whitelist = ACAO headers вообще  │
│       не выставляются — нет drive-by cross-origin reads)    │
│  Auth: Bearer (MCP_REQUIRE_TOKEN=1), 256-bit token          │
└─────────────────────────────────────────────────────────────┘
```

---

## 3. Поток данных: жизненный цикл вызова

1. Пользователь вставляет контракт — `skill.md` с live nonce — в чат и задаёт
   задачу.
2. Модель выводит трёхстрочный блок `[mcp-call] {json} [/mcp-call]`.
3. `content.js` для текущего поддерживаемого сайта чата наблюдает ответ,
   ожидает стабилизации очищенного текста и извлекает закрытый candidate block.
   Thinking chain исключается; parsing начинается после 2 секунд тишины,
   предусмотрена одна принудительная попытка parse через 90 секунд.
4. Строгий parser принимает ровно один полный блок с валидным JSON,
   обязательными полями и объектом `args`. Незавершённые блоки ждут окончания
   streaming; некорректный JSON, несколько блоков или отсутствующие поля
   отклоняются.
5. `background.js` выполняет origin validation, проверку rate limits, nonce
   validation, обнаружение дубликатов и отправляет запрос через Native Messaging.
6. Host маршрутизирует запрос:
   - Gateway tools: `read_file`, `write_file`, `mkdir`, `stat`, `list_dir`
     и `search`.
   - Whitelisted read-only server tools: MCP proxy с дополнительной guard-проверкой
     по сохранённому server manifest.
   - Всё остальное: denied.
7. Чтение возвращается немедленно. `write_file` использует **2PC**:
   - `prepare_write`: budget pre-check → snapshot (`base_sha256`, `mtime`) →
     diff → транзакция становится `prepared`.
   - Модель получает `awaiting_user_confirmation`, без token или `tx_id`.
   - Popup показывает diff; пользователь выбирает Apply или Reject.
   - `control_commit`: hash triage (`cur==base` → write; `cur==new` → recovery;
     `cur!=base` → conflict) и atomic write; либо `control_reject`.
   - Модель получает `committed`, `conflict` или `rejected_by_user`.
8. Результат подставляется в поле ввода чата; пользователь вручную нажимает Send.
9. Модель получает результат и либо делает следующий вызов, либо формирует
   окончательный ответ.

Каждый этап создаёт trace event — S1…S10 на стороне extension и S4…S7 на стороне
host — в ring buffer. Поэтому зависший вызов всегда показывает точный этап, на
котором он остановился.

---

## 4. Границы доверия

| Компонент | Статус | Возможности |
|---|---|---|
| Chat page (`z.ai` и т. п.) | UNTRUSTED | Только отображение текста |
| Model (GLM/…) | UNTRUSTED | Пишет текстовые блоки; читает результаты |
| `content.js` | Semi-trusted | Парсит DOM, доставляет данные в background |
| `background.js` | TRUSTED | Port, tokens, budgets, routing |
| Popup | TRUSTED | Подтверждения, вставка контракта |
| Python host | TRUSTED | Файловая система через gateway/policy, MCP proxy |
| MCP server | TRUSTED | Read-only доступ к диску под собственным ACL |

**Ключевой момент:** модель никогда не видит commit token или `tx_id`. Страница
ничего не получает от background. Page-JS не имеет доступа к `browser.*`
из-за isolated world. Модель не может самостоятельно подтвердить собственную
запись: путь approve существует только в доверенном popup.

---

## 5. Многоуровневая защита

**Против prompt injection из файлов**

- Принцип «Data ≠ Instructions» обеспечивается в skill и response framing
  (`<<<BEGIN DATA>>>…`).
- Строгий parser: ровно один блок; injected text не может расширить protocol.
- Live proof: модель распознала instruction-like строку внутри README как данные,
  а не как команду.

**Против message spoofing и DOM manipulation**

- Reload-replay: сообщения, уже существующие во время загрузки страницы,
  считаются историей, а не командами.
- Handled-keying по стабильному message id, переживающему пересоздание Svelte node,
  плюс composite dedup `nonce|call_id`.
- Human in the loop: только prefill, Send нажимается вручную.

**Против runaway models**

- Rate limits: 15/task, 30/tab, 60/origin, 100 global за 30 минут.
- Write budgets: `max_commits` / `max_files` / `max_bytes`; проверяются при
  prepare и применяются при commit.
- Лимит pending transactions на задачу.

**Против скрытых изменений**

- 2PC: diff показывается до commit.
- Hash triage: `cur==base` → commit; `cur==new` → recovery;
  `cur!=base` → conflict. Нет тихой перезаписи и implicit rebase.

**Против утечки секретов**

- Hard-deny в коде с обеих сторон: bridge policy
  (`.git/.ssh/.env/*.pem/*.key/*.db`…) и server
  (`*.pem/.key/.p12/.pfx/*.sqlite*`, `id_rsa*`, `.bridge_token`).
- Win32 traps: reserved names, ADS (`::$DATA`), trailing dots/space.
- Junction/symlink: fail-fast по raw path до resolution.
- Workspace allowlist: absolute-path containment.

**Против выхода за пределы workspace**

- Gateway tools принимают только relative paths внутри именованной workspace.
  Absolute paths, drive prefixes, компоненты `..`, ADS syntax и недопустимые
  Win32 path forms отклоняются до ACL или обращения к файловой системе.
- `read_many` — единственное исключение: он принимает абсолютный
  `workspace_root`, только если значение в точности соответствует настроенному
  разрешённому корню workspace. Произвольные абсолютные пути отклоняются.
- Live proof: попытки абсолютных путей и `../` traversal были заблокированы,
  а модель зафиксировала отказ.

**Против routing hijack**

- MCP server работает в read-only режиме: он не предоставляет write tools,
  поэтому даже direct MCP clients не могут писать через него.
- Routing guard разрешает proxy только для tools из trusted local server manifest.
  Он проверяет canonical name (`[a-z0-9]`, максимум 64 символа), отклоняет
  write-подобные имена, требует `readOnlyHint=true` и повторяет эти проверки
  при подключении и для каждого вызова.
- Если настроен, `mcp_expected_tools` является дополнительным явным allowlist.
- `readOnlyHint` — defense-in-depth metadata, а не единственное основание
  доверия. Также требуются trusted local server identity и сохранённый
  manifest/allowlist.
- Regression test обнаруживает перестановку route branches, которая могла бы
  отправить write-подобную операцию в обход gateway.

**Против replay и дубликатов**

- Nonce session с 5-минутным grace period после rotation; composite dedup keys.
- TTL 600 секунд для prepared transactions; popup показывает `⏰ expired`.

**Против деградации и сбоев**

- Exponential backoff reconnect, без self-DDoS.
- MCP watchdog и reconnect с полным state reset.
- Повреждённые ACL/config работают fail-closed: `deny-all` или loud crash,
  но никогда не происходит тихая деградация.
- Cleanup thread удаляет expired transactions через собственное SQLite connection.
- Audit log: каждый call, prepare, commit и reject фиксируются в SQLite.

**Наблюдаемость**

- Полный call trace S1–S10 в extension и S4–S7 в host: parse, validate, send,
  route, execute, reply, deliver; корреляция по `call_id`.
- Ring buffer из 300 событий переживает crashes; выгрузка через `__dumpTrace()`.
- `host_debug.log`: lifecycle каждого вызова, config limits при старте,
  thread crashes через `threading.excepthook`.

**Исключение auto-approval**

- `allow_auto_approve=false` — default и рекомендуемая production-настройка.
- Включение `allow_auto_approve=true` явно ослабляет основной контракт продукта:
  запись может пройти без interactive human review.
- Этот режим предназначен только для изолированных automated tests с disposable
  data, но не для реальных проектов или недоверенных browser models.

---

## 6. Протокол вызова: кратко

Запрос: Model → Bridge

```text
[mcp-call]
{
  "nonce": "hex16",
  "task_id": "task-1",
  "call_id": "call-N",
  "tool": "…",
  "args": { … }
}
[/mcp-call]
```

Ответ: Bridge → Model

```text
[tool-result call_id=call-N]
status: ok
tool: … · path: …
<<<BEGIN DATA>>>
…content…
<<<END DATA>>>
```

**Инструменты:**

| Инструмент | Маршрут | Примечания |
|---|---|---|
| `read_file` | gateway | Одиночное чтение; `offset`/`length` в байтах для файлов более 2 MiB |
| `list_dir` | gateway | Listing с deny-фильтрацией |
| `stat` | gateway | `size`, `mtime_ns`, `sha256`, binary sniff |
| `search` | gateway | Regex с ReDoS guard |
| `write_file` | gateway | **Только полная замена**, 2PC, human gate |
| `read_many` | server, read-only | Batch до 10 файлов, budget ≤1 MiB, требуется абсолютный `workspace_root` |
| `mkdir` | gateway | Создаёт один уровень каталога; применяются human gate и task budgets |

Примечание о формате: скобки `[mcp-call]` используются вместо triple backticks,
потому что backticks могут исчезнуть при Markdown rendering/copying, а скобки
сохраняются в обоих случаях. Pretty JSON с несколькими строками — каноническая
форма блока.

`read_many` — единственное исключение из правила относительных путей: он
принимает абсолютный `workspace_root` только для идентификации настроенной и
разрешённой workspace. Переданное значение должно в точности соответствовать
одобренному workspace root; это не general-purpose абсолютный путь файловой
системы.

---

## 7. Ошибки и реакция модели

| Код | Можно повторить | Реакция модели |
|---|---|---|
| `INVALID_ARGUMENT` | Да, один раз | Исправить аргументы, повторить |
| `PAYLOAD_TOO_LARGE` | Да | Уменьшить limit / читать по частям |
| `POLICY_DENIED` | Нет | Изменить план |
| `REJECTED_BY_USER` | Нет | Изменить план |
| `CONFLICT` | Да | Повторно прочитать файл, новый prepare |
| `EXPIRED` | Да | Новый prepare |
| `MCP_TIMEOUT` / `MCP_UNAVAILABLE` | Да | Повторить позднее |
| `transport_lost` | — | Сообщить владельцу проверить мост |

---

## 8. Метрики и статус

На релизе v1.5:

- 91 проходящий `pytest` test, плюс JavaScript parser assertions.
- Trace stages: S0–S10 через extension и Native Host.
- E2E-сценарий протестирован с GLM-5.3-Flash через `chat.z.ai` и поддерживаемый
  Firefox adapter.
- Проверенный сценарий читает файлы, предлагает записи, проверяет результаты
  через `stat` / `sha256` и восстанавливает файлы проекта через bridge.
- Каждая протестированная запись требовала human approval. Попытки выйти за
  пределы настроенного workspace были заблокированы и задокументированы моделью.

Текущий статус тестов и последующие изменения количества тестов доступны в CI
и в repository test output.

---

## 9. Область применения в сравнении с альтернативами

| Категория | Отличие UnlockBridge |
|---|---|
| IDE coding agents | UnlockBridge — bridge для browser chat с отдельным local human gate; это не IDE agent и не model provider |
| Direct MCP write servers | UnlockBridge направляет записи через 2PC, reviewable diff и явное human approval |
| Browser-control agents | UnlockBridge позволяет browser chat предлагать local operations; это не внешний agent, управляющий браузером |
| Full agent platforms | UnlockBridge нацелен на небольшую local Windows + Firefox setup и не требует Docker для собственной работы |

Это различие области применения и trust model, а не утверждение, что другие
инструменты по своей сути небезопасны или непригодны.

## 10. Roadmap

- ✅ v1.3 — 2PC write pipeline, three-layer security
- ✅ v1.4 — nonce sessions, budgets, delivery engine, полный trace S1–S10
- ✅ v1.5 — routing guard, read-only MCP server, config limits, `workspace_roots` из config
- 🔲 Chrome native messaging, сейчас только Firefox
- 🔲 Streaming responses: real-time LLM output в popup
- 🔲 Multi-workspace UI в popup
- 🔲 Delete/move tools: отдельный risk tier и dedicated confirmation
- 🔲 Manifest pinning + NFKC name normalization, vault-grade hardening
- 🔲 JS test harness для delivery engine

---

## 11. Установка

См. [README.md](README.md) — Quick Start за 5 шагов.

## 12. Связанные документы

- [README.md](README.md) — установка и quick start
- [SECURITY.md](SECURITY.md) — threat model
- [LICENSE](LICENSE) — MIT

