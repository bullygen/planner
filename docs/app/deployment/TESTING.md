# Проверка приложения

Тесты сервиса находятся в `tests/app`, команды — в `scripts/app`.
Planner для них является внешней установленной зависимостью. Передайте
готовый файл wheel через `--planner-wheel`; сборщик приложения не собирает
planner из соседнего checkout.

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
