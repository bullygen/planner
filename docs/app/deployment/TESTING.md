# Проверка приложения

Тесты сервиса находятся в `tests/app`, команды — в `scripts/app`.
Planner для них является внешней установленной зависимостью. Передайте
готовый файл wheel через `--planner-wheel`; сборщик приложения не собирает
planner из соседнего checkout.

## Локальный каталог build

Откройте `build/index.html` с диска. В разделах «Приложение» и «Библиотека
planner» находятся разные книги. Туториалы содержат скачиваемые исходные Python.
В «Сценариях» каждый набор снимков привязан к проекту, ветви и ревизии.
«Сборки и проверки» ссылаются на исходные пакеты и квитанции.

Для пересборки используйте закреплённые Node и зависимости веб-интерфейса.
Из корня репозитория выполните последовательно:

```sh
python3 scripts/local_check.py -- python3 scripts/app/build_reference.py
python3 scripts/local_check.py -- build/tools/node-v26.13.1-linux-x64/bin/node src/app/web/build-guide.mjs
```

Галерея читает `build/reports/scenarios/<направление>/<вариант>/receipt.json`
и сверяет SHA-256 изображений. Для существующего браузерного проекта используйте
`tests/app/web/constructor-evidence.py --help` в окружении установленного приложения.
Реестр локальной поставки `build/reports/catalogue.json` содержит разделы
с полями `title` и `items`. Элемент задаёт подпись `title` и путь `file`
относительно build. При отсутствии артефакта сборка каталога сообщает об ошибке.


Перед первой сборкой форм выполните `scripts/app/check_web.py schemas --planner-python "$PLANNER_PYTHON"`, где `PLANNER_PYTHON` — consumer с установленным
planner wheel. Затем выполните `scripts/app/check_web.py build` через тот же
guard; подготовка закреплённых Node/npm зависимостей описана в
[руководстве конструктора](../architecture/WORKBENCH.md). Web builder проверяет
версии, создаёт assets/NOTICE/inventory; app builder проверяет их хэши.

```bash
python3 scripts/local_check.py -- .venv/bin/python scripts/app/build_consumer.py wheel --output build/checks/app
python3 scripts/local_check.py -- .venv/bin/python scripts/app/build_consumer.py environment --output build/checks/app --planner-wheel "$PLANNER_WHEEL"
```

`PLANNER_WHEEL` должен содержать путь к выбранному библиотечному артефакту.
Его hash и место установки сохраняются в протоколе consumer. Зависимости
для полного проверочного окружения переиспользуются из подготовленного
`.venv` через `.pth`; это отличается от чистой установки всех зависимостей.
Для нового wheel используйте новый каталог output.

```bash
python3 scripts/local_check.py -- build/checks/app/venv/bin/python -I scripts/app/check_tests.py -- --collect-only -q
python3 scripts/local_check.py -- build/checks/app/venv/bin/python -I scripts/app/check_tests.py -- -q tests/app/server/test_queue_store.py
python3 scripts/local_check.py -- build/checks/app/venv/bin/python -I scripts/app/check_runtime.py
```

Для проверки текущих исходников app используйте `check_tests.py --mode source`.
Этот режим добавляет только `src/app/backend`; planner остаётся wheel.
Попытка подменить его через `src/planner` или editable install отклоняется.
Тесты приложения не импортируют `tests/planner`.

`check_batches.py` подготавливает и исполняет только коллекцию app.
`check_postgres.py` запускает выбранные проверки в частном локальном PostgreSQL
внутри той же cgroup. Он требует подготовленный PostgreSQL distribution и
проверочный Python с установленным planner; целевой сервер он не подменяет.

`check_provider_worker.py` проверяет внешний провайдер через очередь;
`check_runtime.py` — установленный app и HTTP. Версия planner в его отчёте
отдельна от версии приложения. Контракты численных библиотек и их source lock
проверяются библиотечной командой `scripts/planner/check_runtime.py --models`.

`check_documentation.py`, `check_examples.py` и `check_package_contents.py`
ограничены соответственно книгой app, её примерами и файлом wheel приложения.
Общие вспомогательные механизмы находятся в scripts/checks; это не отдельный
набор предметных тестов. Все команды соблюдают общий local_check.

Расширение IDE собирает `scripts/app/build_ide.py --output build/ide-delivery`
через тот же guard, после `npm ci --ignore-scripts` в `src/app/ide_extension`
с закреплённым Node. Сборщик использует штатный vsce и сохраняет хеши VSIX,
его файлов, исходников и зависимостей в extension.json. Выбирайте новый output.
Node-проверки транспорта находятся в `tests/app/web/workspace-*.test.cjs`.
`tests/app/web/ide.mjs` использует настоящий code-server, установленный VSIX
и установленный app/planner; все процессы остаются в cgroup проверки.
Это доверенный локальный fixture, отдельно от приёмки контейнерной изоляции.

`tests/app/server/test_container_worker.py` требует `--mode installed`:
manifest содержит OCI identity, поэтому проверка установленного app/planner
не отключается ради source-теста. Транспорт контейнера в этой группе заменён
управляемым fixture; вызов реального Podman внутри local_check отклоняется.

## Офлайн-проверка настоящей Ollama на одном CPU

Для локального теста используются rootless OCI runtime, CPU-пакет Alpine
и небольшой набор весов Qwen2.5. Системная установка Ollama не требуется.
Подготовка образа и модели — два независимых шага. Каждый запускается через
обычный guard. Нужны rootlesskit, runc, unshare, ip, tar и gzip. Перед запуском
модели проверяются SHA-256 базовой системы и всех модельных blobs. Alpine apk
проверяет подписи индексов и пакетов. Веса хранятся отдельно от OCI-архива.

```bash
test_dir=build/verification/local-ollama-check
python3 scripts/local_check.py -- python3 scripts/app/build_ollama_fixture.py image --output "$test_dir"
python3 scripts/local_check.py -- python3 scripts/app/build_ollama_fixture.py model --output "$test_dir"
```

Передайте путь к Python с установленными wheel приложения и planner. Для
каждого запуска нужен новый выходной каталог. Следующий пример использует
обычный app consumer из раздела выше.

```bash
python3 scripts/local_check.py -- env GOMAXPROCS=1 rootlesskit --net=host unshare --net \
  build/checks/app/venv/bin/python -I tests/app/mcp/local_ollama.py \
  --rootfs "$test_dir/installed-rootfs" --models "$test_dir/models" \
  --model qwen2.5:0.5b --mode check --mmap --output "$test_dir/check"
```

Внутри отдельного сетевого namespace доступен только loopback. Программа
проверяет по /proc, что процесс OCI находится в cgroup guard или её потомке.
Ответ /api/version этой сборки Alpine равен 0.0.0. Идентичность сохранена
также по версии пакета, хешам CPU-бинарника, OCI-образа и весов. Команды
latency-tool и latency-text задаются через --mode и записывают сравнение
нового и прогретого процесса при повторе того же промпта. Время до первого
видимого текста имеет значение только при наличии текстового события.
Проверка check требует реального вызова MCP и точного SHA-256 из второго ответа.

Для приёмки LAN-профиля на сервере используйте его фактическую модель,
версию, квантование и нагрузку. В браузере «Скачать протокол проверки»
сохраняет результат вызовов и наблюдаемые длительности. Локальный контейнер
проверяет провайдер модели. Образы API, IDE и научных workers имеют свои
проверки поставки и изоляции. [Профили Ollama и диалоги](../architecture/MCP.md).
