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
