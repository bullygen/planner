# Code-server внутри пространства «Код»

Кнопка «Открыть code-server» подключает подготовленный личный runtime через
отдельный origin и авторизованный HTTP/WebSocket gateway. Обычный просмотр
принятой PipelineDefinition остаётся отдельной сворачиваемой секцией.
Автоматическое создание workspace-контейнера текущим launcher ещё не
подключено. Без зарегистрированного исполнителя возвращается
WORKSPACE_LAUNCHER_NOT_CONFIGURED; API не запускает редактор общим host-процессом.

## Маршрут пользователя

Пользователь открывает свою ветвь, переходит в «Код» и нажимает кнопку IDE.
Приложение создаёт или находит личную Git-область, проверяет зарегистрированный
runtime и его /healthz, затем выдаёт одноразовый ticket на 120 секунд.
Браузер обменивает его на HttpOnly cookie редактора. Ticket передаётся POST,
не в URL. Cookies и Authorization APS не передаются в code-server.

Пропуск связан с project/workspace/user/generation. Каждый HTTP-запрос и
действующее WebSocket-соединение снова проверяют права и срок доступа.
Отзыв членства, выход из исходного browser-сеанса, смена пароля или исполнителя
прекращают доступ. Принятый вычислительный job от этого не отменяется.
Токены обычного remote SDK не привязываются к браузерному сеансу.

Сеанс IDE действует 600 секунд. Пока панель открыта, APS обновляет подключение
раз в четыре минуты; действительный session ID сохраняется, чтобы не рвать
WebSocket. Если обновление не удалось, панель показывает ошибку. Данные Git
и исходные ревизии не удаляются. Подключение расширения использует отдельный
scoped API token, также ограниченный текущим browser-сеансом.

## Конфигурация gateway

`APS_WORKSPACE_GATEWAY_CONFIG` указывает серверный JSON, например:

```json
{
  "root": "/srv/aps/services/ide-routes",
  "socket_root": "/run/user/1000/aps-ide",
  "bootstrap_root": "/srv/aps/services/ide-bootstrap",
  "parent_origin": "https://aps.example.org",
  "origin_template": "https://{workspace_id}.ide.aps.example.org",
  "api_origin": "https://aps.example.org"
}
```

Значения выбирает администратор. Они не берутся из пользовательского проекта.
API и gateway используют одну служебную БД, тот же data root и session key.
Отдельный ASGI listener запускается штатным Uvicorn за TLS reverse proxy:

```bash
python -m uvicorn aps_app.workspaces.gateway:create_gateway_app --factory --host 127.0.0.1 --port 8766 --ws-max-size 16777216
```

Reverse proxy передаёт HTTP и WebSocket с сохранением hostname workspace.
Для origin_template нужны настроенные DNS и сертификат. Runtime имеет
отдельный origin от APS и других рабочих областей. На HTTPS cookie IDE
использует Secure/HttpOnly/SameSite=None/Partitioned. Сам code-server слушает
только Unix socket, без публичного незащищённого TCP-порта.

Предел одного сообщения WebSocket — 16 MiB, включая UTF-8 байты текста;
очередь приёма от редактора ограничена четырьмя сообщениями. Сообщения больше
предела закрывают соединение. Размер файла и размер сообщения протокола IDE
различаются: при замене небольшого полного Python-файла локальный code-server
передал 14 417 762 байта. Прежний предел 8 MiB разрывал этот маршрут.
Это транспортное ограничение; лимиты файлов Git, вычислительных jobs и
проверочного cgroup задаются отдельно и не увеличены.

HTTPS-сеанс основного APS теперь использует cookie `__Host-planner_session`.
После обновления прежнего HTTPS-клиента требуется повторный вход;
данные и принятые задания сохраняются. Локальный разрешённый HTTP-профиль
сохраняет прежнее имя cookie; это не проверка серверной TLS-поставки.

## Граница контроллера и редактора

Каталог root и записи `<workspace_id>.json` принадлежат доверенной службе,
с правами 0700/0600. Запись `aps-workspace-runtime-1.0` содержит идентичность
проекта/владельца/workspace, generation, expires, state и attestation launcher.
Для production требуется rootless-podman attestation с kernel_verified,
container_id и environment_digest. Gateway доверяет служебному источнику
этой записи; сам он не выполняет проверки ядра вместо launcher. Простая
ручная запись флага не является доказательством контейнерной изоляции.

Socket вычисляется как socket_root/workspace_id/generation/ide.sock.
Клиент не задаёт host path или адрес проксируемого сервиса. Перед connect
gateway закрепляет inode через O_PATH/O_NOFOLLOW и /proc/self/fd; подмена
имени symlink на другой host socket не разрешает доступ к нему.

Контроллер должен отдельно подготовить файлы, установленный planner,
расширение APS, ресурсы и приватные mounts. Его полноценный rootless lifecycle
остаётся незавершённым этапом. В текущих локальных проверках используется
явно обозначенный TRUSTED_LOCAL_FIXTURE; этот режим недоступен через JSON
production-конфигурации и не закрывает контейнерную приёмку.

Если задан bootstrap_root, API записывает туда личный connection.json для
workspace/generation. Это отдельный read-only mount редактора, не файл
проекта, не Git и не CAS. Контроллер задаёт `APS_WORKSPACE_CONNECTION_FILE`
с соответствующим путём внутри runtime. Расширение проверяет владельца,
права файла и точное совпадение папки. Обновление credential не подменяет
локальную CAS-версию незавершённой правки.

Для внутреннего CA контроллер может задать `APS_API_CA_FILE` с публичным
сертификатом/цепочкой, доступной редактору только для чтения. Проверка TLS
остаётся включённой; чужой сертификат отклоняется. Без этой настройки
используется обычный транспорт клиента. Входы и credentials никогда не
попадают в диагностические сообщения подключения.

Текущие границы: provisioner/idle lifecycle, полная контейнерная и LAN TLS
приёмка, Python language server/debugger и project-code v2 ещё требуют
завершения. Открытие IDE не превращает произвольный Python в граф и не
разрешает тяжёлые вычисления вне общей очереди.

[Рабочие файлы и команды](WORKSPACES.md) · [RunScript](SCRIPTS.md)
· [Официальная документация code-server](https://coder.com/docs/code-server/guide)
