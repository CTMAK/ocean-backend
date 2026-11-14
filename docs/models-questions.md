# Модели и интерактивные вопросы, 15.11.2026

Установлено на стенде: выбор модели в текущем разговоре со следующего сообщения
и карточки структурированных вопросов агента. Дополнительной миграции БД не
потребовалось. Backend и Node обновлены после согласованной штатной остановки
трёх пользовательских сессий; их файлы, история и подключения сохранены.

## Выбор модели

Bridge получает каталог Codex через model/list текущего provider, Claude — через
initialize control response, OpenCode — через /provider с фильтром connected.
В текущий каталог добавляется фактическая текущая модель из native событий.
На браузер передаются только ID, display name и resolved model, без provider
options, ключей или содержимого приватной конфигурации.

Выбор передаётся как необязательный `model` в существующем PUT chat/messages.
Он входит в fingerprint и encrypted outbox; изменение модели при повторе
того же UUID даёт IdempotencyConflict. Запрос без model сохраняет прежний контракт.
Node проверяет тип/размер ID, Bridge — наличие ID в native каталоге.

Codex получает turn/start.model, Claude — set_model с подтверждением control
response, OpenCode — prompt_async.model {providerID, modelID}. Разговор и контейнер
сохраняются. Фактическая модель отображается над чатом и у конкретного ответа;
выбор следующей модели не переименовывает предыдущие ответы. Выбор браузера
запоминается отдельно для каждой сессии. Каталог native CLI может включать модели,
к которым конкретный аккаунт не имеет доступа: окончательный доступ определяет
провайдер, ошибки показываются в чате. Для custom endpoint модель означает
идентификатор, сообщённый провайдером; Ocean не определяет реально загруженные веса.

## Вопросы

Codex item/tool/requestUserInput, Claude AskUserQuestion control_request и
OpenCode question.asked переводятся в общее question событие. UI показывает
варианты с описаниями, radio/checkbox, свободный ответ и кнопку отправки. Ответ
возвращается в тот же native request; это не новое пользовательское сообщение.
Повтор отправки использует тот же command UUID. Bridge сохраняет pending question
до успешной передачи ответа; question_answered и question_closed сохраняются в
зашифрованной истории Backend и восстанавливаются после открытия вкладки.
Завершённые вопросы доступны для чтения, повторно ответить нельзя.

Обычный вопрос в тексте модели остаётся обычным сообщением: интерактивная карточка
появляется, когда агент использует структурированный инструмент вопросов.

## Проверки

- Backend/PostgreSQL: 46 PASS, [JUnit](test-results/models-questions-backend-2026-11-15.xml).
- Node VM: 74 PASS, [результат](test-results/models-questions-node-2026-11-15.json).
- Все три настоящих pinned CLI: текст, image, shell tool, model switch в той же
  native сессии, cancel — PASS. Claude и OpenCode: настоящий native question →
  ответ → продолжение — PASS. [VM runner](test-results/models-questions-native-2026-11-15.json).
- Codex structured question/reply проверен adapter unit test; в native VM runner
  генерация вопроса Codex не принуждалась. Поле native_question_answer=false в
  отчёте означает отсутствие этого сценария в runner, а не отрицательный результат.
- [Browser fixtures](test-results/models-questions-browser-2026-11-15.json):
  выбранная модель в следующем сообщении, отдельные подписи моделей ответов,
  reconnect, один/несколько вариантов, свой ответ и readonly история вопросов.
  [Скриншот](test-results/models-questions-2026-11-15.png).

Native runner использует локальную deterministic модельную fixture и временный
workspace без FUSE. Он не подтверждает доступ к платным моделям или качество
их ответов. Пользовательские контейнеры при подготовке не перезапускались.

## Первичные источники

- [Codex App Server](https://learn.chatgpt.com/docs/app-server); дополнительно
  схемы, сгенерированные установленным Codex 0.169.0.
- [Claude Agent SDK](https://code.claude.com/docs/en/agent-sdk/typescript) и
  [реализация control protocol](https://github.com/anthropics/claude-agent-sdk-python/blob/main/src/claude_agent_sdk/_internal/query.py).
- [OpenCode server](https://opencode.ai/docs/server/); установлен OpenCode 1.19.5.

## Проверка установленной версии

[Полный Backend → Node → CLI → Storage сценарий](test-results/models-questions-deployed-2026-11-15.json)
проверяет три независимые сессии последовательно, смену модели в каждой, ответ на native вопросы
Claude/OpenCode, повтор control с тем же UUID без дубликата, files через FUSE,
историю и WebSocket reconnect. Модельный upstream — локальная fixture.
[Браузер на стенде](test-results/models-questions-deployed-browser-2026-11-15.json)
проверяет native названия моделей и сохранённые ответы на вопросы.

Приватные backups: Backend `/var/backups/ocean-backend/models-20261114T212404Z`,
Node `/var/backups/ocean-node-agent/models-20261114T212417Z`.

Во время проверки пользователь уже запустил новый Codex в корне проекта.
Он оставлен работающим; тесты использовали по одному свободному слоту,
проверочные сессии штатно остановлены. Пользовательская сессия не прерывалась.
