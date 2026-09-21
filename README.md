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


Quick start (server + bridge, one venv)

python -m venv .venv.venv\Scripts\pip install -r requirements.txt -r requirements-bridge.txt

Server (terminal A):

.venv\Scripts\python server.py

Bridge host (terminal B):

cd mcpbridge..\ .venv\Scripts\python host_main.py

Проверка после установки

cd D:\UnlockBridge
.venv\Scripts\python -c "import fastapi, yaml, sse_starlette; print('server deps OK')"
.venv\Scripts\python -c "import sys; sys.path.insert(0, r'D:\UnlockBridge\mcpbridge'); import src.protocol, src.schema, src.store; print('bridge modules OK')"

bridge_config.json 
  "budgets": { "max_commits": 50, "max_files": 100, "max_bytes": 1048576 },

Три бюджета

Ключ
	
Лимит
	
Что ограничивает
max_commits: 50	50 подтверждённых записей	Сколько раз за окно модель может записать файл (2PC-commit после твоего approve)
max_files: 100	100 файлов	Сколько различных файлов модель может затронуть (чтение+запись)
max_bytes: 1048576	1 MiB (1048576 байт)	Сколько байт суммарно прочитано/записано
 
 
Зачем это нужно — три угрозы, от которых защищает

1. Зацикленный агент. Помнишь agent loop из глоссария? Модель в цикле может застрять: вызывать read_file → результат не нравится → снова read_file → ... → 500 итераций подряд. Без бюджета — пожирает твой трафик к бесплатному провайдеру, время, и лог. С бюджетом — на 101-м файле мост скажет «budget exhausted», модель получит внятный отказ и переключится на ответ.

2. Разболтавшаяся модель. Бесплатная модель иногда «расслабляется»: начинает переписывать файл 20 раз подряд, пересоздавать то, что уже создала. Лимит 50 коммитов превращает такое безумие в ограниченный, видимый эпизод вместо бесконечного.

3. Косвенный DoS на твой диск/сервер. Массовое чтение больших файлов (read_many по 10 файлов × 2 MiB...) — нагрузки мало по отдельности, много — в сумме. Байт-бюджет это гасит.
Как это сочетается с серверными лимитами (важно!)

защита на двух этажах:

Браузерный ИИ → [мост: budgets 50/100/1MiB] → [сервер: ACL + 2MiB/read + 1MiB/batch] → диск

Уровень
	
Защита
	
Характер
Мост (budgets)	«Сколько действий агенту можно за окно»	Политика пользователя — настраиваемая, мягкая
Сервер (ACL + MAX_READ_SIZE)	«Какие пути и размеры физически возможны»	Жёсткая граница — deny-by-default
 
 

Бюджет моста можно исчерпать — сервер всё равно не даст выйти за ACL. ACL можно «обойти» запросом маленьких файлов много раз — бюджет срежет количество. Слои дополняют друг друга: один — «куда можно», второй — «сколько можно».

Бюджеты — per-session: сброс при рестарте моста. Перезапустил bridge_host → счётчики на нуле. Это осознанный дизайн (зафиксировали в config-map), но помни: если когда-нибудь захочешь «суточные лимиты» — понадобится персистентный счётчик в bridge.db. Сейчас — не нужно, рестарт это и есть ручной сброс.

Поведение при исчерпании — что увидишь

1. Текущая атомарная операция ДОЗАВЕРШАЕТСЯ (не рвётся посреди)
2. В лог: «BUDGET EXHAUSTED: max_files 100/100»
3. Уведомление пользователю (popup/badge)
4. Режим: только чтение ИЛИ ожидание сброса (рестарт моста)

Практическая настройка под себя
Сценарий
	
max_commits
	
max_files
	
max_bytes
Осторожный (новый проект, мало доверия)	10	20	256 KB
Текущий (твой рабочий)	50	100	1 MiB
Доверенный (личный проект, давно)	200	500	8 MiB
 
 

Правило настройки: начни осторожно, поднимай по мере доверия — и это лучше, чем сразу щедро, потому что лимит, который ни разу не сработал, не проверен.




«debug log содержит содержимое ваших документов».

