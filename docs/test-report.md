# Проверки Ocean Backend

15.11.2026, регистрация: **75 Backend тестов PASS**, включая 19 новых,
и 10 проверок регистрации через публичный Frontend. [Отчёт](registration-test-report.md).
Node и Storage в этой задаче не менялись и их наборы заново не запускались.

15.11.2026: текущий срез — **50 Backend / 85 Node / 33 Storage теста PASS**.
Вход Claude/OpenCode через выдачу нативных OAuth ссылок/кода и файловый API
проверены на установленном стенде. Реальный callback аккаунта завершает пользователь.
[Результаты](test-results/account-files-2026-11-15.json),
[API](api-reference.md), [HTTPS/Caddy](operations.md).

HTTPS /ready возвращает 200, WebSocket upgrade и Origin проверены через Caddy;
неавторизованный WS получает Unauthenticated. Это не тест реального model inference.
Ниже сохранены отдельные датированные этапы, их счётчики не являются текущим итогом.

15.11.2026: возобновление сохранённых чатов — **47 Backend / 81 Node PASS**,
три native CLI, настоящий API/FUSE и browser click resume. [Отчёт](session-resume.md).

15.11.2026: выбор моделей и интерактивные вопросы — **46 Backend / 74 Node PASS**,
нативные CLI, установленный API и браузер. [Отчёт](models-questions.md).

Чат 14.11.2026: **45 Backend / 71 Node PASS**, три native CLI, deployed
Backend/Node/FUSE/Storage и браузер. [Подробный отчёт](chat-test-report.md).

Актуальная проверка настроек агентов 14.11.2026: **40 Backend / 59 Node PASS**,
браузерная форма и нативные CLI. [Подробный отчёт](agent-settings-test-report.md).

Терминальный этап 14.11: **31 тест Backend, 55 тестов Node и три настоящих CLI в браузере**
прошли 14.11.2026. [Итоговый отчёт терминального MVP](terminal-test-report.md)
содержит JUnit, JSON browser results, UUID, окружение и границы проверок.

## Предыдущий этап: локальная авторизация

Подтверждённый прогон выполнен **14.11.2026 на Linux-сервере Ocean-backend**
(`192.168.1.93`): **27 тестов прошли**, авторизованный API и базовый lifecycle
проверены с реальными Storage и Node. Версии: Python 3.15.2, PostgreSQL 18.7.

## Локальная авторизация: проверка 14.11.2026

На VM `Ocean-backend` (`192.168.1.93`) новая версия проверена отдельно от
работающих служб в `/tmp/ocean-backend-local-auth-review`. Python 3.15.2,
PostgreSQL 18.7, отдельная БД `ocean_backend_test`. Команда:

```bash
OCEAN_TEST_DSN="dbname=ocean_backend_test user=ocean-backend host=/var/run/postgresql" \
  /opt/ocean-backend/venv/bin/python -m pytest -q -p no:cacheprovider
```

Результат: **27 passed in 20.72s**. Прежний тест Clerk заменён проверками
реального HTTP login/logout, expiry, password reset с отзывом всех токенов,
устойчивого throttle, нормализации логинов, индивидуальных солей,
привязки к прежнему UUID, ownership, роли администратора и CORS.
HTTP приложения и PostgreSQL реальны; внешние Storage/Node в этом прогоне
моделируются fixtures. OpenAPI перегенерирована из приложения: 19 путей.

Перед переключением сервиса сохранены custom-format дамп БД, конфигурация и
архив приложения в `/var/backups/ocean-backend/local-auth-20261114T130036Z`.
Прежний код сохранён в `/opt/ocean-backend/app-before-local-auth-20261114T130036Z`.
Миграция 0002 применена, блок конфигурации Clerk заменён на auth. Backend API
и worker перезапущены; `/ready` подтвердил database/orchestration/dependencies.
UUID прежнего владельца сохранён и связан с локальным логином. Учётные данные
хранятся только в закрытом файле вне проекта; в отчёт и Git не включены.

### Авторизованный API и реальный lifecycle

После переключения выполнен вход трёх локальных пользователей через
`POST /api/v1/auth/login` на работающем HTTP API `127.0.0.1:8080`.
`tests.smoke_vm.smoke` успешно выполнил создание проекта, mkdir, write/read,
launch → turn → save → resume → turn → save через реальные Storage
`192.168.1.90:8443` и Node Docker `192.168.1.92:9443`.
Проверены смена epoch, новое поколение checkpoint, cleanup и fencing.

Дополнительно успешны list/get проектов, list/stat файлов, rename/remove,
list/get сессий и operation polling. Прежний владелец сохранил UUID и доступ к
старому проекту, чужой проект получил 404. Обычные пользователи получили 403
на admin diagnostics, администратор — 200. Logout вернул 204, повторная
проверка пользователя тем же токеном — 401. Все выданные этим прогоном токены
отозваны. Fixture-проект не удалялся:
`9919f209-559c-428a-8ce4-433be78d98ef`, сессия
`a4c2e34a-b982-4bc9-8b76-405e3b585dd3` завершена после второго save.

Этот прогон подтверждает реальный базовый lifecycle и авторизованный API.
Сценарии с реальным обрывом TCP ACK, авариями VM и живым renewal
в прогоне 14.11.2026 не выполнялись.

## Локальное воспроизведение

