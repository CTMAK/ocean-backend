# Структура и развёртывание Backend

```text
ocean_backend/
  api.py                 HTTP DTO, маршруты, admission и web_technic_preview
  auth.py                scrypt, opaque Bearer-сессии и login throttle PostgreSQL
  sharing.py             приглашения, роли проекта и идемпотентность
  config.py              Settings, Timing, внешние ссылки на private config
  core.py                Secrets, DB, пути и проверка пересечений
  commands.py            ownership, идемпотентный допуск, scope locks и slots
  worker.py              Execution, authority, renewal и устойчивые RPC шаги
  lifecycle.py           prepare/start/save/stop/resume последовательности
  reconciliation.py      сверка Storage/Node и незавершённых операций
  rpc.py                 mTLS Client, envelopes и известность исхода
  chat.py                outbox, encrypted history, attachments и WebSocket
  terminal.py            авторизованный PTY WebSocket relay
  agent_settings.py      приватные конфиги пользователя и проверка revision
  cli.py                 registry, worker и локальное управление пользователями
  web_technic_preview/   HTML/CSS/JS, редактор файлов, chat и terminal
migrations/versions/     0001 control, 0002 auth, 0003 session metadata, 0004 chat, 0005 sharing
examples/                безопасные конфиги и systemd LAN drop-in
tests/                  PostgreSQL fixtures, контракт, recovery и VM runners
docs/                   API, архитектура, ADR, отчёты и диаграммы
deploy/                 инструкции развёртывания и обновления
scripts/                экспорт и проверка OpenAPI
.github/                CI и шаблоны задач
.githooks/               локальные проверки Git
```

## Границы ответственности и типы

Settings/Timing задают конфигурацию и допустимые budgets. Secrets шифрует записи
и считает fingerprint. Execution выполняет operation по сохранённым RPC steps;
Client не принимает URL от браузера. Pydantic DTO ограничивают входы HTTP.
Node владеет Docker/FUSE/native HOME, Storage — datasets/grants/fencing.

## Развёртывание

Два systemd процесса: ocean-backend-api и ocean-backend-worker; приложение
`/opt/ocean-backend/app`, venv `/opt/ocean-backend/venv`, private config в
`/etc/ocean-backend`. PostgreSQL database ocean_backend; тесты — отдельная БД.
Личные конфиги: `/var/lib/ocean-backend/agent-configs/<user>/<agent>/…`;
вложения: `/var/lib/ocean-backend/chat-attachments/<session>/<attachment>`.

Backend обращается к Storage .90:8443 и Node .92:9443 по разным mTLS identities.
На стенде API слушает 0.0.0.0:8080 для Caddy в локальной сети; при запуске на одной
машине с Caddy достаточно loopback. HTTPS Origin включается в auth.origins.
Порядок настройки: PostgreSQL/ключ/config → migrations → registry → users →
worker/API → HTTPS proxy. Секреты не входят в исходники или frontend bundle.

## Навигация

Основной сценарий показан в [архитектуре](architecture.md), ошибки и recovery —
в [эксплуатации](operations.md). [Чат](chat.md), [native resume](session-resume.md),
[адаптация основного фронтенда](frontend-migration.md).
