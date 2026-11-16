# Терминальные сессии MVP

Пользователь владеет проектами через `projects.owner_id`; каждый проект имеет
сессии через `sessions.project_id`. UUID сессии Ocean не является ID разговора
внутри Codex/Claude/OpenCode. Native conversation ID выбирает сам CLI.

## Метаданные PostgreSQL

`sessions` хранит:

| Поле | Назначение |
|---|---|
| `id` | UUID сессии Ocean, неизменный при переподключении браузера |
| `project_id` | Проект; владелец определяется через `projects.owner_id` |
| `title` | Тема, заданная пользователем, 1–200 символов |
| `scope` | Каталог запуска относительно проекта; пустая строка — корень |
| `agent_type` | `codex`, `claude`, `opencode` либо прежний `ocean-test` |
| `harness_version` | `terminal-v1` для CLI, `test-v1` для тестового harness |
| `worker_id`, `grant_id`, `epoch` | Привязка к runtime и scoped Storage grant |
| `status` | Launching, Running, Exited, Stopping, Stopped либо RecoveryRequired |
| `created_at` | Создание новой сессии; для старых записей — время миграции 0003 |
| `last_attached_at` | Последнее подтверждённое подключение браузера |
| `stopped_at` | Подтверждённое явное завершение |

Каталог и UUID проекта нельзя менять через терминальное соединение. Создание
проверяет ownership, допустимый путь, пересечение scope и capacity. Конфликтующий
каталог удерживается на весь период работы процесса, включая отсутствие браузера.

## HTTP API

Создание возвращает `202` и operation polling, как прежний API:

```http
POST /api/v1/projects/{project_id}/sessions
Authorization: Bearer <Ocean token>
Idempotency-Key: <unique key>
Content-Type: application/json

{"title":"Исправить вход","path":"backend","agent_type":"codex"}
```

После `Succeeded` получите `session_id`. `GET /api/v1/projects/{project_id}/sessions`
и `GET /api/v1/sessions/{session_id}` возвращают тему, каталог, агента, статус и даты.
`POST /api/v1/sessions/{session_id}/stop` явно завершает терминальную сессию.
Отсутствие `agent_type` сохраняет прежний режим `ocean-test`; terminal-клиент
всегда выбирает конкретный CLI. `/turns`, `/save` и `/resume` остаются для
тестового harness; terminal-v1 отвергает их без изменения runtime.

Принятый stop сначала закрывает допуск терминального ввода. Node останавливает
и удаляет контейнер, подтверждает закрытие FUSE mount; Backend отдельно получает
Storage `grant.revoke`/fencing ACK. Только после этого публикует Stopped и
освобождает Directory Lock и reservation. Неизвестный исход удерживает scope.

## WebSocket

`/api/v1/sessions/{session_id}/terminal` принимает владельца проекта либо
редактора, чья область включает корень сессии. Reader и editor отдельного файла
не получают терминал. WebSocket не создаёт контейнер и не запускает новый процесс.
В браузере применяется `wss://` за HTTPS-прокси либо локальный `ws://` через
SSH-туннель. На стенде публичный HTTPS/WSS-прокси этим изменением не настраивается.

Первое сообщение, в течение пяти секунд:

```json
{"type":"auth","token":"<Ocean token>","offset":0}
```

Токен не помещается в URL, логи или Docker environment. Origin браузера должен
соответствовать configured origins либо origin страницы Backend. После проверки
пользователя, ownership и Node runtime сервер возвращает `attached`.

Ввод и размер окна:

```json
{"type":"input","id":"<canonical UUID>","content":"<Base64 UTF-8 bytes>"}
{"type":"resize","cols":120,"rows":32}
```

Ввод ограничен 8192 байтами на сообщение. Node сохраняет fingerprint operation ID
и ACK, поэтому повтор того же ID с теми же данными не вводит текст второй раз.
Неизвестный исход не повторяется автоматически с новым ID. Размер — 2–500 строк
и колонок. Ответы: `ack`, `output`, `exited`, `error`. `output` содержит Base64,
`start_offset`, `next_offset`, `truncated`, `alive`.

Backend обращается к Node по mTLS: `terminal.input`, `terminal.resize` и
`terminal.read`. Вывод читается каждые 250 мс, до 32 KiB за RPC. Node держит
последние 2 MiB вывода в памяти. Новый браузер получает доступный хвост;
`truncated=true` явно обозначает потерю раннего вывода. Полная история терминала
не обещается. Аутентификация и ownership перепроверяются перед каждым вводом
и не реже пяти секунд при выводе. На процесс API допускается до 32 соединений.

При disconnect закрываются только задачи WebSocket relay. Node-owned PTY,
процесс CLI и контейнер продолжают работать. Повторный attach использует тот же
UUID/grant/epoch; Backend worker продолжает renewal без браузера. Потеря grant,
отказ Storage или перезапуск Node по-прежнему переводят сессию в recovery;
автоматическое продолжение после аварии не обещается.

## Минимальный браузерный клиент

`GET /terminal` открывает отдельную страницу проверки MVP. Это клиент Backend,
основной frontend не изменяется. Страница поддерживает Ocean login, выбор
существующего проекта, создание сессии с темой/каталогом/CLI, список сессий,
подключение, переподключение и явное завершение. Закрытие вкладки не вызывает
stop или logout. Новый вход позволяет найти работающую сессию через проект.

xterm.js 5.5.0 и addon-fit 0.10.0 vendored из npm с проверкой SHA-512; их MIT
licenses включены в `ocean_backend/web`. Внешний CDN не требуется. Пароль Ocean
очищается после входа, токен страницы хранится в sessionStorage. Proxy должен
поддерживать WebSocket upgrade; idle timeouts не должны завершать runtime.