`OCEAN_TEST_DSN` указывает на выделенную тестовую БД PostgreSQL. Роль теста
создаёт и удаляет собственные уникальные схемы. Тесты запускают миграцию и
работают через реальные транзакции, отдельные соединения и HTTP entry points.
В тестах process crash дочерний процесс реально завершается до отправки либо
после записи внешнего эффекта в fixture и до локального ACK.

```bash
python -m pip install -e '.[test]'
python -m pytest -q
```

Локальная проверка клиента использует TLS 1.3 и временные сертификаты двух
ролей. Поведение Storage и Node в сценариях lifecycle моделируется fixtures.
Проверка процесса и PostgreSQL реальна. В этом прогоне OpenZFS, Docker и FUSE
не участвовали.

| ID | Проверка |
|---|---|
| A01 | `test_ownership_idempotency_and_cas`, `test_login_logout_and_expiry` и `test_local_login_preserves_existing_owner_and_admin` |
| A02 | `test_real_postgres_contention[True]` и `test_path_and_timing` |
| A03 | `test_real_postgres_contention[False]` |
| A04 | `test_ownership_idempotency_and_cas` |
| A05 | `test_lost_acks_and_full_restore` и `test_storage_restart_and_node_outage_keep_locks` |
| A06 | `test_ownership_idempotency_and_cas` и `test_unknown_autosave_keeps_writer_barrier` |
| A07 | `test_lost_acks_and_full_restore` повторяет потерянный turn ACK с тем же ID |
| A08 | `test_renewal_ack_retries_and_expiry`, `test_storage_only_renewal_cannot_revive_expired_node` и сценарий на VM ниже |
| A09 | `test_renewal_ack_retries_and_expiry` и отдельный сценарий на VM ниже |
| A10 | `test_process_crash_grant_intent_and_reservation` в двух границах сбоя |
| A11 | `test_process_crash_between_save_stages` и `test_lost_acks_and_full_restore` |
| A12 | `test_lost_acks_and_full_restore` и `tests.smoke_vm` |
| A13 | `test_lost_acks_and_full_restore` и `tests.smoke_vm` |
| A14 | `test_save_failed_recovery_preserves_slot`, `test_unknown_autosave_keeps_writer_barrier`, `test_storage_restart_and_node_outage_keep_locks` |
| A15 | `test_lost_acks_and_full_restore`, `test_encrypted_envelopes_are_bound_to_record` и `test_tls_transport_wire_contract` |
| A16 | `test_no_podman_fallback` и `test_tls_transport_wire_contract` |

## Воспроизведение на VM

1. Подготовьте экземпляр Backend по [README](../README.md) на доверенном
   хосте. Используйте выделенную БД и отдельные fixtures. Проверка начинается
   с успешных `/live` и `/ready`. Для smoke получите токен через
   `POST /api/v1/auth/login`, передайте его в `OCEAN_TEST_BEARER` и запустите команду ниже.

   ```bash
   python -m tests.smoke_vm --url http://127.0.0.1:8080 --quota test
   ```

   Ожидаются два различных epoch, успешный turn в обоих, два разных поколения
   checkpoint, cleanup и fencing. Сопоставьте идентификаторы с Node inventory
   и журналами runtime. Fixture-проект сохраняется.

2. Для проверки пропавшего ответа создайте отдельный проект с именем
   `backend-vm-...`. Штатно остановите исполнитель Backend этого стенда и
   запустите вместо него команду ниже. Дождитесь `/ready`, затем создайте
   сессию в fixture-проекте. `ignore_ack` один раз игнорирует успешный ответ
   Storage. Сверьте неизменный ID в marker и двух попытках `grant.create`, один
   grant и одну reservation. Это игнорирование результата приложением.

   ```bash
   python -m tests.vm_fault_worker grant.create ignore_ack \
     --fixture-project "$FIXTURE_PROJECT" --marker ./grant-ack.fixture
   ```

3. Для проверки перезапуска используйте эту команду с отдельной fixture и
   `before_send`, затем с `after_effect`. В обоих случаях после кода выхода 72
   запустите штатный `python -m ocean_backend.cli worker`. Повторите для
   `session.checkpoint`, `session.finish` и `grant.revoke`, указав
   `--fixture-session`. Используйте свежий marker для каждого прогона. Пока
   исполнитель остановлен, проверьте polling операции, сохранённую стадию и
   удержание lock/reservation. После запуска проверьте прежний RPC ID, отсутствие
   повторного эффекта и публикацию `Finished` после последнего подтверждения.

4. Для renewal настройте тестовое окно TTL в пределах валидируемого бюджета.
   На новой Running сессии зафиксируйте первоначальный срок из журнала grant.
   Дождитесь `grant.renew` и `session.lease_update`. После первоначального срока
   запустите turn и save. Повторите с `ignore_ack` отдельно для `grant.renew` и
   `session.lease_update`; каждый шаг должен повторить собственный ID.
   В отдельном прогоне запустите `grant.renew after_effect`, дождитесь
   первоначального Node deadline с остановленным Backend, затем запустите
   штатный исполнитель. Ожидаются остановка writers, recovery и удержание lock.
   Случай revoke проверяется отзывом только grant своей fixture через
   административный Storage API до повторного запуска Backend. Проверьте
   `RecoveryRequired` и отсутствие нового writer. Часы VM оставьте штатными.

Реальный обрыв TCP во время ACK — отдельное испытание. Для него нужен
изолированный управляемый транспорт стенда. `ignore_ack` и `after_effect`
моделируют потерю результата на уровне приложения и не дают такого результата.
