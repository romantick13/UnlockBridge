> English version: [CONTRIBUTING.md](CONTRIBUTING.md)

# Contributing to UnlockBridge

Спасибо за интерес к UnlockBridge.

Это security-sensitive проект: он связывает недоверенный браузерный ИИ-чат
с локальными инструментами и файловой системой. Поэтому качественные
артефакты, воспроизводимость и ясная модель угроз важнее количества Issues.

Цель этих правил — быстрее разбирать воспроизводимые проблемы, не тратить
время участников на догадки и не допускать регрессий в security boundary.

> **Коротко:** приложите артефакты, опишите сценарий, проверьте документацию,
> добавьте тесты к коду и не публикуйте уязвимости в открытых Issues.

---

## Что будет закрыто

Issue может быть автоматически закрыт автоматизацией репозитория без дальнейшего
рассмотрения, если в нём отсутствуют обязательные артефакты для воспроизведения,
недостаточно информации для повторения проблемы или ответ уже приведён в
документации проекта.

### Баг-репорты без артефактов

Сообщения вида «не работает», «получил ошибку» или «модель ничего не сделала»
без логов, trace и последовательности воспроизведения не позволяют
диагностировать проблему.

Минимум для bug report:

- Версия UnlockBridge или commit hash.
- Версия Windows, Python и Firefox.
- Точные шаги воспроизведения.
- Ожидаемый и фактический результат.
- Хвост `host_debug.log`.
- Dump `__dumpTrace()`.
- Исходный `[mcp-call]` блок, если модель успела его вывести.

Не сообщайте об уязвимостях безопасности в публичных Issues. Следуйте порядку, описанному в [SECURITY_RU.md](SECURITY_RU.md).

### Feature request без задачи

Не начинайте запрос с готового решения:

```text
Добавьте Chrome.
Добавьте инструмент X.
Сделайте автоподтверждение.
```

Сначала опишите задачу и ограничения:

```text
Я использую <сценарий>.
Мне необходимо <результат>.
Текущий поток не подходит, потому что <причина>.
Ограничения и риск: <данные / workspace / trust boundary>.
```

Maintainer может предложить другой способ решения или отклонить функцию,
если она конфликтует с security model проекта.

Перед открытием feature request проверьте [TODO.md](TODO.md). Некоторые идеи
уже находятся в roadmap, а некоторые сознательно не поддерживаются, потому что
они ослабляют human gate или добавляют несоразмерный риск.

### Вопросы, уже отвеченные документацией

Перед созданием Issue проверьте:

- [README.md](README.md) — установка, quick start и troubleshooting.
- [ARCHITECTURE.md](ARCHITECTURE.md) — архитектура, protocol и trust boundaries.
- [SECURITY.md](SECURITY.md) — threat model, attack vectors и residual risks.
- [CONFIG_MAP.md](CONFIG_MAP.md) — владельцы конфигов и runtime-файлов.
- [TODO.md](TODO.md) — roadmap и запланированные возможности.

Issue с уже документированным ответом может быть закрыт со ссылкой на
соответствующий раздел документации.

### Security discussion без threat model

Фраза «а что, если атакующий сделает X?» сама по себе недостаточна для
security issue или design change.

Сначала прочитайте [SECURITY.md](SECURITY.md). Если ваш сценарий не покрыт,
укажите:

- Атакующую сторону и её возможности.
- Входную точку.
- Предусловия эксплуатации.
- Пошаговый сценарий.
- Ожидаемый impact.
- Почему существующие уровни защиты не предотвращают атаку.
- PoC, test case или минимальный пример, если это возможно.

Новая воспроизводимая атака или неучтённая trust boundary особенно ценны.

### Off-topic и неконструктивные обращения

Issues и PR должны быть связаны с UnlockBridge: его кодом, документацией,
тестами, архитектурой, безопасностью или roadmap.

Оскорбления, флуд, политические и религиозные споры, а также обсуждения,
не содержащие проверяемого технического содержания, могут быть закрыты или
удалены.

---

## 🐛 Bug report: обязательный шаблон

Скопируйте этот шаблон в новый Issue и заполните все применимые поля.

