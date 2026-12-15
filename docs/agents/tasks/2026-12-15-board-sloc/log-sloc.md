# Ход проверки

[План](plan-sloc.md). Все команды проверок выполнялись последовательно через scripts/local_check.py.

## Библиотека и тесты внешних модулей

В src/planner L1 описывает одну и ту же цель для антенны и КА. Вход антенны по-прежнему требует sources, у КА список необязателен. Метрики L2, список экспозиций L3 SOAP и L4 Single Dish используют признак produces_observations. Проверка полного интервала калибровки для каждой полосы выполняется один раз, её результат отдельно учитывается в общей оценке и в списке пригодных интервалов. Обе пары L4 читают единицы через свои предметные модули. В трёх путях L5 восстановление intent сразу после чтения JSON делает полную проверку один раз. Отдельный read_instance по-прежнему проверяет контракт. Три проверки SciPy совместно используют загрузку примера с возвратом прежнего sys.modules даже при исключении. При наличии установленного пакета ошибка его загрузки больше не маскируется резервным импортом.

Проверки через .venv/bin/python -I scripts/planner/check_tests.py --mode source -- -q, для всех файлов префикс tests/planner. До и после выполнены

- 52 теста experiment для system_bindings, system_state_ownership, system_requirements, authoring, observation_requirements.
- 86 тестов runtime для uncertainty_units, metric_units, а также interferometry для svlbi_science и spacecraft для system_program, spacecraft_mission.
- 132 теста training/graph_transformer/data для training_instance_contract, training_generation_budget, training_episode_contract, training_parallel_contract.
- 40 тестов для external_scheduler, external_spectrum, science_channels, scipy_external_plugin. До правки две группы 37 и 3.
- Дополнительно 70 тестов spacecraft для spacecraft_preferences, calibration_planning и spacecraft_data_failures. Ещё 65 тестов training/graph_transformer/workflow для training_aggregation_pipeline, training_active_learning и training_selection_evidence. Все 445 проверок прошли. Ruff --select F для изменённых файлов и tsc --noEmit --noUnusedLocals --noUnusedParameters прошли.

Замер 17 файлов относительно e896a02. Для библиотеки −9 SLOC и −37 нормализованных, для тестов −14 и −12 соответственно. Всё сокращение от устранения повторных действий и дублирования, целевых правок форматирования нет. Новые общие функции и их документация вошли в замер. Отдельно измеряется код мира, создаваемый при открытии проекта.
