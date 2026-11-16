# Справочник HTTP и WebSocket API

Сверено 15.11.2026 с `api.py`, `chat.py`, `terminal.py` и OpenAPI установленного
Backend. Основа URL: `https://ocean.rowolfs.ru/api/v1`.
Полные DTO и HTTP-коды: [openapi.json](openapi.json),
[Swagger стенда](https://ocean.rowolfs.ru/docs). WebSocket описан отдельно ниже.

## Авторизация

| Метод | Путь | Вход и результат |
|---|---|---|
| GET | `/auth/register` | `{enabled}` — доступность самостоятельной регистрации |
| POST | `/auth/register` | `{username,password}` → 201 `{id,username,admin:false}`; без Bearer |
| POST | `/auth/login` | `{username,password}` → `{access_token,token_type,expires_in}` |
| GET | `/auth/me` | UUID, username, admin текущего пользователя |
| POST | `/auth/logout` | Отзыв текущего токена, 204 |

Защищённые методы требуют `Authorization: Bearer <токен пользователя>`.
Clerk/JWT не принимаются. Токены opaque, в PostgreSQL хранится SHA-256.
Обычный login выдаёт 43200 секунд; auth.session_ttl настраивается в пределах
300–86400 секунд. Регистрация включается `auth.registration_enabled`;
при отключении POST возвращает 403. [Правила и ошибки](registration.md).
Отдельного API выдачи постоянных API keys, refresh и самостоятельного
восстановления пароля нет. Администрирование аккаунтов выполняет серверная CLI.
Индивидуально продлённые оператором записи auth_sessions
проверяются по их собственному expires_at; это не изменение login TTL.
Токены и пароли в документацию и Git не включаются.

## Общие правила операций

Мутации проектов/файлов и lifecycle сессий требуют `Idempotency-Key`.
Ответ 202 содержит `{operation_id,status_url}`, также возвращается Location.
`GET /operations/{id}` даёт status/stage/result/error/outcome_known.
Статусы: Queued, Running, Succeeded, Failed, RecoveryRequired. При потере ответа
повторять неизменный запрос с прежним ключом. Повтор другого payload с тем же
ключом — конфликт. Нельзя объявлять RecoveryRequired успешным или снимать lock
по таймауту. Сообщения/вложения используют UUID URL, control — UUID поля id;
их ответы 202 не являются lifecycle operation polling.

Списки проектов/сессий: `limit=1..100` (по умолчанию 50), cursor UUID из next_cursor;
ответ `{items,next_cursor}`. Ресурсы проверяются по владельцу и выданным областям; чужие UUID
не дают доступа. Ошибки содержат code/message/trace_id; X-Trace-Id дублирует ID.

## Проекты и файлы

| Метод | Путь | Данные / результат |
|---|---|---|
| POST | `/projects` | `{name,quota_policy}` → операция создания |
| GET | `/projects` | Собственные проекты, пагинация |
| GET | `/projects/{id}` | Владелец через auth; id/name/status/storage_id/quota_policy |
| GET | `/projects/{id}/files?path=` | Имена элементов папки в entries |
| GET | `/projects/{id}/files/stat?path=…` | type/size/mode/mtime_ns/revision; include_revision=false отключает чтение хеша |
| GET | `/projects/{id}/files/content?path=…` | Base64 content и SHA-256 revision |
| PUT | `/projects/{id}/files/content?path=…` | `{content,expected_revision}` → операция записи |
| POST | `/projects/{id}/directories` | `{path}` → операция создания папки |
| POST | `/projects/{id}/files/rename` | `{path,target,expected_target_revision}` → операция переименования |
| DELETE | `/projects/{id}/files?path=…&expected_revision=…` | Удаление файла с ревизией либо пустой папки |

На стенде quota_policy=`test`. Пути относительные, пустая строка — корень
для list/stat и запуска сессии. Для мутаций корень, traversal и служебные пути
запрещены. Файл до 16 MiB. `expected_revision:null` означает создать без
перезаписи; изменение требует хеш предыдущего содержимого. Для согласованной
пары байтов/ревизии использовать content: stat метаданных и чтение ревизии —
два отдельных Storage RPC. Запись/топологические изменения ограничены phase/locks.
Рекурсивного DELETE нет: UI собирает список, подтверждает и удаляет снизу вверх.
При конфликте останавливается и сообщает о частично выполненных действиях.

## Сессии

| Метод | Путь | Назначение |
|---|---|---|
| POST | `/projects/{id}/sessions` | `{path,title?,agent_type,interface}` → операция запуска |
| GET | `/projects/{id}/sessions` | Список; path фильтрует точное совпадение scope |
| GET | `/sessions/{id}` | UUID, проект, scope, агент, статус, epoch и подтверждения lifecycle |
| POST | `/sessions/{id}/stop` | Остановка chat-v1/terminal-v1, затем fencing и освобождение scope |
| POST | `/sessions/{id}/resume` | Возобновление Stopped/fenced chat-v1 на том же worker с прежним UUID |
| POST | `/sessions/{id}/turns` | Только test-v1: `{text}`, до 4096 UTF-8 байт |
| POST | `/sessions/{id}/save` | Только test-v1: quiesce/checkpoint/finish/revoke |

agent_type: codex/claude/opencode либо служебный ocean-test. interface: chat или
terminal (default). Для настоящего чата явно передавать `interface:"chat"`.
Работающий агент не завершается от закрытия вкладки. Его scope конфликтует с
предками и потомками, другой агент в занятую папку не запускается. Terminal-v1
native resume не поддерживается. Для test-v1 resume использует Finished generation.

## Чат и вложения

| Метод | Путь | Вход и результат |
|---|---|---|
| GET | `/sessions/{id}/chat/events?after=0&limit=64` | items событий после sequence; limit 1..100 |
| PUT | `/sessions/{id}/chat/messages/{UUID}` | `{text,attachments?:[UUID],model?:string}` → id/status |
| PUT | `/sessions/{id}/chat/attachments/{UUID}` | `{filename,media_type,content:Base64}` → метаданные |
| GET | `/sessions/{id}/chat/attachments/{UUID}` | Байты вложения с MIME/именем |
| POST | `/sessions/{id}/chat/control` | `{id:UUID,action,…}` → подтверждение приёма |
| GET | `/agent-connections` | connected/configured/account_login/device_login по агентам |

Один активный turn на сессию, text до 65536 UTF-8 байт, до 8 attachments.
Вложение 1 байт–8 MiB; суммарно 64 MiB/сессию. PNG/JPEG/GIF/WebP, PDF,
text/plain, text/markdown, application/octet-stream. Изображения проверяются
по сигнатуре; поддержку модальности определяют native агент и модель.
Повтор message/attachment UUID с иным содержимым возвращает конфликт.

| action control | Дополнительные поля |
|---|---|
| cancel | turn_id UUID; остановить именно этот ответ |
| auth_start | Начать вход; URL/код приходят событиями auth |
| auth_cancel | Отменить текущий вход |
| auth_code | code, до 2048 печатных ASCII символов; только Claude |
| answer | request_id UUID, answers: объект question ID → массив строк |

Codex/OpenCode используют ChatGPT Device Code. Claude — нативный
`claude auth login --claudeai` со ссылкой и вводом кода в Ocean. Успешный вход
сохраняется отдельно от конфигов. Control auth_code не сохраняет код как сообщение.
Выбор модели передаётся со следующим сообщением; каталог приходит событием models.
Примеры вопросов: [models-questions.md](models-questions.md).

## Настройки

| Метод | Путь | Назначение |
|---|---|---|
| GET | `/agent-settings` | Три личные конфигурации |
| GET | `/agent-settings/{agent}` | agent_type/filename/configured/revision/content |
| PUT | `/agent-settings/{agent}` | `{content:string,expected_revision:SHA256|null}` |

codex → config.toml, claude → settings.json, opencode → opencode.json.
До 64 KiB UTF-8; TOML либо JSON-объект. Настройки в приватном файловом каталоге
Backend, не в проектном workspace. Применяются к новым сессиям; native resume
сохраняет HOME прежней сессии. Успешное переключение на account auth — отдельное
явное действие с применением в текущем процессе и будущей личной конфигурации.

## WebSocket

Чат: `wss://ocean.rowolfs.ru/api/v1/sessions/{UUID}/chat`.
Первый frame в течение 5 секунд:

```json
{"type":"auth","token":"<токен пользователя>","after":0}
```

Сервер: attached, event, state, error. event содержит sequence/kind/turn_id/
item_id/text/data. Виды событий: user, ready, delta, message, tool, tool_delta,
turn_started, turn_completed, models, model, question, question_answered,
question_closed, auth, usage, activity, error, delivery_error.
После auth клиент отправляет только `{"type":"ping"}`; сообщения и control идут
по HTTP. Для reconnect сохранять последний sequence; повтор истории не запускает
новый агент. После resume ждать ready текущего epoch.

Терминал: `/api/v1/sessions/{UUID}/terminal`; первый frame auth с offset вместо after.
Ввод: `{type:"input",id:UUID,content:Base64}`, размер терминала:
`{type:"resize",cols,rows}`. Сервер: attached/output/ack/exited/error.
Неподтверждённый ввод автоматически не повторять. Браузерный Origin проверяется;
HTTPS домен включён в auth.origins. Отключение socket не вызывает stop.

## Готовность и диагностика

`GET /live` и `GET /ready` находятся вне /api/v1 и доступны без токена.
ready возвращает database/orchestration/dependencies; при неготовности HTTP 503.
`GET /api/v1/admin/diagnostics` требует admin и показывает findings/storages/workers.
Управление реестром выполняет CLI, HTTP регистрации worker нет.
Основные ошибки: 401 токен, 403 права, 404 ресурс, 409 конфликт/блокировка,
413 размер, 422 параметры, 429 login throttle, 502/503 upstream/готовность.

## Области совместного доступа (16.11.2026)

Приглашение принимает `target_kind: project|directory|file` и относительный
`path`. По умолчанию выдаётся весь проект. Проекты содержат `access` — список
`{kind,path,role}`. Участники и приглашения включают область; для изменения
конкретного разрешения используйте его `id` из списка участников.
Подробный контракт и ограничения: [совместный доступ](project-sharing.md).

## Запись при Running native session

Обычный PUT files/content сохраняет CAS. Если владелец папки — свежий Running
native session на Node с capability workspace_write=cas-v1, Backend направляет
запись через тот же scoped grant Node, с путём относительно корня сессии.
Операция связывается с сессией, immutable grant/epoch сохраняются в её
зашифрованном input. Повторы используют один RPC ID и Node journal.
RevisionConflict оставляет агент работающим; неизвестный исход сохраняет
RecoveryRequired и directory lock. На старом Node остаётся DirectoryLocked.
Создание каталогов, удаление и переименование в активной папке не разрешены.

Capability переносится в кеш workers только после совместимого mTLS inventory:
поддерживается точное значение `cas-v1`. Если Node больше его не сообщает,
поддержка удаляется при следующем наблюдении. Это проверено отдельно для
отсутствующего, неизвестного и некорректного значения; ручное включение
capability в БД не используется.

Проверены 90 Backend/PostgreSQL тестов, включая новое направление записи,
обе native interfaces, CAS, lost ACK, идемпотентность и прежнюю блокировку
для Node без capability. Изменение HTTP OpenAPI для файловой записи не требуется.

## Редакторы и общие агенты

Нативные сессии входят в доступ редактора проекта/папки: история, сообщения,
вложения, вопросы, stop/resume и terminal WSS. Корень сессии должен входить
в область editor; доступ к файлу и reader не открывают агента. Session дополнен
created_by/can_manage_account. Новая сессия берёт профиль запускающего,
resume сохраняет профиль создателя. Auth control остаётся личным.
Полный контракт: [совместный доступ](project-sharing.md#общие-сессии-редакторов).


## Простой чата и освобождение capacity

Session дополнен `last_activity_at` (timestamptz). `agent_idle_timeout=300`
по умолчанию завершает простаивающий chat-v1 обычной lifecycle-операцией;
успешная автоматическая остановка возвращает status=Stopped, reason=IdleTimeout.
Новая ручка или браузерный heartbeat не нужны. История сохраняется; существующий
POST /sessions/{id}/resume запускает новый epoch той же сессии и сбрасывает таймер.
Running turn, неизвестный исход, операции сохранения и устаревшее наблюдение
защищают от автоостановки. Подробная политика: [чаты](chat.md#автоостановка-простаивающих-чатов).
