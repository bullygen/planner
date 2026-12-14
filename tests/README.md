# Проверки planner и app

## Коды ошибок

Добавьте в [справочник](../docs/planner/architecture/ERRORS.md) строку с именем без номера. Поместите её по алфавиту. Объясните причину и действие оператора. В Python передайте имя в `PlannerError` или `error_code`. Выполните в корне проекта

```bash
python3 scripts/local_check.py -- python3 scripts/planner/check_documentation.py --update-errors
python3 scripts/local_check.py -- python3 scripts/planner/check_documentation.py
```

Первая команда выдаёт новым именам номера после последнего занятого. Она обновляет таблицу и `src/planner/error_codes.json`. Вторая только проверяет. По умолчанию в Git обе команды сверяют прежние номера с `HEAD`. Для сравнения с выпуском добавьте `--errors-base` и тег выпуска, в котором уже есть реестр. Сохраните изменения обоих файлов вместе с кодом и тестом отказа.

## Примеры из книг и IDE

Для каждой книги выполните через `scripts/local_check.py` команду `"$P" -I scripts/planner/check_examples.py prepare --directory "$D"`. Для приложения замените `planner` на `app`. Используйте Python с установленными пакетами и отдельный пустой каталог для каждой книги. Повторите команду с `run --index N` вместо `prepare` для каждого индекса из `plan.json`, начиная с нуля. В конце замените `prepare` на `report`.

Перед каждым блоком Python в книге поставьте пометку вида `<!-- example: runnable my_example -->`. Имя должно быть уникальным в файле. Для самостоятельного примера используйте `runnable`, для объявления функции — `definition`. Для `fixture` и `script` задайте входы и ожидаемые результаты в [проверке примеров](../scripts/checks/example_inputs.py). Примеры IDE должны совпадать с текстом книги приложения.

Для `signature` укажите модуль и имена функций, например `planner.physics.astrometry.geometry:times,times_array`. Проверка сверяет аргументы с установленным пакетом. Для `fragment` проверяются синтаксис, импорты и вызовы импортированных функций. Для `remote` дополнительно проверяются вызовы клиента. Эти проверки не запускают опыт и не обращаются к серверу.

## Повтор уроков

[Подготовьте план и запустите `batch`](../docs/planner/deployment/TESTING.md#руководство-и-примеры). Команда вызывает `local_check.py --tutorial` для каждой попытки. Диспетчер пропускает готовые квитанции. Отказ в сохранённой квитанции остаётся отказом. Для нового прогона подготовьте отдельный каталог. После прерывания S06 сохраните проект с контрольными точками и продолжите в том же каталоге. В `attempts/` можно проверить первый отказ ALMA.

## Запуск тестов

В `tests/planner` проверяют физику, модели, `MissionPlanner`, операции, хранение, воспроизведение расчётов и установленные расширения. В `tests/app` проверяют очередь, HTTP, права, установку и интерфейс приложения.

Подготовьте отдельную среду для каждого компонента. [Среда planner](../docs/planner/deployment/TESTING.md), [среда app](../docs/app/deployment/TESTING.md)

Укажите путь к тесту или его идентификатор pytest. Каждый компонент использует свою конфигурацию pytest.

```bash
python3 scripts/local_check.py -- build/checks/planner/venv/bin/python -I scripts/planner/check_tests.py -- -q tests/planner/runtime/test_msb_public_contract.py
python3 scripts/local_check.py -- build/checks/app/venv/bin/python -I scripts/app/check_tests.py -- -q tests/app/server/test_queue_store.py
```

По умолчанию тесты импортируют установленные пакеты. `--mode source` подключает исходники проверяемого компонента. Для приложения всегда нужен установленный wheel planner. Общие численные входы, сохранённые результаты и данные для проверки L5 находятся в `tests/fixtures`. В `tests/planner/fixtures` хранятся входы, которые нужны только библиотеке, в том числе проект MSB 3.1.2. Каждая группа создаёт свой временный проект. Тестовые данные не входят в поставку. Явный путь ограничивает поиск тестов при специальных символах в имени каталога проекта.

При смене GDS проверьте установленный wheel тестами закреплённой версии GDS. Затем проверьте подключение к planner в той же среде. Из корня APS выполните

```bash
P=build/checks/planner/venv/bin/python
GDS=external/optimization/gds
python3 scripts/local_check.py -- "$P" -I -B -m pytest -c "$GDS/pyproject.toml" --import-mode=importlib -q "$GDS/tests/test_network_weights.py" "$GDS/tests/test_duration_context.py"
python3 scripts/local_check.py -- "$P" -I scripts/planner/check_tests.py --mode installed -- -q tests/planner/optimization/test_network_preferences.py tests/planner/spacecraft/test_spacecraft_preferences.py
```

Для полного прогона используйте `check_batches.py` своего компонента. Выполните `collection`, `prepare`, затем `run` для каждого индекса и `report`. Прежние измерения времени помогают распределить тесты по группам. Итог текущего прогона подтверждают новые отчёты JUnit. Общие команды находятся в `scripts/checks`. `scripts/local_check.py` задаёт пределы ресурсов.

Проверьте конструктор и расширение IDE установленной в проекте версией Node.

```bash
python3 scripts/local_check.py -- python3 scripts/app/check_web.py test
python3 scripts/local_check.py -- build/tools/node-v26.13.1-linux-x64/bin/node --test --test-concurrency=1 tests/app/web/workspace-*.test.cjs
```

Проверьте вход и Git на установленной сборке. Укажите в `PYTHON` путь к Python проверяемого окружения, в `NODE` путь к Node.

```bash
python3 scripts/local_check.py -- "$NODE" tests/app/web/browser-ide.mjs "$PYTHON"
(
  set -e
  fixture=$(mktemp -d)
  trap 'rm -rf -- "$fixture"' EXIT
  for stage in first second analysis report; do
    python3 scripts/local_check.py -- env APS_SCRIPT_EXECUTOR=sandbox APS_IDE_FIXTURE="$fixture" APS_IDE_STAGE="$stage" "$NODE" tests/app/web/browser-ide.mjs "$PYTHON"
  done
)
```

Проверьте дерево файлов, вкладки, Git и доступ второго пользователя. Четыре этапа запускают два расчёта S02, вставляют результаты в Python и проверяют скачивание отчёта после перезапуска.

Для проверки выбора научного файла запустите `tests/app/web/world-files.mjs` через Node под тем же ограничителем ресурсов. Передайте номер опыта, адрес сервера и путь к исходной таблице C04. В S03 Chromium меняет таблицу на карточке станции и читает сохранённый `world.py`. S09 проверяет совместную модель интерферометра. В S01 проверка вставляет имя одного из двух одноимённых файлов в Python и сверяет содержимое независимой копии.

Для проверки той же таблицы в браузерной IDE задайте адрес сервера и путь к C04 в переменных `APS` и `C04`. Укажите путь к Node в `NODE`. Временный каталог содержит данные сессии.

```bash
(
  set -e
  evidence=$(mktemp -d)
  trap 'rm -rf -- "$evidence"' EXIT
  python3 scripts/local_check.py -- env APS_BROWSER_EVIDENCE_DIRECTORY="$evidence" "$NODE" tests/app/web/world-files.mjs S01 "$APS" "$C04"
  python3 scripts/local_check.py -- env APS_BROWSER_EVIDENCE_DIRECTORY="$evidence" "$NODE" tests/app/web/scenario-ide.mjs "$APS" S01
)
```
