# Launcher отдельного задания

`aps-launcher` устанавливается wheel приложения и принимает один подписанный
запрос на доверенном узле. Он создаёт, запускает, проверяет или останавливает
rootless Podman container. Supervisor общей очереди поддерживает
`--executor podman`; отдельный сетевой транспорт launcher и целевая
контейнерная приёмка ещё открыты. По умолчанию остаётся connected worker.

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

## Соединение coordinator с launcher

На узле rootless Podman выполните `aps-launcher --policy POLICY --key-file KEY
--state STATE --listen /run/user/UID/aps-launcher/control.sock`. Каталог сокета
принадлежит пользователю и имеет режим 0700, сокет — 0600. В конфигурации
coordinator укажите поле `socket` вместо `state`. Политика, ключ и ID профиля
остаются прежними. Оба процесса видят разрешённый каталог staging по одному
абсолютному пути. Coordinator получает подписанную квитанцию, API и процессы
IDE/job не получают ни сокет Podman, ни управляющий сокет APS.

После потери соединения coordinator сверяет состояние прежней попытки.
Состояние попыток, защита nonce и доказательство остановки остаются в launcher.
Одноразовый режим с `--packet` доступен для того же протокола.

## Связь с общей очередью

На доверенном узле coordinator задайте JSON-конфигурацию:

```json
{
  "format_id": "aps-coordinator-launcher-1.0",
  "policy": "/srv/aps/launcher/policy.json",
  "key_file": "/srv/aps/launcher/key",
  "state": "/srv/aps/launcher/state",
  "profile_id": "cpu"
}
```

Это пути настройки службы, а не входы пользовательского проекта. Запуск:

```bash
aps --data-root /srv/aps/data worker --executor podman \
  --launcher-config /srv/aps/launcher/coordinator.json --pool cpu
```

Задание должно закрепить утверждённый manifest окружения с image_ref.
Оператор может экспортировать manifest в установленном вычислительном образе
командой `aps environment-export --image-ref NAME@sha256:DIGEST --output environment.json`.
На стороне службы метаданных команда
`aps --data-root /srv/aps/data environment-publish science-cpu --manifest environment.json`
регистрирует первую ревизию через тот же реестр, что и административный HTTP API.
При обновлении передайте текущий номер в `--expected-revision`.
Для выбора этой записи по умолчанию задайте API `APS_DEFAULT_JOB_ENVIRONMENT=science-cpu`.
Образ в политике launcher должен точно совпасть с ним. Сохраняется текущая
граница admission: API/coordinator ещё требуют совместимого установленного
каталога; этот путь сам по себе не разрешает произвольный foreign runtime.

Supervisor размещает прежний JobEnvelope и объявленные ArtifactRef в input
попытки. Рабочий каталог — отдельный том. Каждая fencing generation имеет
свою запись `container-attempts/<generation>.json`; запоздавшая запись старой
попытки не перезаписывает новую. Coordinator подписывает команды и проверяет
подписанные ответы того же launcher. Ключ остаётся вне input/workspace.

После остановки существующий collector проверяет выходы и публикует результат
через прежний ProjectStore/MSB. Потеря SQL-подтверждения после commit
восстанавливается по опубликованному RunManifest без второго расчёта.
Ошибка одной попытки recovery сохраняется отдельно и не останавливает
обработку других заданий. Контейнерная попытка не возобновляется через
connected/offline-process worker.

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
Stop, пришедший до первого start, оставляет запись, запрещающую запоздавший
запуск той же попытки. Отказ до сохранённого create intent тоже допускает
подтверждение «не запускалось», без обращения к Podman.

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
Проверенный stop receipt сохраняется в очереди при освобождении reservation.
Исчезновение host Python PID и истечение lease не освобождают контейнерную
reservation. Recovery сначала подтверждает stop, затем восстанавливает
публикацию либо переводит незавершённую попытку в PAUSED/UNKNOWN_EXTERNAL_OUTCOME.
Сам stop receipt не является научным результатом или состоянием COMPLETE.

CPU и память читаются из cgroup; `memory_peak_bytes` включает cache и не
выдаётся за RSS процесса. Если cgroup удалена до последнего чтения, сохраняется
последний наблюдавшийся счётчик с `kernel_final_sample=false`, либо null при
отсутствии измерения. Известное превышение CPU/wall budget или OOM исключает
публикацию. Подготовка входит в wall time; Podman получает целое оставшееся
время. При недоступном или неполном финальном CPU accounting предыдущей попытки автоматический resume
отклоняется. Полная аварийная приёмка wall/CPU accounting ещё не выполнена.
Recovery сохраняет расход из исходной записи попытки и stop receipt, включая
время отсутствия наблюдения supervisor. После смены boot ID неизвестное wall
time остаётся null; остаток бюджета не восстанавливается из нуля.

При `disk_policy="monitored"` заданный disk_bytes проверяется по логическим
размерам input/work без следования symlinks; ограничиваются число файлов и
глубина. Между проверками возможен overshoot, hard quota не подтверждается.
Disk bytes без явной поддержанной policy отклоняется. Профиль задаёт PID limit и BLAS threads,
равный CPU count; отличающееся требование BLAS отклоняется. GPU admission,
перенос checkpoint и контейнерная отладка остаются незавершёнными.

## Статус проверки

Локальные проверки рестарта, потерянных ответов, повторов, fencing, gate,
JSON Podman и отрицательных kernel probes находятся в
`tests/app/deployment`. Они используют установленный planner. Fault injection
подменяет транспорт Podman; такие результаты не являются контейнерной приёмкой.
Связь очереди, reservation, launcher и collector проверяется в
`tests/app/server/test_container_worker.py` с установленными app/planner wheels.
Подмена касается контейнерного транспорта; чтение входов, MSB и публикация
используют настоящие реализации. Протоколы — `app/g4/run-script`.

Actuator отказывается вызывать Podman внутри `scripts/local_check.py`, поскольку
Podman может создать scope вне cgroup этой проверки. Лимиты не обходятся.
Реальные hard-limit/namespace probes, образ, контейнерная приёмка worker/collector,
disk/GPU, целевой стенд и проверка контейнеров через Unix-транспорт остаются обязательными.

Поля и поведение CLI сверены с официальной документацией
[Podman info](https://docs.podman.io/en/latest/markdown/podman-info.1.html),
[inspect](https://docs.podman.io/en/latest/markdown/podman-container-inspect.1.html)
и [kill](https://docs.podman.io/en/latest/markdown/podman-kill.1.html).
