# Launcher отдельного задания

`aps-launcher` устанавливается wheel приложения и принимает один подписанный
запрос на доверенном узле. Он создаёт, запускает, проверяет или останавливает
rootless Podman container. Это текущий модуль G2: подключение к supervisor
общей очереди, сервисный транспорт и целевая контейнерная приёмка ещё открыты.
Обычный `aps worker` пока использует прежние connected/offline-process режимы.

Запуск службы требует установленного planner, установленного app, локального
Podman, cgroup v2 и предварительно установленных образов по digest. Политика
задаёт соответствие digest окружения образу, профили CPU/RAM/PID/wall time/tmpfs
и отдельный корень томов. Пользовательский пакет содержит только job ID,
generation, hash запроса, digest окружения, profile ID и вычисляемые volume IDs.
Произвольных команд, путей и bind mounts в протоколе нет.

Доверенный coordinator создаёт HMAC-пакет через
`aps_app.launcher.protocol.sign_request`. Случайный ключ из 32 bytes хранится
в hex-файле владельца с правами 0600; state directory имеет права 0700.
Ключ и Podman socket не передаются IDE, API клиента или заданию.

```bash
aps-launcher --policy /srv/aps/launcher/policy.json \
  --key-file /srv/aps/launcher/key --state /srv/aps/launcher/state \
  --packet /srv/aps/launcher/request.json
```

Пути в этой команде являются настройками доверенного узла. Заданию доступны
только его `/input` read-only, `/workspace` и ограниченный `/tmp`. Корневой
filesystem read-only; сеть отключена, namespaces отдельные, capabilities
сброшены, включён no-new-privileges. Неявные image volumes отключены.
Образы не загружаются автоматически. Контейнеру нужен Python и установленный
app/planner в `/opt/venv`; builder/installer такого образа ещё предстоит принять.

## Повторы и остановка

SQLite ledger хранит использованные nonce и привязку попытки к контейнеру.
Это журнал внешнего воздействия, а не вторая очередь: состояния заданий,
права, lease и resource reservations остаются у существующего QueueStore.
Подпись, TTL и схема проверяются до обращения к runtime. Файловая блокировка
сериализует команды одного job между разными процессами launcher.

Намерение старта сохраняется до `podman start`. После потери ответа новый
запрос с новым nonce наблюдает прежний контейнер; повторного start не будет.
Неопределённый исход с контейнером в состоянии created требует stop.
Остановленная попытка повторно не запускается. Новая generation допускается
только после подтверждения остановки старой; устаревшие команды отклоняются.

В контейнере сначала работает минимальный stdlib entrypoint. До разрешения
launcher он не импортирует вычислительное ядро. Launcher читает namespaces,
NoNewPrivs/capabilities, идентичность PID и фактические CPU/RAM/swap/PID limits
из `/proc` и cgroup v2. Только после сохранения этих данных он открывает gate
в read-only input mount. Затем выполняется существующий offline executor/MSB.
Общий wall timeout ограничивается Podman/conmon, включая ожидание gate.

Stop receipt требует остановленного Podman state и пустой либо удалённой
ранее зафиксированной cgroup. Исчезновение контейнера само по себе не доказывает
остановку. Для ещё не разрешённого stdlib entrypoint допустимо подтверждённое
завершение до открытия gate. Created-контейнер удаляется по точному ID,
чтобы запоздавшая команда start не могла его запустить.

Ответ имеет отдельную HMAC-подпись и привязан к полному запросу с nonce.
`verify_response` отвергает изменённый ответ или ответ другой команды.
Принятие stop receipt общей очередью и освобождение её reservation ещё
не подключены: receipt launcher не является научным результатом или COMPLETE.

## Статус проверки

Локальные проверки рестарта, потерянных ответов, повторов, fencing, gate,
JSON Podman и отрицательных kernel probes находятся в
`tests/app/deployment`. Они используют установленный planner. Fault injection
подменяет транспорт Podman; такие результаты не являются контейнерной приёмкой.
Исходные ошибки и новые JUnit сохраняются в `build/verification/app/g2/launcher`.

Actuator отказывается вызывать Podman внутри `scripts/local_check.py`, поскольку
Podman может создать scope вне cgroup этой проверки. Лимиты не обходятся.
Реальные hard-limit/namespace probes, образ, интеграция worker/collector,
disk/GPU, сервисный транспорт и целевой стенд остаются обязательными.

Поля и поведение CLI сверены с официальной документацией
[Podman info](https://docs.podman.io/en/latest/markdown/podman-info.1.html),
[inspect](https://docs.podman.io/en/latest/markdown/podman-container-inspect.1.html)
и [kill](https://docs.podman.io/en/latest/markdown/podman-kill.1.html).
