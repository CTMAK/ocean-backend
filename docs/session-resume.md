# Возобновление чата по истории

Нажатие на Stopped chat-v1 запускает POST /sessions/{UUID}/resume и подключает
новый процесс к прежней переписке. UUID и native диалог сохраняются; epoch
увеличивается. Работающая сессия открывается без нового контейнера.

Возобновление допускается после fencing прежнего grant на том же Node.
Сохранённый native HOME и spool остаются локальными; если они недоступны,
запуск не подменяется новым пустым диалогом. Занятая папка возвращает конфликт.
Контроль владельца users → projects → sessions сохраняется. Технические
terminal-v1 sessions по-прежнему не имеют native restore API.

Frontend находится в ocean_backend/web_technic_preview; API assets URL остаётся
/terminal/assets. Package data также использует новый путь. Три конфигурации
Codex/Claude/OpenCode видны по умолчанию; кнопка добавления и подсказка убраны.
Заголовок: Ocean technical preview.

Проверки: 47 Backend tests/PostgreSQL, 81 Node tests; VM native runner подтвердил
у всех трёх CLI тот же thread ID, прежнюю историю в запросе модели и непрерывный
spool после stop/start. Native runner использует локальную модельную fixture;
платные API и миграция между Node не проверялись. Browser fixture проверяет
click resume, UUID, epoch, сохранение истории и обновлённый интерфейс.

## Установленный стенд

Backend и Node обновлены. Пользовательская сессия
`607165f3-bf16-4fe7-8c10-3ed9bbc2069d` в Frontend возобновлена с тем же UUID
и epoch 2; native ready подтверждён. Контейнер показывает 1048576 kB RAM,
1 CPU, sysinfo → EPERM; zoneinfo скрыт.

[Полный API/FUSE прогон](test-results/resume-deployed-api-2026-11-15.json)
создал три независимых чата, сохранил сообщения и native thread, выполнил
stop → resume → новое сообщение для каждого агента. UUID и прежняя история
сохранились, epoch 1→2. Тестовые сессии штатно остановлены.
[Browser на стенде](test-results/resume-deployed-browser-2026-11-15.json)
проверяет нажатие в истории и повторное возобновление в epoch 3.

[Backend JUnit](test-results/resume-backend-2026-11-15.xml),
[Node tests](test-results/resume-node-2026-11-15.json).
Модельный сервер успешных интеграционных прогонов — локальная fixture.

Приватные backups: Backend `/var/backups/ocean-backend/resume-20261114T222839Z`,
Node `/var/backups/ocean-node-agent/resume-20261114T222907Z`. В backup Node
сохранено также native состояние пользовательской сессии до обновления.
