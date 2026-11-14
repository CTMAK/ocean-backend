# Ocean Backend

Первый интеграционный этап Ocean. Авторизованный API управляет проектами Ocean
ZFS, терминальными CLI-сессиями и `ocean-test/test-v1` на Ocean Node Agent. Для продолжения
сохранённой сессии Backend получает новый grant и запускает новый контейнер.

## Запуск

Нужны Python 3.15.2, PostgreSQL 18.6+ и два комплекта mTLS.
Пользователи, хеши паролей и сессии входа хранятся в PostgreSQL.
Скопируйте [пример конфигурации](examples/config.json) в закрытый каталог и
укажите разрешённые `auth.origins`, срок сессии `auth.session_ttl` и ссылки на сертификаты.
Передайте через окружение процесса:

- `OCEAN_CONFIG` — путь к JSON конфигурации.
- `OCEAN_DATABASE_URL` — PostgreSQL URL с отдельной ролью и отдельной БД Backend.
- `OCEAN_SECRET_KEY_FILE` — путь к файлу из 32 случайных байтов, доступному
  учётной записи Backend. При восстановлении БД нужен соответствующий ключ.

```bash
python3.15 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[test]'
alembic upgrade head
python -m ocean_backend.cli registry examples/registry.json
python -m ocean_backend.cli user-create admin --admin
```

Запустите два процесса под одной конфигурацией:

```bash
python -m ocean_backend.cli worker
uvicorn ocean_backend.api:create_app --factory --host 127.0.0.1 --port 8080 --no-access-log
```

HTTP слушает loopback. Для доступа с другой машины используйте доверенный HTTPS
прокси. Выполните `POST /api/v1/auth/login` с JSON `username` и `password`,
затем передавайте полученный `access_token` в `Authorization: Bearer …`.
`GET /api/v1/auth/me` возвращает текущего пользователя,
`POST /api/v1/auth/logout` отзывает текущий токен.
Для изменений проектов, файлов и сессий передавайте `Idempotency-Key`. После `202 Accepted`
опрашивайте URL из заголовка `Location`. Для файлов используйте Base64 и
`expected_revision` в запросе записи. `null` разрешает создать новый файл.

## Терминальные сессии MVP

`/terminal` открывает минимальный браузерный клиент: выберите проект, задайте
тему и каталог, выберите Codex, Claude Code или OpenCode. CLI работает в отдельном
контейнере; закрытие вкладки отключает только браузер. Сессия остаётся в списке
проекта под тем же UUID. Остановка выполняется отдельной кнопкой.

[Модель данных, HTTP/WebSocket протокол, доступ и ограничения](docs/terminal-sessions.md).
Для стенда без публичного HTTPS-прокси используйте SSH-туннель:

```bash
ssh -N -L 18080:127.0.0.1:8080 "demian:ocean-backend@95.31.166.227" -p 2222
```

Откройте `http://localhost:18080/terminal`. Трафик между машинами защищён SSH.
Для публикации браузерного клиента нужен HTTPS-прокси с WebSocket upgrade.

## Документация

- [ADR](docs/decisions/0001-backend.md)
- [Механизмы, структура и эксплуатация](docs/operations.md)
- [OpenAPI](docs/openapi.json)
- [Отчёт о проверках](docs/test-report.md)

## Локальные пользователи и переход с Clerk

Публичная регистрация отсутствует. Администратор создаёт пользователя через
`python -m ocean_backend.cli user-create USERNAME`; пароль вводится дважды
без отображения. Логин содержит 3–128 ASCII символов из `a-z`, цифр и `_.@+-`,
нормализуется в нижний регистр. Пароль содержит не менее 12 символов,
не более 1024 байтов UTF-8. Пароли хешируются scrypt (N=2¹⁷, r=8, p=1) с
индивидуальной случайной солью. Токены содержат 256 случайных битов;
БД хранит только SHA-256 токенов. Сессии по умолчанию действуют 12 часов.

- `python -m ocean_backend.cli password USERNAME` меняет пароль и отзывает все токены пользователя.
- `python -m ocean_backend.cli admin USERNAME` назначает администратора.
- `python -m ocean_backend.cli user-create USERNAME --existing-user UUID` привязывает
  локальный вход к существующему владельцу и сохраняет его проекты и операции.

Миграция `0002` добавляет таблицы без изменения UUID пользователей. Старые поля
`issuer` и `subject` сохраняются как история identity, но больше не участвуют
во входе. В конфигурации замените `clerk` на `auth` из примера. Старые JWT Clerk
после переключения не принимаются. Сначала подготовьте локальные учётные записи
существующих владельцев; пароли Clerk не импортируются.

Неудачные попытки входа ограничены в БД: 5 на логин и 30 на IP за 5 минут.
Успешный вход не сбрасывает счётчик IP. Разрешённые browser origins используются
для CORS; авторизация требует Bearer независимо от Origin. Токены не обновляются
автоматически: после истечения нужен новый вход. Восстановление пароля выполняет
администратор через CLI; email-верификация, MFA и вход через соцсети не реализованы.
