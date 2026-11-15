# Чат Ocean: проверка 14.11.2026

Исторический отчёт указанной даты. Актуальное состояние и новые проверки — [общий отчёт](test-report.md), [возобновление](session-resume.md).

Чат установлен на Backend `192.168.1.93` и Node `192.168.1.92`.
`/` и `/chat` открывают новый интерфейс, `/terminal` — технический PTY.
Миграция 0004 применена. Node max_sessions и Backend worker slots увеличены
до 3. Настройки и credentials пользователей сохранены; согласованная сессия
OpenCode `160af962-f8c6-4394-9558-febcfb8d6591` штатно остановлена и fenced.

## Результаты

| Проверка | Результат | Артефакт |
|---|---|---|
| Backend, PostgreSQL 18.7, Python 3.15.2 | 45 PASS | [JUnit](test-results/chat-backend-2026-11-14.xml) |
| Node VM, Python 3.12.3 | 71 PASS | [Результат](test-results/chat-node-2026-11-14.json) |
| Три настоящих pinned CLI: текст, image, shell tool, cancel | PASS | [Native runner](test-results/chat-native-2026-11-14.json) |
| UI: три кнопки, onboarding, safe Markdown, streaming, настройки и история по папке | PASS | [Browser fixtures](test-results/chat-ui-2026-11-14.json) |
| Deployed Backend → Node → CLI: текст/image, повтор UUID, три независимых контейнера | PASS | [Полный сценарий](test-results/chat-deployed-2026-11-14.json) |
| Native shell → scoped FUSE → Storage, чтение через API | PASS | Тот же полный сценарий |
| Доставка без браузера, WebSocket reconnect с cursor | PASS | Тот же полный сценарий |
| Реальный браузер: вход Ocean, история трёх агентов, авторизованные image previews | PASS | [Browser на стенде](test-results/chat-deployed-browser-2026-11-14.json) |

Native CLI: Codex 0.169.0 (app-server), Claude Code 2.1.325 (stream-json),
OpenCode 1.19.5 (serve REST/SSE). Модельный HTTP upstream во всех новых
интеграционных проверках — детерминированная локальная fixture. Это проверка
реальных CLI, протоколов и инфраструктуры, без платных запросов к моделям.
Полный native runner использует временный workspace без FUSE; полный deployed
сценарий отдельно проверил настоящий FUSE и Storage с аккаунтом ocean-api-test.

Три тестовые сессии в отдельных папках существующего тестового проекта:

- Codex: `d1025e00-d496-479d-a5d6-19d6a5e20f30`.
- Claude: `13a70003-d6cf-4298-8e7c-34c4b16e6f73`.
- OpenCode: `b8656e1f-ed82-4f5e-988d-83d9dfaa8fdf`.

Все три были Running одновременно. После проверки штатно остановлены и fenced,
история осталась доступна. Исходные личные configs тестового пользователя
восстановлены; отозваны только токены входов этого прогона. Исходные проекты
не удалялись. В тестовых папках оставлены проверочные файлы.

Интеграционная проверка нашла влияние systemd UMask=0077 на доступ к RO
attachments. Исправлено явным mode 0755 для этой папки при сохранении 0700
session root; добавлен regression test и повторён полный сценарий.
В браузере также проверены раздельные ответы при повторяющихся native item IDs
в разных turn и отсутствие ошибочного баннера при штатном stop.

[Скриншот установленного чата](test-results/chat-deployed-2026-11-14.png).
Содержимое ответа на скриншоте сформировано тестовым upstream.

## Воспроизведение

Backend из исходников релиза на Backend VM:

```bash
sudo -u ocean-backend env \
  OCEAN_TEST_DSN="dbname=ocean_backend_test user=ocean-backend host=/var/run/postgresql" \
  /opt/ocean-backend/venv/bin/python -m pytest -q -p no:cacheprovider
```

Node из исходников на Node VM:

```bash
PYTHONPATH=.:/opt/ocean-zfs python3 -m unittest discover -q
sudo PYTHONPATH=.:/opt/ocean-zfs python3 -m tests.chat_native_vm
```

Manual native runner требует Docker, установленных pinned images и свободного
`172.17.0.1:19091`. Нельзя выполнять одновременно с другим fixture provider.

## Границы

Пользовательский OAuth вход и качество конкретной модели этим прогоном не
подтверждались. Возможность images зависит от выбранной модели. Закрытие вкладки
сохраняет агент. В прогоне 14.11 native resume ещё отсутствовал;
15.11 добавлено возобновление Stopped chat-v1 на том же worker с прежним UUID
([текущий контракт](session-resume.md)). PostgreSQL история остаётся. Миграция живого native процесса не реализована.
Один файловый scope допускает одного активного писателя, разные непересекающиеся
папки — независимые сессии в пределах трёх административных слотов стенда.

Приватные backups Backend: `/var/backups/ocean-backend/chat-20261114T200735Z`;
Node: `/var/backups/ocean-node-agent/chat-20261114T200800Z` и
`/var/backups/ocean-node-agent/chat-20261114T201200Z`.