```markdown
## Environment

- Windows version:
- Python version: output of `python --version`
- Firefox version:
- UnlockBridge version:
- Git commit hash:
- Adapter/site: `chat.z.ai` / GLM, or another tested adapter:
- MCP server status:
- `MCP_REQUIRE_TOKEN` value:

## What I did

Exact reproduction steps:

1.
2.
3.

Example:

1. Started `.\start_server.cmd`.
2. Loaded `mcpbridge/ext/manifest.json` through `about:debugging`.
3. Inserted the contract through the UnlockBridge popup.
4. Sent: `Read the first 500 bytes of README.md.`
5. The model returned `[mcp-call]` with `call_id: "call-1"`.

## Expected result

Describe the expected behavior.

Example:

```text
The read result is inserted into the browser chat input field.
```

## Actual result

Describe the observed behavior.

Example:

```text
No result appeared. The popup showed connected. The MCP server was running.
```

## Artifacts

### 1. `host_debug.log`, last 30 lines

```powershell
Get-Content mcpbridge\host_debug.log -Tail 30
```

Paste output here:

```text
...
```

### 2. Extension trace

Open:

```text
Firefox → about:debugging → Inspect → background → Console
```

Run:

```javascript
copy(JSON.stringify(await __dumpTrace(), null, 1))
```

Paste the resulting JSON here:

```json
{}
```

### 3. Model output

Paste the exact `[mcp-call]` block produced by the model, if one was produced:

```text
[mcp-call]
...
[/mcp-call]
```

## Additional context

Include screenshots, relevant configuration fragments with secrets removed,
or any recent changes to the environment.
```

> ⚠️ Перед публикацией удалите secrets: bearer token, абсолютные пути с личными
> данными, содержимое `.env`, ключи, пароли, приватные source files и любые
> персональные данные.

---

## 🔒 Сообщение об уязвимостях

**Не публикуйте security vulnerabilities в открытых Issues, Discussions или PR.**

Для сообщения об уязвимости используйте процедуру из [SECURITY.md](SECURITY.md).

При сообщении приложите по возможности:

- Тип уязвимости.
- Затронутую версию, tag или commit.
- Затронутые файлы и функции.
- Предусловия.
- Пошаговый reproduction scenario.
- Minimal proof of concept.
- Ожидаемый impact.
- Предложение mitigation, если оно есть.

Публичное раскрытие до согласования исправления может подвергнуть риску
пользователей проекта и затруднить coordinated disclosure.

---

## 💡 Feature requests

Feature request рассматривается как описание задачи, а не как готовое
техническое решение.

Хороший запрос отвечает на вопросы:

```markdown
## Problem

Какой конкретный сценарий сейчас невозможен или неудобен?

## Desired outcome

Какой результат нужен пользователю?

## Constraints

Какие platform, browser, workspace, trust boundary или security constraints важны?

## Security impact

Ослабляет ли функция human gate, workspace isolation, token isolation,
auditability, budgets или routing policy?

## Alternatives considered

Какие обходные варианты уже пробовали и почему они не подходят?
```

Не все feature requests будут приняты. Возможность может быть отклонена, если
она:

- Ослабляет обязательное подтверждение человеком.
- Даёт модели обходной путь к записи на диск.
- Увеличивает поверхность утечки секретов.
- Требует непроверенного доверия к браузерному DOM или внешнему MCP-серверу.
- Не имеет достаточно ясного user scenario.
- Создаёт постоянную сложность поддержки без достаточной пользы.

Некоторые примеры сознательно ограниченных или отложенных возможностей:

- `delete` и `move` — отдельный уровень риска и отдельная confirmation model.
- `allow_auto_approve=true` — только для isolated test data; не production mode.
- CORS wildcard `["*"]` — запрещён.
- Непроверенные browser adapters — не считаются поддерживаемыми.

---

## 🧭 Философия проекта

Перед contribution ознакомьтесь с этими принципами:

1. **Модель — недоверенный планировщик.**  
   Prompt не является security boundary.

2. **Человек — финальная инстанция для записи.**  
   Изменения, ослабляющие human gate, по умолчанию не принимаются.

