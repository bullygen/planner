# Р1. Структура planner

На `75da60e` в [src/planner](../../../../src/planner) изменений не было. По файлам из индекса Git обнаружено 19 превышений в 18 каталогах. В корне превышены сразу два предела [пункта 1](../../../app/sources/project/20261209_prompt_ricing.md). Счёт независимый для прямых подкаталогов и каждого расширения. В число Python-файлов входит `__init__.py`.

## Вариант группировки

Последнее число в столбце размера расчётное. Указаны перемещаемые модули без `.py`. В строках плагинов опущен путь `plugins/`, в двух строках обучения также `training/graph_transformer/`. Внутри предметной папки опущен повторяющийся префикс `spacecraft_` или `antenna_`. Если одноимённый модуль становится пакетом, его определения остаются в `__init__.py` по старому пути импорта. Импорт всех дочерних модулей при старте не нужен.

| Каталог | Было / проект | Группы |
|---|---:|---|
| `runtime` | 34 / 9 | `system` для семи system_* кроме system_science. `engines` для dependencies, function_context, functional_modules, implementation, optimization, routines, scheduling, science. `runs` для manipulator, replay, results, runtime_inputs, evaluation_measurements. `catalogue` для input_forms, operation_catalogue. Сделать `plots` пакетом с schedule_activities, schedule_plot. |
| `experiment` | 24 / 9 | `forms` для conditions, state_conditions, input_forms, design_form, workflow_form. `runs` для experiment_execution, experiment_tasks, experiment_results, experiment_export, experiment_plotting, measurement_task. `design` для system_bindings, system_design, system_runtime, system_search. |
| `experiment/configuration_help` | 11 / 8 | `risks` для failures, recovery, uncertainty. Сохранить порядок выдачи в _entries. |
| `experiment/spacecraft` | 12 / 9 | `forms` для form_hardware, form_instruments, form_resources. |
| `scheduler` | 14 / 9 | `constraints` для concurrent_resources, formulas, preferences. `routines` для routine_common, routine_callbacks. |
| `scheduler/antenna` | 10 / 7 | `callbacks` для antenna_callbacks, axis_limits, antenna_visits. Чистые правила antenna_visit_rules оставить доступными без GDS. |
| `scheduler/spacecraft` | 26 / 9 | `calibrations` для calibration, spacecraft_calibration, interferometry_calibration, roll. `scoring` для preference_contract, preference_metrics, preferences. `dynamics` для callbacks, controls, momentum, routines, events, session_calendar. `program` для parallel, predicates, programs, downlink. |
| `science` | 13 / 9 | `views` для catalogue_views, visibility_views. `visibility` для svlbi_records, svlbi_units. |
| `science/astrometry` | 21 / 9 | `flux` для alma_flux, array_flux, array_visibility, calibration_tasks, calibration_updates. `views` для quality_task, quality_view, science_view, views. `metadata` для calibration_help, delay_help, eop_units. Сохранить ariadna* и trajectories. |
| `science/spacecraft` | 18 / 9 | `reduction` для spectral_radiometer и reference_subtraction. `coverage` для masks, delivery, solar_disk. Пакеты `catalogue_inputs` с catalogue_identity и `spacecraft_observations` с programs. Сохранить отложенный импорт SolarDiskTrace. |
| Обучение, `data` | 11 / 8 | `generation_steps` для production, sampling, rollouts. Контракты со схемами оставить рядом с schemas. |
| Обучение, `workflow` | 10 / 7 | `selection` для active_learning, active_criteria, active_evidence. |
| `twin` | 15 / 9 | `failures` для fault_dispatch, failure_comparison, failure_comparison_task, parameter_sampling. `recovery` сделать пакетом с recovery_tasks. |
| `twin/antenna` | 13 / 9 | `tracking` для execution, state, routines, state_conditions. |
| `twin/spacecraft` | 34 / 9 | `radio` для receiver_modes, delivery_clock, downlink, link_views, links, reception, transmitter_axes. `equipment` для battery, geometry, hardware, propulsion, wheels, ledger. `faults` для dump_feedback, dump_failures, failures, parameter_failures, recovery. `telemetry` для label_sources, passport, routine_monitor, transition, units, state_conditions, transition_tasks. |

## Где можно убрать повторы

* В [repair_feedback](../../../../src/planner/plugins/twin/spacecraft/spacecraft_dump_failures.py) и [dump_feedback](../../../../src/planner/plugins/twin/spacecraft/spacecraft_dump_feedback.py) совпадает округление длительности вверх с допуском 1e-8. Оставить одну функцию округления. До исполнения расчёт использует нулевое изменение скорости, после него использует измерение SOAP. Это разные физические входы.
* Тела `_finite` в [experiments](../../../../src/planner/plugins/experiment/experiments.py) и [spacecraft_transition_api](../../../../src/planner/plugins/scheduler/spacecraft/spacecraft_transition_api.py) совпадают по AST. Общую проверку можно поместить в существующий модуль проверок схем с тестами на bool, NaN и переполнение. Отдельный класс или слой для неё избыточен.

