# Архитектура Ocean Backend

Сверено с кодом и миграциями 0001–0004 на 15.11.2026. Backend установлен на
192.168.1.93:8080, HTTPS предоставляет отдельный Caddy для ocean.rowolfs.ru.
Python 3.15.2, PostgreSQL 18.7; версии Python-пакетов закреплены в pyproject.toml.
Clerk заменён локальной авторизацией; [ADR 0002](decisions/0002-local-auth.md).

## 1. Обзор системы

HTTP API и один orchestration worker используют PostgreSQL. API допускает
операции и обслуживает браузер; worker выдаёт grants, управляет Node, забирает
чат и продлевает leases. Прямого браузерного доступа к Node/Storage нет.

![[diagrams/overview.mmd]]

[Исходник Mermaid](diagrams/overview.mmd).

## 2. Диаграмма последовательности

При запуске scope/slot резервируются транзакционно, эффекты RPC сохраняются
отдельными устойчивыми шагами. Disconnect браузера не меняет lifecycle агента.
Показан chat-v1; test-v1 checkpoint отличается и описан в эксплуатации.

![[diagrams/sequence.mmd]]

[Исходник Mermaid](diagrams/sequence.mmd).

## 3. Диаграмма классов

Показаны реальные классы конфигурации, шифрования, RPC и исполнителя, а также
Pydantic DTO. HTTP handlers, auth, chat и lifecycle преимущественно функции;
на схеме им не приписаны вымышленные классы контроллеров или репозиториев.

![[diagrams/classes.mmd]]

[Исходник Mermaid](diagrams/classes.mmd).

## 4. Диаграмма сущностей и связей

Ключевой поднабор таблиц PostgreSQL; поля сокращены до идентификаторов и
существенного состояния. Полный DDL — migrations/versions. Legacy issuer/subject
сохраняют старую identity, login выполняется по local_credentials. Native CLI
SQLite/JSONL и пользовательские конфиги не являются таблицами PostgreSQL.

![[diagrams/erd.mmd]]

[Исходник Mermaid](diagrams/erd.mmd).

## Инварианты и ограничения

- Ownership проходит users → projects → sessions, включая события и вложения.
- Directory locks сравнивают путь по компонентам; предок/потомок конфликтуют.
- Один worker authority держит advisory lock; HTTP 202 не означает готовый эффект.
- Grant/envelope/чат шифруются существующим Secrets; ключ хранится вне БД.
- Токены входа хешированы; пароль scrypt; регистрация включается конфигурацией,
  имеет отдельный лимит запросов в БД; refresh API нет.
- Stop/fencing и подтверждение сохранения — разные барьеры; неизвестный исход
  оставляет lock/staging и RecoveryRequired, без автоматического force-unlock.
- Stopped chat-v1 возобновляется на прежнем Node с сохранённым HOME и новым epoch.
  Live migration и восстановление после потери диска Node не реализованы.
- Политика внешнего контейнера задаётся Node. Выключенная внутренняя CLI sandbox
  не означает полную виртуализацию ядра или защиту данных от root worker.

## Эксплуатация и сопровождение

[Структура](structure.md), [API](api-reference.md), [эксплуатация](operations.md),
[чат](chat.md), [возобновление](session-resume.md), [проверки](test-report.md).
Текущая актуализация сохраняется только в Git по запросу пользователя; Obsidian
не синхронизирован, прежняя точка MCP-синхронизации не продвигается.
