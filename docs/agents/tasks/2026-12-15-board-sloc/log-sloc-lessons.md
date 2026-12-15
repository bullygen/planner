# Уроки, пресеты и свой адаптер SOAP

[Исследование](research-sloc-lessons.md), [план](plan-sloc-lessons.md). Старт e896a02. Все команды запущены через `flock /tmp/aps-s02.serial python3 scripts/local_check.py --`.

| Часть | SLOC до | После | Ruff до | После |
|---|---:|---:|---:|---:|
| tutorials | 14402 | 12493 | 18670 | 16096 |
| src/planner/presets | 1152 | 1166 | 1449 | 1505 |
| external | 4384 | 4361 | 5629 | 5620 |
| tests/planner/runtime/test_tutorial_contracts.py | 65 | 88 | 89 | 122 |
| Вместе | 20003 | 18108 | 25837 | 23343 |

Экономия 1895 SLOC, при одинаковом форматировании 2494. Классификация по назначению правок — 100% структурные, 0% самостоятельные косметические. Общая подготовка заявок теперь в network_scan_program и pointing_program. В каждом примере видны свои приёмники, диапазоны, геометрия, временные шаги, параметры движения, настройки поиска и ресурсы. 24 описания SOAP задают группы граней с их площадями и общими оптическими коэффициентами. В четырёх программах World собирает ссылки, крепления и наблюдения через публичные функции. Учебные данные и команды операторов оставлены в самих файлах. Оставшиеся повторы паспортных параметров важны для автономных занятий. В пресете парных передач исключены две полные копии перед циклом. Копии добавляемых записей остаются независимыми.

## Проверки уроков

- До правок `.venv/bin/python -I scripts/planner/check_tests.py --mode source -- -q tests/planner/runtime/test_tutorial_contracts.py tests/planner/experiment/test_authoring.py tests/planner/data_transport/test_receiver_admission.py tests/planner/optimization/test_gds_primary_search.py -k 'tutorial or authoring or receiver or primary'` дал 63 успешных проверки за 42,82 с. Новый тест в tutorial_contracts сначала не нашёл общую сборку сети, 12 прошли и один упал. После переноса общей логики прошли 13. После замены проверки импортов проверкой реального изменения крена при неизменной исходной модели повторно 13 успешны. Вся первая команда дополнена `-o 'pythonpath=. src external/spacecraft/soap_adapter/src'`, успешно 64 за 40,97 с.
- Сравнение входов выполнено до изменений, после переноса расчётов, после замены ссылок и геометрии. Сравнивались конфигурации SOAP по умолчанию и 12 с при шаге 0,25 с и записи 0,5 с, ресурсы на 2,5 с, наземные опыты по умолчанию, без сканов, с 11 сканами и seed 9, космические опыты по умолчанию и один скан 3 с с seed 19, мир приёмника. Совпали все 151 полных словарей и сигнатуры в 40 программах, SHA-256 указан в исследовании. Для парных наблюдений в один, два и четыре цикла хеш тех же полных данных до и после 1e70cf63785dc583a5406c5b7058e2aa5876d896cbfdf993d0f3618c6c9bf437. На изменённых уроках и пресетах Ruff F401 и F821 не выявил нарушений.
- Выполнены `PYTHONPATH=src:external/spacecraft/soap_adapter/src .venv/bin/python tutorials/antenna/08_antenna_visits.py` и аналогично `tutorials/spacecraft/12_system_instrument.py`. Первый пример сформировал правила повторных посещений. Второй подготовил наблюдение record-signal на 2 с для аппарата с приёмником.

## Адаптер

- До исправления счётчики parse_time и _number для начала и интервала на исполнимом входе SOAP показывали по три вызова вместо одного. После — по одному. Одна и та же пара используется для проверки допустимости UTC и границ действий. Для проверки пересечений отсортированных команд больше не копируются хвосты списка. Порядок выдачи ошибок сохранён.
- При 288 комбинациях присутствующих и пропущенных параметров заголовка с нулевыми, неверными, обычными значениями и интервалом добавочной секунды SHA-256 всех сообщений до и после — 358e4207e53d8acf271a91f2a707ee13e08f21d6c903d828a1cdd45ee2617686. С тремя пересекающимися командами на тех же входах — bc1436a3867024343405bf16ca294de50c5429121d4e1018dad4c16fc5b10a1b. Входы остались неизменными.
- До изменения и после него прошли все 43 теста `.venv/bin/python -I scripts/planner/check_tests.py --mode source -- -q -o 'pythonpath=. src external/spacecraft/soap_adapter/src' tests/planner/spacecraft/soap/test_payload_and_issues.py tests/planner/astrometry/test_time_contracts.py tests/planner/spacecraft/test_orbit_files.py tests/planner/spacecraft/test_training_soap_inputs.py`.
- Согласован выпуск 0.2.7 и обе версии в planner[models] и requirements.lock. `.venv/bin/python -I scripts/planner/dependencies.py soap-adapter-wheel` собрал `build/wheels/asc_soap_adapter-0.2.7-py3-none-any.whl`, SHA-256 fac503ce2ef3174842baee046991a48053192e535c472af096be9fa6568f00cb. Нативное ядро SOAP, численные алгоритмы, научная приёмка и действующие окружения не менялись.
- Собранный wheel установлен отдельно во временный каталог через `pip install --no-deps --no-index --no-compile --target`. Импорт 0.2.7, сравнение 288 заголовков, единственный разбор даты и длительности и вызов `validate_example(native=False)` из `tutorials/spacecraft/soap/02_validate_payload.py` прошли. Статус SUCCESS получен для локальной проверки входа. Каталог удалён. `.venv/bin/python -I scripts/planner/check_documentation.py` проверил 81 документ, 74 урока и 1877 кодов ошибок.
