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
python3 scripts/planner/check_tutorials.py batch --directory "$APS_CHECK_DIR"
python3 scripts/local_check.py -- python3 scripts/planner/check_tutorials.py report --directory "$APS_CHECK_DIR"
```

Команда `batch` запускает каждый урок отдельно через `scripts/local_check.py --tutorial`. Не запускайте саму команду `batch` внутри `local_check.py`. Для выборочной проверки добавьте по одному `--index` на каждый номер из `plan.json`. Нумерация начинается с нуля. Итоговый `report` проверяет весь список.

В плане каждый проект S01–S09 занимает одну строку с точкой входа `main.py`. Перед запуском проверка сверяет хеши всех файлов проекта, копирует только `main.py` и `world.py` во временный каталог и запускает копию через установленный интерпретатор с ключом `-I`. Если поменялись исходники, состав папки или указанные в команде входные файлы, подготовьте новый план. Итоговый отчёт отмечает такие результаты в `changed`.

Если оба адреса ALMA недоступны, команда один раз повторит тот же запрос. Первый отказ сохранится в `attempts`. Запасной алгоритм ALMA включается только по явному запросу.

Если за 600 с S06 записал новые контрольные точки, но не завершился, команда продолжит расчёт в том же проекте. Всего доступно три попытки по 600 с. S07 берёт учебные траектории из `world.py` и запускается независимо. Для своего набора из S06 используйте [отдельный пример](../experiment/scenarios/decision_model.md). Для урока `workflows/08_svlbi_geometry.py` нужно успешное исполнение S01. При выборочном запуске включите исходный урок, если его результата ещё нет. Укажите в `--project` папку сохранённого опыта S01 внутри `projects`. При проверке книги это `S01/projects/svlbi-image` внутри каталога прогона. Урок читает исполнение L3 и закреплённые таблицы ARIADNA из того же хранилища. Повторный запуск SOAP не требуется.

Подготовка берёт таблицы SOAP из `build/aps/projects/model-inputs/models`. Для другого каталога укажите `--model-inputs`. Увеличенный лимит `--tutorial` разрешён только при исполнении туториала.
