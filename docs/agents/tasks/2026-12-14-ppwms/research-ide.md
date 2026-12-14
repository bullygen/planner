# Редактор после запуска PPWMS

На ревизии 232b92c в существующем контейнере с командами `container-install.sh` и `container-start.sh` воспроизводится путь к ошибке 1651. Проверка по исходникам, без доступа к серверу владельца. Адрес сервера, сертификаты и конфигурация его хоста неизвестны.

## Причина

1. В соседней рабочей копии PPWMS метод `src/ppwms/runtime.py:Podman.create` создаёт контейнер с каталогом `/workspace`. Сокет Podman в него не передаётся.
2. [Установка приложения](../../../../deploy/container_install.py) не создаёт исполнителя IDE. В [service_environment](../../../../deploy/container_service.py) учитывается переменная `APS_WORKSPACE_GATEWAY_CONFIG` или файл `ide-docker/gateway.json`. Последний создаёт [отдельная служба локального Docker](../../../../deploy/docker-ide-setup.sh).
3. [API](../../../../src/app/backend/adapters/web/api.py) оставляет `app.state.workspace_gateway` пустым без этой конфигурации. [Workspaces.describe](../../../../src/app/backend/workspaces/service.py) возвращает `runtime.state=NOT_CONFIGURED`. [HostedIDE.connect](../../../../src/app/web/src/workspace/hosted-ide.tsx) игнорирует состояние и вызывает `/open`. В [обработчике](../../../../src/app/backend/workspaces/http.py) отказ 1651 происходит до запуска code-server. Его уже фиксирует [тест HTTP](../../../../tests/app/server/test_ide_http.py).
4. [Проверка адресов](../../../../src/app/backend/workspaces/runtime.py) требует для каждого редактора отдельного имени хоста и HTTPS вне loopback. Установка одного исполняемого файла не даёт этих адресов и не создаёт изолированное окружение. [Клиент расширения](../../../../src/app/ide_extension/client.cjs) также отклоняет обычный HTTP по IP локальной сети.

## Что доступно без прав на хост

При `NOT_CONFIGURED` открыть личные исходники во встроенном редакторе страницы. Использовать текущую сессию и `POST /workspaces`, `GET /file`, `POST /files`, `POST /validate`, `POST /apply` с теми же правами, проверкой ревизии и ключами повторного запроса, что у [расширения APS](../../../../src/app/ide_extension/extension.cjs). Проверить правку SEFD в world.py S02, сохранность комментария, отказ при устаревшем черновике, применение на доске и независимость чужой области. Этот режим позволяет редактировать и применять Python. Терминал, плагины VS Code и запуск произвольного кода на сервере ему не нужны. При `NOT_READY` сохранить штатный запрос запуска настроенного code-server. Проверить его на Docker.

Для полноценного code-server на сервере [профиль server](../../../app/deployment/README.md#изолированные-профили-local-и-server) запускается на хосте. [profile_files](../../../../deploy/rootless.py) формирует конфигурации координатора и маршрутов, [rootless_units](../../../../deploy/rootless_units.py) передаёт их службе. Нужны выделенные адреса, DNS, сертификат основного имени и поддоменов и отдельные контейнеры. Для автоматизации из PPWMS нужен подготовленный хост или доработка его оператора. Сохранить изоляцию и не передавать сокет управления Podman приложениям пользователей.

## Связанное наблюдение

В [кнопке запуска](../../../../src/app/web/src/workbench.tsx) ключ создаётся через `crypto.randomUUID()` до сетевого запроса. Для HTTP в локальной сети проверить отсутствие этого метода, как уже учтено в [предпросмотре](../../../../src/app/web/src/workspace/workspace-preview.ts). Испытать отправку через `crypto.getRandomValues` при недоступности `randomUUID`.