3. **UnlockBridge — замок, а не нянька.**  
   Проект контролирует путь к файловой системе, но не гарантирует качество,
   корректность или безопасность кода, предложенного моделью.

4. **Артефакты важнее обещаний.**  
   Код без воспроизводимого сценария и тестов — гипотеза, а не готовый patch.

5. **Fail closed лучше тихой деградации.**  
   Неясный ACL, повреждённый config, неизвестный tool или нарушение policy
   должны приводить к отказу, а не к разрешению по умолчанию.

6. **Новые возможности оплачиваются security review.**  
   «Это просто добавить» не является достаточным основанием для изменения
   security-sensitive компонентов.

---

## 🔀 Правила Pull Request

### Перед созданием PR

1. Проверьте, нет ли уже Issue или roadmap-задачи.
2. Для security-sensitive изменений сначала откройте Issue с design proposal.
3. Не включайте в PR не связанные с задачей рефакторинги.
4. Не добавляйте локальные файлы, secrets, database files или debug logs.
5. Обновите документацию, если меняется protocol, configuration, tool surface,
   trust boundary или user-visible behavior.

### Один PR — одна связная задача

Один Pull Request должен реализовывать один bug fix, одну feature или один
логически цельный documentation update.

В описании PR укажите:

- Какую проблему решает изменение.
- Почему выбран именно этот подход.
- Что изменилось в trust boundary, policy или protocol, если изменилось.
- Какие тесты были добавлены или обновлены.
- Какие риски или ограничения остаются.

### Тесты обязательны

Минимальная проверка:

```powershell
pytest mcpbridge/tests
```

Все тесты должны быть зелёными.

Если меняется JavaScript parser, delivery engine, popup workflow или DOM adapter,
добавьте или обновите соответствующие JS assertions/test harness.

Если изменение относится к:

```text
gateway
policy
path guard
routing guard
store
transaction state machine
token handling
ACL
workspace validation
```

тесты должны покрывать как успешный путь, так и отказ по policy.

### Security-sensitive изменения

Изменения в следующих компонентах требуют Issue с согласованным design proposal
**до** открытия PR:

```text
gateway.py
policy.py
host.py routing logic
path validation
symlink / junction handling
store.py and transaction state transitions
commit / reject controls
token handling
ACL behavior
Native Messaging boundary
browser adapter trust assumptions
```

Такой Issue должен описывать:

- Threat model.
- Существующее поведение.
- Предлагаемое изменение.
- Возможные bypass scenarios.
- Отрицательные тесты.
- Rollback или migration strategy, если применимо.

### Стиль и документация

- Комментарии и внутренняя эксплуатационная документация пишутся на русском.
- Public README, Architecture и Security документация поддерживаются на английском;
  русские версии должны сохранять технические идентификаторы и номера разделов.
- Не переводите имена файлов, API, config keys, MCP tools, error codes, trace stages
  и JSON fields.
- Сохраняйте единообразие терминов: `workspace`, `human gate`, `Native Host`,
  `routing guard`, `prepared transaction`, `commit token`, `readOnlyHint`.

### Зависимости

Не добавляйте новую dependency без предварительного обсуждения.

Текущий минимальный проверенный dependency set:

```text
fastapi
uvicorn
sse-starlette
pyyaml
requests
```

В Issue или PR с новой dependency укажите:

- Зачем она нужна.
- Почему задачу нельзя решить стандартной библиотекой или существующими зависимостями.
- Security и supply-chain impact.
- Лицензию.
- Размер и runtime impact.
- Что произойдёт, если dependency недоступна или скомпрометирована.

---

## Checklist для PR

Перед отправкой убедитесь, что:

```markdown
- [ ] PR решает одну связанную задачу.
- [ ] Я проверил README, ARCHITECTURE, SECURITY и TODO.
- [ ] Я не добавил secrets, tokens, локальные config files, SQLite DB или logs.
- [ ] Я добавил или обновил тесты.
- [ ] `pytest mcpbridge/tests` проходит.
- [ ] Я обновил документацию, если изменил protocol, config, tools или behavior.
- [ ] Security-sensitive изменение предварительно обсуждено в Issue.
- [ ] Я описал риски, ограничения и способ проверки изменения.
```

Спасибо за вклад в проект.
