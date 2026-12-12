# Проверка библиотеки

Из корня репозитория соберите wheel и установите его в отдельное окружение. Для каждой сборки используйте новый каталог.

```bash
python3 scripts/local_check.py -- .venv/bin/python scripts/planner/build_consumer.py wheel --output build/checks/planner
python3 scripts/local_check.py -- .venv/bin/python scripts/planner/build_consumer.py environment --output build/checks/planner
```

Команда `environment` подключает зависимости из подготовленного `.venv` через файл `.pth`. Чтобы проверить базовую установку, используйте `environment --minimal` и затем `scripts/planner/check_install.py`. В этом режиме pip ставит только базовые зависимости.

## Тесты и модели

Сначала проверьте установленные GDS и SoapAdapter. Команда `check_runtime.py --models` сверяет их версии с требованиями установленного wheel planner. Если версия не подходит, установите требуемый wheel в среду проверки и повторите команду.

```bash
python3 scripts/local_check.py -- build/checks/planner/venv/bin/python -I scripts/planner/check_runtime.py --models
python3 scripts/local_check.py -- build/checks/planner/venv/bin/python -I scripts/planner/check_tests.py -- --collect-only -q tests/planner
python3 scripts/local_check.py -- build/checks/planner/venv/bin/python -I scripts/planner/check_tests.py -- -q tests/planner/runtime/test_msb_public_contract.py
```

Для полного прогона `check_batches.py` делит список на группы. Выполните каждую группу командой `run --index` через `local_check.py`. Итоговый отчёт использует новые протоколы JUnit. Для проверки исходников planner укажите `check_tests.py --mode source`.

Команда `check_provider_install.py` проверяет установленный внешний модуль L1–L5 через Python API. Серверное исполнение проверяет `scripts/app/check_provider_worker.py`.

## Руководство и примеры

| Команда в scripts/planner | Что она проверяет |
|---|---|
| `check_documentation.py` | Ссылки, формулы и индекс туториалов книги planner. Ключ `--update-tutorials` обновляет индекс. |
| `check_examples.py` | Помеченные исполняемые фрагменты книги. |
| `check_package_contents.py` | Состав wheel и соответствие файлов исходникам. |
| `check_tutorials.py` | Программы из каталога tutorials с указанными аргументами. |

Выберите новый временный каталог, интерпретатор с установленными моделями и файл списка источников ICRF3 S/X. Короткая команда каждого туториала хранится в [списке запусков](../../../scripts/planner/tutorial_commands.json).

```bash
python3 scripts/local_check.py -- python3 scripts/planner/check_tutorials.py prepare \
  --directory "$APS_CHECK_DIR" --python "$APS_TEST_PYTHON" --icrf3 "$APS_ICRF3"
python3 scripts/local_check.py --tutorial -- python3 scripts/planner/check_tutorials.py run \
  --directory "$APS_CHECK_DIR" --index 0
```

Прочитайте аргументы и контрольные суммы в `plan.json`. Выполните остальные номера по порядку. Геометрия РСДБ использует результат синтеза изображения. Для S07 нужны траектории из S06.

Подготовка берёт таблицы SOAP из `build/aps/projects/model-inputs/models`. Для другого каталога укажите `--model-inputs`. Увеличенный лимит `--tutorial` разрешён только при исполнении туториала.
