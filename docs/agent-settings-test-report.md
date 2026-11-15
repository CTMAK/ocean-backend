# Настройки агентов и сохранение входа: 14.11.2026

Исторический отчёт указанной даты. Актуальное состояние и новые проверки — [общий отчёт](test-report.md), [возобновление](session-resume.md).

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

## Развёртывание и проверка основного стенда

Обновление применено 14.11.2026 после разрешения пользователя на остановку
активного Codex. Предыдущая сессия `458e2737-a29a-4bf2-b5dd-d377f577e83a`
завершена через stop API с подтверждённым Storage fencing. Затем обновлены
Node (`f45597c`) и Backend (`30619c3`), readiness: database/orchestration/
dependencies = true.

Резервные копии:

- Node: `/var/backups/ocean-node-agent/agent-settings-20261114T181712Z`.
- Backend: `/var/backups/ocean-backend/terminal-20261114T183044Z`.

В **18:33:11 UTC** завершён дополнительный browser suite уже на основном API
8080: три настоящих агента получили конфиги, сохранённые через форму/редактор,
запустились с правильным owner UUID и UID 1000, пережили закрытие вкладки и
переподключились к тому же container ID/PID. Запись файла внутри каждого
контейнера прочитана через Backend → Storage, затем каждый fixture штатно
Stopped/fenced. У другого пользователя Codex auth.json отсутствовал: чужой вход
не перенёсся. Ошибок браузера и WS error frames не было.
[Машинный результат](test-results/agent-settings-live-2026-11-14.json).
Тестовые настройки возвращены к исходным значениям, browser login tokens отозваны.

Для владельца проекта создана новая работающая сессия Codex
`d948631f-fd69-4e01-a54a-09b4a393ec6f` в прежнем каталоге, с пометкой темы
«после обновления». Проверено: auth.json восстановлен в отдельный native HOME,
Codex login status распознаёт вход, native HOME принадлежит UID 1000, параметр
bypass sandbox присутствует в реальном Docker command. История старой беседы
автоматически не восстанавливалась; это новая сессия. CLI оставлен работать
для пользователя. Проверка login status сама по себе не является запросом к
модели или проверкой токена на стороне провайдера.

Browser login владельца → выбор новой сессии → WS attach и получение вывода
также проверены; ошибок JS/WS нет. После закрытия проверочной вкладки сессия
продолжает работать. [Результат](test-results/owner-terminal-attach-2026-11-14.json).
