# Общий порт APS и личных редакторов

Исходный main 70e9fc466301918d0c8c3afe1db6975d198fc6de. Изменения SESSION.md и каталога задачи принадлежат ведущему. До исправления конфигурация Podman с `shared_listener` отклонялась при чтении. Маршрутизация по имени IDE включалась только для Docker.

Добавлен общий порт для подписанного launcher с отдельными адресами APS и IDE на `aps.localhost`. Тип изоляции остаётся Podman. При входе по IP запрос открытия возвращает адрес для подключения через SSH до обращения к исполнителю. Имя хоста, порт и домен IDE сверяются с конфигурацией.

- `aps_test tests/app/server/test_ide_gateway.py::test_ppwms_listener_routes_only_personal_editor_origins` из [плана](plan.md) до правки выявил 1660_WORKSPACE_RUNTIME_CONFIG. После изменения прошёл за 4,96 с. Расширенная проверка с обменом по WebSocket прошла за 5,56 с.
- `aps_test tests/app/server/test_ide_gateway.py tests/app/server/test_ide_http.py tests/app/server/test_docker_ide.py` дал 13 успешных проверок за 20,85 с. Пик 273,48 МиБ. Использован установленный planner 0.1.1.

Тест проверил вход, билет, передачу HTTP и WebSocket через Unix-сокет, отклонение неправильного Host и неподходящего подтверждения Docker. Ответ исполнителя Podman имитирован, на конечном сокете работало тестовое приложение. Проверку самого code-server в браузере проводит ведущий. Хост владельца не менялся.
