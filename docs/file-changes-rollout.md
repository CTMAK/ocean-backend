# Выкладка общего файлового API — 16.11.2026

**Статус: выложено на основной стенд с подтверждения пользователя.**
Одна активная terminal-v1 сессия штатно остановлена авторизованным Backend API;
подтверждены Stopped, writers_stopped=true и fenced=true. Native state сохранён
на Node. Затем приостановлены Backend API/worker, обновлён Storage, запущены
новые Backend API/worker и переключён Frontend. Node и Caddy не перезапускались.

## Подготовленные версии

| Репозиторий | Ветка | Версия пакета |
| --- | --- | --- |
| https://github.com/CTMAK/ocean-zsf | main | e3695abacab9dd096e45d6a917916bfac3a8900e |
| https://github.com/CTMAK/ocean-backend | main | daaf84d61546c53edd9247ba0cf95a055e6fb78e |
| https://github.com/CTMAK/ocean-frontend-site | ocean-frontend-update | bb56b58377fe93c35fa260f6471da12ecd0a1a7a |

Пакеты загружены и установлены; SHA-256 проверены перед запуском:

- Storage .90: `/home/deploy/ocean-storage-file-changes.tar`, SHA-256
  `461f018680f459133bbc53debd5b42b8facef7be89860245331f96b7969c5884`;
  `/home/deploy/ocean-install-file-changes-storage.py`.
- Backend .93: `/home/deploy/ocean-backend-file-changes.tar`, SHA-256
  `add23973ce0c082c624be4116eaaf865ea9b99b11415599c88c787d5cf3240f6`;
  `/home/deploy/ocean-install-file-changes-backend.py`.
- Frontend .93: `/home/deploy/ocean-frontend-prepared-bb56b583.tar.gz`, SHA-256
  `15af595f54a69f74c63cbf1fbfc48e77a1ade0564a1e962642f00064d68e05a8`;
  `/home/deploy/ocean-file-changes-install-frontend.py`.

Backend и Storage установщики также сохранены в соответствующих репозиториях
как `deploy/install-file-changes.py`, Frontend — `deploy/install-release.py`.
Установщики выполнены на основном стенде; readiness прошёл.

## Выполненный порядок после подтверждения

1. Завершить active sessions/grants штатно. На .93 приостановить API/worker,
   чтобы во время окна не появлялись новые grants.
2. На .90 выполнить `sudo python3 /home/deploy/ocean-install-file-changes-storage.py
   /home/deploy/ocean-storage-file-changes.tar
   e3695abacab9dd096e45d6a917916bfac3a8900e` одной командой.
3. На .93 выполнить `sudo python3 /home/deploy/ocean-install-file-changes-backend.py
   /home/deploy/ocean-backend-file-changes.tar
   daaf84d61546c53edd9247ba0cf95a055e6fb78e` одной командой.
4. На .93 выполнить `sudo python3 /home/deploy/ocean-file-changes-install-frontend.py
   /home/deploy/ocean-frontend-prepared-bb56b583.tar.gz
   bb56b58377fe93c35fa260f6471da12ecd0a1a7a` одной командой.
5. Проверить ready, manifest/feed с авторизацией тестового пользователя и
   браузерную синхронизацию. Временно выбранная тестовая папка должна быть отдельной.

Установщики сохраняют исходники и закрытую metadata/PG backup, проверяют readiness
и возвращают прежние исходники при неудачном старте. Storage schema добавляется
автоматически; Backend остаётся на Alembic 0008. Откат пользовательских datasets
не выполняется. Source rollback сам по себе не является data restore.

HTTPS Caddy и production Frontend→Backend URL не меняются. Node перезапускать
не требуется. Предыдущий фронтенд сохранён: release `20261116-b207bf04`.
Текущий release: `20261116-bb56b583`.

## Проверки и границы

39 Storage tests, 127 Backend/PostgreSQL tests, TypeScript/ESLint/build и браузерные
сценарии, включая реальный Docker/FUSE, описаны в
[отчёте Frontend](https://github.com/CTMAK/ocean-frontend-site/blob/ocean-frontend-update/docs/file-changes-report.md).
Дополнительно подтверждены оба OpenZFS dataset snapshots и skip unchanged.
Тестовые services остановлены, отдельный FUSE снят, scoped grant отозван,
runtime token files удалены. Изолированные datasets/PG schema сохранены как fixtures.
Реальные Windows OS picker permissions не проверялись автоматически.

[Контракт API и архитектурное требование к будущему откату](file-changes.md).
Rollback API/UI не реализован по решению пользователя.

## Проверки после выкладки

- Public Frontend `/documents` и Backend `/ready` вернули 200.
- Все 12 сценариев `scripts/check-local-sync.cjs` прошли на
  `https://public.ocean.rowolfs.ru`, без page errors. Сценарий создал собственный
  проект тестового аккаунта, не изменял пользовательские проекты.
- Ещё 4 API проверки через публичный Frontend proxy: совпадение metadata version
  manifest/write event; delete event; идемпотентный snapshot с cursor; отказ 401
  анонимному читателю feed.
- Storage, executor, snapshot timer, Backend API/worker и Frontend активны.
- PG dump и SQLite metadata backup имеют права 0600. Предыдущие исходники и
  release сохранены установщиками. Браузерные дескрипторы проверялись в OPFS;
  нативный Windows picker требует ручной проверки.

Документационные коммиты после версий пакета не требуют перезапуска приложения.
Пароли и bearer tokens в отчёт не включены; временный файл тестовых credentials
удалён после проверок.

Последующее точечное исправление удаления непустых папок: Backend `47826b0`,
Storage `3784cd4`; [проверки и сверка инцидента](nonempty-remove-fix.md).

Следующее обновление только Frontend: `4cb1d1be`, release `20261116-4cb1d1be`.
Файл маркера теперь `1 saved at [время] │ [дата]` без `.txt`, оба значения в
формате локали браузера. Четыре публичные браузерные проверки прошли: ru-RU,
en-US, legacy migration/исключение upload, защита совпадающего имени. Backend,
Storage и Node при этом обновлении не перезапускались.
