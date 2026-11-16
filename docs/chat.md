# Чат Ocean

Основной интерфейс — `/chat` (также `/`). `/terminal` остаётся техническим
интерфейсом с PTY; ANSI-вывод не преобразуется в сообщения чата.

Пользователь выбирает папку в дереве и нажимает Codex, Claude Code или OpenCode.
Работающая chat-v1 сессия этого агента в выбранной папке открывается повторно.
При отсутствии настройки/сохранённого входа появляется простая форма подключения.
Codex и OpenCode поддерживают вход через ChatGPT с Device Code. Claude Code
использует нативный `claude auth login --claudeai`: пользователь открывает ссылку
и вставляет код в форму Ocean. API-ключ остаётся отдельным вариантом подключения. «Расширенные настройки»
открывают нативный конфиг с шаблоном. После сохранения данные применяются к новой
сессии. У уже работающей беседы сохраняется её первоначальная конфигурация.

Слева внизу находится «Сессии этой директории»: точное совпадение scope, без смешения
с соседними папками. Тема новой беседы автоматически берётся из первого сообщения.
Работающие сессии продолжаются в своих контейнерах после закрытия вкладки.
Нажатие на завершённый chat-v1 возобновляет его на том же worker с тем же UUID. Старые terminal-v1 не конвертируются
в структурированную историю; завершённый PTY не восстанавливается.

## Нативные протоколы

- Codex 0.169.0: `codex app-server --listen stdio://`, initialize, thread/start,
  turn/start, turn/interrupt, account/login/start, item notifications. Native
  thread ID сохраняется в отдельном native state сессии.
- Claude Code 2.1.325: persistent `--input-format stream-json --output-format
  stream-json --verbose --include-partial-messages`, control_request/interrupt,
  сообщения с image content blocks. Используется настоящий Claude Code binary.
- OpenCode 1.19.5: `opencode serve` на container loopback, session/prompt_async,
  SSE `/event`, session/abort, question replies. Локальный HTTP server защищён
  случайным паролем, порт не публикуется на хосте.

Фиксированный `chat_bridge.py` подключается RO отдельно от workspace. Он переводит
события нативных протоколов в сообщения, delta, tool/tool_delta, turn status,
вопросы, auth и usage. Агент продолжает сам выполнять команды и изменять файлы.
Дополнительная внутренняя sandbox выключена; внешние Docker ограничения сохранены.
На chat-контейнер выделяется до 1 GiB памяти, 1 CPU и 256 PID. Один контейнер
соответствует одной сессии; разные непересекающиеся папки допускают разные сессии.
Действующий directory lock защищает одну папку от второго агента одновременно.

## Доставка и история

Миграция 0004 добавляет chat_streams, chat_events, chat_turns, chat_attachments,
agent_connections. Текст сообщений и событий зашифрован существующим Secrets;
метаданные вложений хранятся отдельно. Backend worker обслуживает chat outbox
и забирает события независимо от подключённых браузеров.

Node сохраняет события в локальном SQLite spool вне container mounts. Cursor
Node подтверждается только следующим read после commit событий в PostgreSQL.
Неподтверждённый spool ограничен 16 MiB с backpressure; подтверждённые события
удаляются из spool, оставаясь в Backend. Потеря старого cursor обнаруживается
как ChatHistoryGap. После stop финальный spool доступен только для чтения по
сохранённой session/grant/epoch binding; команды и Storage-доступ не возобновляются.

PUT сообщения использует UUID в URL и fingerprint содержимого. Повтор с тем же
UUID/содержимым безопасен. Перед доставкой фиксируется intent; Node RPC journal
и отдельный command journal предотвращают повторную передачу Native stdin.
Неизвестный исход отображается отдельно, без нового turn ID и слепого повтора.
Одновременно выполняется один ответ на сессию. Cancel привязан к конкретному
turn UUID, чтобы повтор не остановил следующую беседу.

Browser WebSocket передаёт токен первым auth frame, cursor — номер события
Backend. История воспроизводится без повторного запуска агента. Участие пользователя
в нативном вопросе отправляется через chat/control; текст не интерполируется в
shell. Доступ проверяется через users → projects → sessions, включая историю
после stop. Origin и срок токена проверяются отдельно. Технический terminal
WebSocket не разрешён для chat-v1 контейнера.

Редактор проекта продолжает все его сессии; редактор папки — сессии с корнем
внутри своей области editor. История, send, вложения, cancel/answer и resume
используют ту же проверку. Reader и editor одного файла не получают native чат.
Создатель сессии и авторы новых сообщений фиксируются в БД. Новый запуск берёт
профиль запускающего, resume сохраняет исходный. События входа и auth control
доступны создателю профиля.

## HTTP и WebSocket

