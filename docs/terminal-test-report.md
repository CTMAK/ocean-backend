# Терминальный MVP: итоговая проверка 14.11.2026

Исторический отчёт указанной даты. Актуальное состояние и новые проверки — [общий отчёт](test-report.md), [возобновление](session-resume.md).

**31 тест Backend прошёл на Linux VM Ocean-backend за 23,25 с.** PostgreSQL
18.7, Python 3.15.2, отдельная БД `ocean_backend_test` с уникальными схемами.
[JUnit](test-results/backend-terminal-junit.xml) содержит результаты всех тестов.
В этом suite Storage и Node моделируются fixtures; PostgreSQL и HTTP/WS entry
points настоящие. Проверены ownership, auth/origin, сохранение темы/каталога/дат,
переподключение без второго start, stop с потерянным ACK и отсутствие renewal
для завершаемой сессии. Существующие проекты и UUID владельцев сохранены.

**55 unit tests Node прошли** на Python 3.12.3. Включены настоящий host PTY,
bounded output, protocol validation, input idempotency, освобождение capacity,
отказ prepare без созданного runtime, Exited и гонка watchdog/removal.
Fake runtime в unit tests не считается испытанием Docker/FUSE.

**Три настоящих CLI прошли браузерный сценарий** через Backend `.93`, Node `.92`
и Storage `.90`. Browser suite завершён в **15:04:03 UTC**: Chromium 142,
Playwright Core 1.65.1. [Машинный результат](test-results/terminal-browser-2026-11-14.json).

| CLI | Версия | UUID сессии | Итог |
|---|---|---|---|
| Codex | 0.169.0 | `8af3d5bd-00c5-4714-a035-2a0a05e7ab45` | PASS |
| Claude Code | 2.1.325 | `b9773073-c782-46e8-9680-031f05b946f9` | PASS |
| OpenCode | 1.19.5 | `42ac55af-9709-4cd6-9f16-3bd6f877f8ff` | PASS |

Для каждого: Ocean login → проект → каталог → тема и CLI → запуск → browser
WebSocket attach → resize → закрытие вкладки → новый login → список сессий
проекта → attach к тому же UUID, container ID и PID контейнера → запись
проверочного файла в контейнере и чтение через API/FUSE/Storage → явный stop →
Stopped/fencing. Ошибок browser page и WebSocket error frames в итоговом прогоне
нет. Вывод настоящих CLI отображался в xterm; пользователь мог выбрать способ
входа в агент. Файл проверки записывался `docker exec python3` под UID 1000:
это проверка доступа к workspace, не результат model inference.

Fixture-проект `90e20634-e9fe-4b89-bf49-d60ed112730b` сохранён. Контейнеры
завершены отдельным stop API, проекты и файлы не удалялись. Выданные browser
suite токены Ocean отозваны. Прежние диагностические fixtures также сохранены.

Миграция `0003` применена. Перед развёртыванием сохранены дамп БД, конфигурация
и предыдущий код в `/var/backups/ocean-backend/terminal-20261114T140734Z`;
предыдущий app — `/opt/ocean-backend/app-before-terminal-20261114T140734Z`.
Node source/config сохранялись перед каждым переключением в
`/var/backups/ocean-node-agent/terminal-*`. Private keys и account credentials
в исходники, JUnit и JSON browser report не включены.

В ходе подготовки найдены и исправлены: отсутствующий procps для Codex,
exec на container tmpfs для OpenTUI, resize через Docker Engine API,
занятый слот после Stopped, default tmux keys/status bar и гонка watchdog с
удалением контейнера. Итоговые browser results относятся к исправленной версии.

OAuth/API вход в провайдеров и запросы к моделям не выполнялись. Native
checkpoint/resume после stop или аварии не реализован для terminal-v1. Public
HTTPS/WSS proxy не настраивался: browser suite использовал локальный SSH-туннель;
между Backend, Node и Storage использовались существующие mTLS интерфейсы.
Основной frontend не менялся; проверочная страница доступна на Backend `/terminal`.
OpenAPI перегенерирована из приложения: 20 HTTP путей, WebSocket описан отдельно
в [протоколе терминальных сессий](terminal-sessions.md).