## Границы MVP

CLI запускается non-root в закреплённом образе с отдельным HOME, scoped FUSE
workspace и tmux. Node владеет внешним PTY; браузер не владеет процессом. Сеть
для CLI задаётся администратором Node (`none` или `bridge`); Bridge на стенде
обеспечивает вход в аккаунты и доступ к API провайдеров, не публикуя host ports.
CLI не получает Storage/Node private keys, Docker socket или Backend token.

Пользователь проходит вход и подтверждает действия внутри CLI. Совместимость
OAuth callback/device flows зависит от конкретного CLI; успешный логин в
провайдера и запросы к модели требуют отдельной проверки. Файлы проекта идут
через существующий FUSE subset (в частности, без symlinks/hardlinks, до 16 MiB
на файл), поэтому полная POSIX-совместимость dev tools не обещается.

После stop локальное agent state сохраняется в закрытом staging Node. Оно может
включать credentials и не переносится целиком в Storage checkpoint. Сохранение
native conversations, безопасный экспорт состояния, restart после остановки
и восстановление после аварии пока не реализованы для terminal-v1.

## Личные файлы настроек агентов

На `/terminal` дерево файлов проекта находится слева, под ним — «Настройки
агентов». Кнопка «Добавить» открывает редактор нативного файла и необязательную
форму «модель / адрес API / ключ». Форма формирует тот же редактируемый текст;
отдельного источника настроек для формы нет. Для Codex используется TOML,
для Claude Code и OpenCode — строгий JSON-объект. Пустой объект или TOML-комментарий
оставляют выбор модели самому агенту; вход через Device Code выполняется в CLI.

`GET /api/v1/agent-settings` возвращает список файлов без содержимого.
`GET/PUT /api/v1/agent-settings/{codex|claude|opencode}` читают/сохраняют файл
только текущего пользователя. PUT: `{content, expected_revision}`; создание
требует `null`, обновление — SHA-256 прочитанного файла. При конфликте возвращается
409, при неверном синтаксисе — 422 без замены файла. Повтор успешно сохранённого
PUT с тем же содержимым безопасен. Эти синхронные PUT используют revision/CAS;
не создают асинхронных операций и не требуют Idempotency-Key.

Настоящие файлы Backend: `<agent_config_dir>/<user UUID>/<agent>/<filename>`.
Параметр `agent_config_dir` в конфигурации Backend по умолчанию равен
`/var/lib/ocean-backend/agent-configs`. Каталог предоставляется системному
пользователю Backend; owner-каталоги 0700, файлы 0600. Он **не публикуется**
через StaticFiles и не является частью workspace проекта. Каталог необходимо
включать в приватный backup отдельно от дампа PostgreSQL. API-ключи могут
содержаться в этих файлах; содержимое не следует включать в Git или отчёты.

При submit нового terminal-v1 launch Backend фиксирует копию текущего файла в
зашифрованном operation input. Повтор launch с тем же Idempotency-Key использует
первую копию, даже если файл уже отредактирован. По mTLS передаются
`terminal_owner_id` и `agent_config`; публичный объект сессии их не раскрывает.
Node создаёт отдельный HOME для каждой сессии и записывает конфиг в нативное
место (`.codex/config.toml`, `.claude/settings.json`,
`.config/opencode/opencode.json`). Изменение шаблона не переписывает файлы уже
работающей сессии. Настройки проекта могут иметь собственный приоритет согласно
правилам CLI.

Авторизация сохраняется отдельно: Node переносит только известные credential
JSON-файлы между сессиями того же user UUID и того же агента. Cache находится
в `<staging>/agent-credentials/<user UUID>/<agent>`, вне container bind mounts.
Он обновляется при чтении терминала и при явном stop. Каждый компонент native
пути читается с O_NOFOLLOW; symlink, FIFO, неверный JSON и файлы более 1 MiB
не копируются. Повреждённая запись не затирает сохранённую авторизацию.
Рабочие каталоги и история двух сессий не объединяются. Этот cache локален
конкретному Node; перенос авторизации между разными Node пока не реализован.
Прежний вход можно перенести только после сверки session UUID с владельцем в БД.

Для этого стенда Codex запускается с `--no-daemon` и
`--dangerously-bypass-approvals-and-sandbox`, Claude Code — с
`--dangerously-skip-permissions` и `sandbox.enabled=false`, OpenCode — с runtime
permission `{"*":"allow"}`. Docker остаётся non-root, с прежними mounts,
cap-drop, readonly root и лимитами; Node socket и Storage credentials в CLI
не передаются. OpenCode permission настраивает разрешения действий, это не
переключатель отдельной ОС-песочницы.

Терминал поддерживает Esc с клавиатуры и отдельной кнопкой, кликабельные HTTP(S)
ссылки, в том числе URL входа, разнесённый TUI по нескольким строкам. Ссылки
открываются по клику в отдельной вкладке без window.opener. После временного
TerminalUnavailable клиент делает до трёх попыток attach к тому же UUID;
неподтверждённый ввод и буфер до disconnect не повторяются. Vendored
addon-web-links 0.11.0 проверен по npm SHA-512, MIT license включена.

Дерево проекта использует существующий Storage API. Для просмотра списка
`files/stat?include_revision=false` не читает содержимое каждого файла.
Текстовый редактор сохраняет через существующий revision/CAS API. Для области
работающего terminal-v1 агента сохраняется DirectoryLocked; картинки PNG/JPEG/
WebP/GIF доступны в превью.