## Что проверять при переносе

1. [physical_sources.attach и updates](../../../../src/app/backend/projects/code/physical_sources.py) вызывают [render_world и read_world_source](../../../../src/planner/world_source.py). Генератор записывает `planner.world_source` в пользовательские файлы. Сохранить этот путь, [World и MissionPlanner](../../../../src/planner/__init__.py), `authoring`, `program_source`, `client.project_inputs`, `presets`, [integration](../../../../src/planner/integration.py) и `testing`. Проверить старый main.py с world.py, изменение физической величины в обе стороны, единицы Astropy, комментарии и внешние файлы.
2. [EvaluateExperimentSystem](../../../../src/planner/plugins/experiment/system_tasks.py) закрепляет модели, компилирует эксперимент и передаёт его в evaluate. Сохранить имена задач MSB. [GdsScheduler.plan](../../../../src/planner/plugins/scheduler/optimization/gds_adapter.py) проверяет кандидата через check_schedule. Сверить цели, пригодность, расписание, исполнение L3 и результаты L4 на одних входах. Не смешивать ограничения поиска с показаниями двойника.
3. [implementation_manifest](../../../../src/planner/runtime/implementation.py) читает IMPLEMENTATION_FILES относительно файлов классов. Обновить строковые пути, в том числе у GDS, [SoapTwin](../../../../src/planner/plugins/twin/spacecraft/soap_twin.py) и в [объединённых словарях L4](../../../../src/planner/plugins/science/spacecraft/radiometer.py). Сохранить общий каталог классов SingleDish, Radiometer, SolarObservation и PacketDelivery. [software_manifest](../../../../src/planner/runtime/provenance.py) учитывает относительные пути. Изменение идентификатора сборки ожидаемо.
4. [Карта типов](../../../../src/planner/storage/package_migration.py) использует `__module__` и `__qualname__`. Сверить все прежние имена DOMAIN_TYPES, включая mission_planner, открыть старый проект и проверить артефакты. Сохранить исходные журналы, JobEnvelope и строгую проверку версии в [replay_run](../../../../src/planner/runtime/replay.py). Повторять расчёт в копии.
5. Согласовать [setup.py](../../../../setup.py), [package-data](../../../../pyproject.toml), [.gitignore](../../../../.gitignore), [build_source](../../../../scripts/planner/build_source.py), [check_runtime](../../../../scripts/planner/check_runtime.py) и чтение трёх JSON в errors, provenance, source_version. Проверить sdist и wheel вне checkout, доступность `planner.plugins.twin.spacecraft._resource_core`, схем через `__package__`, соседних файлов через `with_name` и автономного plotting.py в экспорте.

Открытый вопрос перед переносом внутренних путей — используют ли их сохранённые пользовательские скрипты за пределами Git. Сначала собрать импорты из доступных проектов, туториалов, внешних модулей и строк генератора. Для обнаруженных публичных путей сохранить импорт. Не вводить глобальную подмену модулей.

После каждой группы повторить подсчёт по индексу Git, SLOC и SLOC после Ruff по [goal-sloc](goal-sloc.md), сравнить циклы с исходными, включая отложенные импорты. Через local_check и штатные check_tests запускать адресно [границы плагинов](../../../../tests/planner/runtime/test_plugin_boundaries.py), [миграцию](../../../../tests/planner/runtime/test_package_migration.py), [состав реализации](../../../../tests/planner/runtime/test_provenance.py), [мир](../../../../tests/planner/experiment/test_world_source.py) и затронутые сценарии. Для приложения использовать установленный wheel. Полная матрица и S08 остаются в конце плана. Это статическое исследование, сборки и тесты не запускались.

## Выполнение пункта Р1 для planner

1. При переносе runtime проверить прежний проект, условия целей, сторонний движок и повтор запуска в закреплённой среде. Сверить имена типов и файлы движков с исходной картой.
2. Исполнитель плагинов отдельно переносит L2, L3, L4, L5 и затем experiment. После каждого шага сверяет файлы реализации по именам ключей и доступности в установленной сборке. Проверяет соответственно пригодность и расписание, исполнение, измерения, выбор обучающей выборки и экспорт опыта. При совпадающих входах сохранить физические результаты и причины отказов.
3. Ведущий сверяет sdist, wheel и editable, запускает обе проверки границ пакетов из [пункта Р1](plan.md), пересчитывает дерево и строки. Закрепляет правило в AGENTS.md.
