# Настройки агентов и сохранение входа: 14.11.2026

Backend: **40 PASS**, Python 3.15.2 / PostgreSQL на Linux VM Ocean-backend,
27,37 с, отдельная БД ocean_backend_test, уникальные схемы. [JUnit](test-results/backend-agent-settings-junit.xml).
9 новых тестов проверяют реальные приватные файлы, изоляцию пользователей,
TOML/JSON validation, CAS и retry, неизменный launch snapshot в зашифрованном
operation input и передачу owner/config в prepare. Storage/Node RPC в этом suite
моделируются fixtures; это не проверка настоящего Docker/FUSE.

Node: **59 PASS**, Python 3.12.3 на Linux VM, 4,336 с; также локальный прогон.
Новые проверки: конфиг в native path, перенос credential JSON между сессиями
одного пользователя, отсутствие переноса другому пользователю, сохранение
последней корректной авторизации при частичной записи, запрет symlink и FIFO.

Браузер Chromium / Playwright проверил отдельный preview API на Backend:
настоящий Ocean login, дерево проекта, чтение файла через Storage API, создание
TOML Codex / JSON Claude / JSON OpenCode через форму, отказ неверному JSON,
редактирование исходного текста и повторное открытие после reload. Ошибок JS
не было. [Результат](test-results/agent-settings-browser-2026-11-14.json).

Отдельная проверка на Node запустила все три настоящих pinned CLI через новый
Runtime в временных тестовых workspace: процессы работают, нативный конфиг
доступен UID 1000, параметры отключения внутренней sandbox/approvals присутствуют.
Этот прогон не использовал FUSE и не отправлял запросов к моделям.

С настоящим Codex в отдельном контейнере и browser WebSocket bridge проверены:
клавиша Esc и кнопка Esc возвращают с OAuth экрана в меню; полный URL входа,
разбитый TUI на четыре строки, распознаётся как одна ссылка; обычная длинная
ссылка открывается в отдельной вкладке без opener; pending input до disconnect
не повторяется, ввод после reconnect принимается; TerminalUnavailable вызывает
attach к тому же UUID. OAuth авторизация тестового контейнера не завершалась.

В старом native HOME пользовательской сессии найден auth.json. `codex login
status` в отдельном контейнере с этим HOME, readonly mount и network=none
распознал сохранённый вход. Это проверка локальных credentials, не проверка
действительности токена у провайдера. Перенос в приватный cache выполнен после
сверки session UUID с owner UUID в PostgreSQL. Credentials не включены в отчёты.

См. [протокол и ограничения](terminal-sessions.md): cache авторизации локален Node,
история диалогов между UUID автоматически не переносится; синтаксически корректный
конфиг может содержать неподдерживаемую конкретным CLI настройку. Работа редактора
по-прежнему соблюдает directory locks и revision/CAS Storage.
