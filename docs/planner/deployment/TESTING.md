# Проверка библиотеки

Библиотечные тесты находятся в `tests/planner`, команды — в `scripts/planner`.
Они проверяют установленный planner без загрузки серверных модулей app.
Из корня репозитория создайте отдельный consumer:

```bash
python3 scripts/local_check.py -- .venv/bin/python scripts/planner/build_consumer.py wheel --output build/checks/planner
python3 scripts/local_check.py -- .venv/bin/python scripts/planner/build_consumer.py environment --output build/checks/planner
```

Обычный проверочный consumer использует зависимости подготовленного `.venv`
через `.pth`, а свой planner устанавливает из wheel. Для проверки лёгкой
установки вариант `environment --minimal` создаёт окружение с базовыми
зависимостями через pip; scientific extras и app туда не добавляются.
Для новой сборки нужен новый каталог output.

```bash
python3 scripts/local_check.py -- build/checks/planner/venv/bin/python -I scripts/planner/check_tests.py -- --collect-only -q
python3 scripts/local_check.py -- build/checks/planner/venv/bin/python -I scripts/planner/check_tests.py -- -q tests/planner/runtime/test_msb_public_contract.py
python3 scripts/local_check.py -- build/checks/planner/venv/bin/python -I scripts/planner/check_runtime.py --models
```

`check_install.py` предназначен для минимального окружения. `check_runtime.py`
проверяет установленный пакет; `--models` добавляет проверку контрактов GDS
и SoapAdapter. `check_provider_install.py` проверяет установленный внешний
L1–L5 через локальный Python API. Проверка отдельного server worker принадлежит app.

`check_batches.py` разбивает собранные node IDs на небольшие последовательные
группы. Каждый `run --index` запускается через local_check. Нельзя выдавать
сбор коллекции или старые timings за выполнение проверок.

Документация, примеры и туториалы имеют свои команды:

- `check_documentation.py` — только книга planner; `--update-tutorials` обновляет её индекс;
- `check_examples.py` — помеченные исполняемые примеры этой книги;
- `check_tutorials.py` — открытые программы из tutorials;
- `check_package_contents.py` — состав библиотечного wheel относительно его источников.

Для разработки `check_tests.py --mode source` разрешает именно исходники
planner. Проверка установленного wheel остаётся отдельным действием.
Все обычные проверки сохраняют лимиты local_check; расширенный режим
`--tutorial` применяется только к туториалам.
