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

`/api/v1/sessions/{session_id}/terminal` принимает соединение только владельца
проекта. WebSocket не создаёт контейнер и не запускает новый процесс.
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
