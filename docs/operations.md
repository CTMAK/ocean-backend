# Эксплуатация Ocean Backend

## Компоненты и границы

| Модуль | Ответственность |
|---|---|
| `api`, `auth` | DTO, локальные пароли и Bearer-сессии PostgreSQL, права на ресурсы, polling операций |
| `commands`, `core` | Транзакционный допуск, scopes, capacity, шифрование |
| `worker`, `lifecycle` | Durable шаги и последовательность RPC |
| `chat` | Encrypted история, durable outbox, вложения и WebSocket |
| `reconciliation`, `rpc` | Сверка по mTLS с Storage и Node, безопасные ошибки |
| `migrations` | Схема PostgreSQL и Alembic |

Storage обслуживает файлы, grants, fencing и поколения checkpoint. Node
управляет контейнерами, mount и native staging. Backend вызывает только их
API. Пара сертификат/ключ Backend Storage и пара Node Controller настраиваются
независимо. Приватные конфиги и ключи остаются на доверенном хосте.

## Реестр и готовность

Реестр меняется доверенной локальной командой `registry`. Уникальные ID Node и
endpoint закрепляются при регистрации. `enabled` и `slots` можно обновить.
У каждого worker первого этапа один фактически настроенный Storage endpoint.
Backend сверяет URL, identity, `docker`, `test-v1`, статическую capacity и
поддержку `session.lease_update` по inventory. Поле `configured_not_probed`
описывает предел inventory. Работоспособность пары подтверждает lifecycle
с scoped grant. Podman trial `9444` исключён из размещения.

`/live` проверяет процесс. `/ready` показывает отдельно доступность PostgreSQL,
наличие живой authority и доступность зависимостей. Администратор видит
расхождения в `/api/v1/admin/diagnostics`. Тело ответа и логи не содержат
необработанных upstream исключений. Для прокси отключите запись заголовков
Authorization и тел запросов. JSON-журнал исполнителя содержит trace ID и ID
шага RPC. Повторяющееся диагностическое состояние пишется при изменении.

## Сессии, файлы и восстановление

Захват каталога и резервирование слота выполняются в одной транзакции.
При запуске `test-v1` браузерная запись разрешена до приёма первого turn.
Приём turn закрывает допуск новых записей в scope. Переход `grant.phase=agent`
ждёт исходов записей, принятых до барьера. Agent phase сохраняется для
последующих turns. При save допуск закрывается до завершения lifecycle.

`file.stat` возвращает SHA-256 revision обычного файла из `file.read`, поскольку
Storage `file.stat` отдаёт только метаданные. Между этими RPC возможна запись,
поэтому для чтения согласованной пары содержимое/ревизия используйте
`GET /files/content`. Обычный пользовательский путь не включает `.agents`.
Checkpoint и file payload ограничены 16 MiB на стороне Storage.

Если API-процесс перезапустился, принятые задания остаются в PostgreSQL.
Если перезапустился исполнитель, новый процесс сначала берёт advisory lock
и выполняет сверку. Сетевой сбой после записи `Sent` означает возможный внешний
эффект. Для поддерживаемых RPC повтор использует прежний ID и envelope.
Для файлового RPC после неопределённого ответа операция остаётся в
`RecoveryRequired`, конфликтующий scope закрыт. Сравнение текущей ревизии с
ожидаемой помогает оператору расследовать исход, однако наблюдение содержимого
само по себе не доказывает историю записи.

`Saving` может содержать подтверждённый checkpoint при ещё удерживаемом scope.
`Finished` публикуется после durable checkpoint, cleanup и fencing. Если Node
подтвердил `SaveFailed` и остановку writers, новый запрос save с новым ключом
использует предусмотренный контрактом повтор checkpoint. Операции с
`OutcomeUnknown`, истёкшим grant или удерживаемым staging требуют ручной
диагностики. Сохраните журналы, статусы и сведения о версии, сопоставьте trace ID
и RPC ID, проверьте Storage и Node по авторизованным интерфейсам. Снимок
inventory не освобождает lock. Операции force-unlock и recovery-import в API
отсутствуют.

При штатной остановке исполнителя дождитесь завершения текущего цикла. При
принудительном завершении последующий запуск сверит устойчивые записи.
Развёртывание на общей VM требует отдельной БД Backend, отдельной учётной записи
и проверки маршрута до обоих существующих сервисов. Сценарий установки Backend
не требует перезапуска Storage или Node и не изменяет Docker, FUSE или ZFS.

## Вход пользователей

`POST /api/v1/auth/login` принимает `username` и `password`, возвращает
`access_token`, `token_type=bearer` и `expires_in`. Ответ нельзя записывать в
логи. `GET /api/v1/auth/me` требует Bearer и возвращает UUID, логин и роль.
`POST /api/v1/auth/logout` отзывает текущую сессию и возвращает 204.
У auth-маршрутов нет `Idempotency-Key`: повтор login создаёт отдельную сессию.
Повтор logout с уже отозванным токеном возвращает 401.

Сессии и ограничения попыток общие для всех процессов API. Изменение пароля
через CLI атомарно отзывает все сессии пользователя. Восстанавливать БД нужно
вместе с существующим ключом шифрования Backend; отдельный signing key для
входа не требуется. Истёкшие сессии и старые счётчики удаляются при входе.
Изменение роли пользователя учитывается на следующем API-запросе.

Для миграции используйте `alembic upgrade head`, замените блок `clerk` на
`auth` с теми же `origins` и создайте локальный вход существующему UUID через
`user-create --existing-user`. Перезапускаются только Backend API и worker.
Storage/Node PKI, grants и состояние активных сессий не изменяются миграцией.

Чат `/chat`, протоколы и backup attachments описаны в [chat.md](chat.md).

## Caddy на отдельном сервере локальной сети

На стенде 15.11.2026 API переведён на `0.0.0.0:8080` через systemd drop-in
`/etc/systemd/system/ocean-backend-api.service.d/lan.conf`.
Пример: [ocean-backend-api-lan.conf](../examples/ocean-backend-api-lan.conf).
После установки drop-in: `sudo systemctl daemon-reload` и
`sudo systemctl restart ocean-backend-api`. В `auth.origins` конфигурации Backend
добавлен `https://ocean.rowolfs.ru` для CORS и проверки WebSocket Origin.

На отдельном Caddy upstream должен указывать на LAN-адрес Backend:

```caddyfile
ocean.rowolfs.ru {
    reverse_proxy 192.168.1.93:8080
}
```

Проверены `http://192.168.1.93:8080/ready` и
`https://ocean.rowolfs.ru/ready`: HTTP 200, database/orchestration/dependencies true.
Настройка listener сохраняется при перезапуске systemd; контейнеры агентов при
перезапуске HTTP API продолжают работать независимо.