- `GET /api/v1/agent-connections`: состояние подключений текущего пользователя.
- Создание сессии: прежний `POST /projects/{id}/sessions`, `interface: "chat"`.
- Список: `GET /projects/{id}/sessions?path=<relative directory>`.
- `PUT /sessions/{id}/chat/messages/{UUID}`: `{text, attachments:[UUID], model?:string}` → 202.
- `GET /sessions/{id}/chat/events?after=0&limit=64`: последовательность истории.
- `POST /sessions/{id}/chat/control`: `{id: UUID, action, turn_id?, request_id?, answers?, code?}`;
  actions cancel, auth_start, auth_cancel, auth_code, answer.
- `PUT /sessions/{id}/chat/attachments/{UUID}`: `{filename, media_type, content:Base64}`.
- `GET /sessions/{id}/chat/attachments/{UUID}`: авторизованное скачивание.
- `WS /sessions/{id}/chat`: `{type:"auth", token, after:0}`, затем event/state frames.
  Ping: `{type:"ping"}`. Disconnect не вызывает stop.

## Вложения и отображение

Файл до 8 MiB, до 8 вложений в сообщении, до 64 MiB вложений на сессию.
Backend хранит исходник в `attachment_dir` (по умолчанию
`/var/lib/ocean-backend/chat-attachments`), файлы 0600, каталоги 0700.
Этот каталог нужно включать в приватный backup вместе с БД и ключом Secrets.
Node получает проверенную копию через mTLS и подключает `/attachments` RO.
Произвольные host paths и Docker options не принимаются.

Изображения PNG/JPEG/WebP/GIF передаются как native image blocks/localImage/file
parts; фактическая поддержка vision зависит от модели. Остальные файлы доступны
агенту по пути, их обработка зависит от инструментов контейнера. Preview и
скачивание проходят через авторизованный Backend; каталог не публикуется static.
Frontend отображает текст, код, ссылки и действия через DOM/textContent, без
исполнения HTML модели. Вставка картинки из буфера и drag/drop поддерживаются.

## Проверки и границы

46 Backend tests с настоящим PostgreSQL, 74 Node unit tests, browser fixtures и
manual VM runner `sudo PYTHONPATH=. python3 -m tests.chat_native_vm` проверяют
соответствующие слои. Native runner запускает все три pinned CLI с настоящими
протоколами, текстом, изображениями, shell tool и cancel; upstream — детерминированный
тестовый HTTP API, не платная модель. Workspace этого runner временный, без FUSE.
Полный deployed Backend/Node/FUSE сценарий фиксируется отдельно в отчёте.

Перенос живого native процесса на другой Node и автоматическое продолжение после
аварии не реализованы. PostgreSQL история сохраняется; explicit stop завершает
контейнер. Другая папка и новый агент требуют доступного административного слота.
Изображения брендов: Simple Icons (CC0), OpenAI icon из тега 13.0.0;
Claude/OpenCode получены с cdn.simpleicons.org и включены локально.

Выбор модели текущего чата и интерактивные вопросы: [models-questions.md](models-questions.md).

## Вход по аккаунту и файловые действия (15.11.2026)

Claude OAuth выполняется отдельным нативным CLI в том же приватном HOME. Одноразовый
код передаётся через `chat/control` (`auth_code`), не создаёт сообщения/события чата,
не сохраняется в журнал команд; в журнале Node остаётся только fingerprint.
Вывод процесса входа не транслируется в чат. Подтверждённый вход перезапускает
только SDK-процесс той же сессии, сохраняя thread ID; отмена оставляет SDK работающим.
Успешный вход выбирает аккаунт вместо личных Claude API/provider overrides.
OpenCode после ChatGPT OAuth выбирает модель OpenAI из нативного каталога; выбор
сохраняется в личном конфиге, другие пользовательские провайдеры остаются доступны.
Файлы credentials остаются в существующем приватном кеше Node для новых сессий.

В дереве есть «＋ Файл», «＋ Папка» и удаление рядом с каждым элементом.
Создание идёт в выбранной папке; новый файл не перезаписывает существующий.
Удаление папки подтверждается с числом элементов и выполняется через имеющиеся
Backend API по заранее собранному списку, снизу вверх. Для файлов проверяется
ревизия. При конфликте/ошибке последовательность прекращается; частичное выполнение
отображается пользователю. Новые элементы, появившиеся после сбора списка, не
удаляются. Блокировки занятых каталогов остаются на Backend/Storage.

Проверено: browser fixture — создание, запрет перезаписи, удаление непустой папки,
Claude code form, очистка кода, OpenCode account default и новая подпись;
реальный Claude 2.1.325 — SDK initialize, выдача OAuth URL, отмена без завершения SDK.
OAuth callback и рестарт той же native thread проверены локальным subprocess fixture.
Реальная авторизация чужой учётной записью не выполнялась: её завершает пользователь.

На стенде через Backend → Node → native CLI проверены выдача ссылки Claude и
ссылки/Device Code OpenCode, отмена входа и создание/чтение/удаление файла на Storage.
Полные результаты: `docs/test-results/account-files-2026-11-15.json`.
