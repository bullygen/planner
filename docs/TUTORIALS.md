# Python-примеры и точки входа

Таблицы связывают исходный пример с модулями, которые он использует.
Откройте пример, выберите нужную функцию и перенесите небольшой фрагмент
в блокнот с собственными входами. Полный файл может запускать длительный
расчёт; его запуск отличается от чтения или импорта отдельной функции.

[Минимальный пример](architecture/API.md) · [Форматы входов](architecture/DATA.md)
· [Внешние библиотеки](external_modules/README.md).

Самостоятельные короткие примеры с объяснениями и формулами:

Общие примеры:
- [собрать опыт, сохранить проект и запустить расчёт](experiment/README.md),
- [понять исполнение и прочитать сохранённый результат](experiment/RESULTS.md),
- [форматы входов и результатов](architecture/DATA.md),
- [объекты, журнал и повтор операций MSB](external_modules/MSB.md).

Внешние модули для работы в АКЦ ФИАН:
- [внешний модуль L2: API GDS](external_modules/GDS.md),
- [внешний модуль L3: API SOAP](external_modules/SOAP.md),
- [внешний модуль L4: API ARIADNA](external_modules/ARIADNA.md).

Подключение внешних модулей:
- [подключение модулей и границы пяти уровней](architecture/EXTENSIONS.md),
- [пример внешнего модуля L1: SciPy-оптимизация](L1_optimizer/external.md),
- [пример внешнего модуля L2: SciPy-диспетчеризация](L2_scheduler/external.md),
- [пример внешнего модуля L3: цифровой двойник через MuJoCo API](L3_simulator/external.md),
- [пример внешнего модуля L4: измерения и спектр источника через SciPy](L4_science/external.md),
- [пример внешнего модуля L5: архитектура PPO и среда Gym](L5_training/external.md).

Утилиты физических и математических движков:
- [траектория аппарата как вход другого вычислителя](physics/spacecraft/trajectory.md),
- [допуск наземного приёмника и сохранение данных на борту](L3_simulator/spacecraft/storage.md#когда-наземная-станция-разрешает-передачу),
- [сборка записи из частей и копий у получателя](physics/data_transport/coverage.md),
- [общая программа наблюдений и доставки данных](experiment/README.md#наблюдение-на-борту-доставка-данных-и-работа-той-же-станции),
- [условия по рассчитанным состояниям моделей](experiment/README.md#проверить-состояние-прибора-или-носителя),
- [календарное время наблюдения и передачи](experiment/README.md#изменить-программу-в-календаре),
- [веса наблюдений и допуск неполной экспозиции](experiment/README.md#ценность-наблюдения-и-неполная-экспозиция),
- [приёмники, шум и запись](physics/instrumentation/receivers.md),
- [паспорт физических параметров](physics/parameters.md),
- [линейное оценивание и статистика](physics/statistics/estimation.md).

Метрики оптимизации по задачам:
- [подбор параметров исходного опыта и выбор варианта](L1_optimizer/optimization/search.md#поиск-по-общему-составу-эксперимента),
- [выбор источников и состава сети](L1_optimizer/antenna/network.md),
- [общий многокритериальный поиск](L1_optimizer/optimization/search.md),
- [параметры и порядок пачек КРСДБ](L1_optimizer/spacecraft/interferometry.md).

Доопределение постановок задач планирования:
- [расписание и перепланирование](L2_scheduler/optimization/gds.md),
- [антенные окна и события](L2_scheduler/antenna/network.md),
- [наблюдения, калибровки и окна аппарата](L2_scheduler/spacecraft/observations.md).

Доопределение цифровых двойников и приемщики их интерфейсов:
- [физическое исполнение аппарата](L3_simulator/spacecraft/simulator.md),
- [накопители и поступление данных](L3_simulator/spacecraft/storage.md),
- [исполнение наземной сети](L3_simulator/antenna/simulator.md).

Доопределение процедур генерации синтетических научных данных и их оценки:
- [проход через номинальный научный блок и повторные серии](L4_science/WORKFLOW.md),
- [доставка и возраст данных](L4_science/data_transport/delivery.md),
- [видности и изображение КРСДБ](L4_science/spacecraft/interferometry.md),
- [радиометрия одиночного телескопа](L4_science/spacecraft/radiometry.md),
- [солнечные измерения и события](L4_science/spacecraft/solar.md),
- [определение ПВЗ](L4_science/astrometry/eop.md).

Обучение и применение встроенной модели:
- [семейства задач, физические метки и подготовка набора](L5_training/DATA.md),
- [признаки состояния антенной сети](L5_training/antenna/features.md),
- [признаки состояния космического аппарата](L5_training/spacecraft/features.md),
- [графовый Transformer, функции потерь и сохранение обучения](L5_training/MODELS.md),
- [загрузка модели, поиск, маски и проверяемое применение](L5_training/INFERENCE.md),
- [независимое сравнение и допуск модели](L5_training/EVALUATION.md).

Серии вычислительных экспериментов:
- [один эксперимент: от замысла до выполненных наблюдений](experiment/README.md),
- [сравнить варианты на одинаковых условиях](experiment/SERIES.md),
- [понять результат и сохранить основание вывода](experiment/RESULTS.md).

Заготовки проектов по основной цели:
- [каталог девяти сценариев](experiment/scenarios/README.md),
- [РСДБ космос–Земля](experiment/scenarios/space_ground_vlbi.md),
- [одиночный космический телескоп](experiment/scenarios/single_dish.md),
- [наземная сеть и ПВЗ](experiment/scenarios/ground_vlbi_eop.md),
- [солнечный мониторинг](experiment/scenarios/solar_monitoring.md),
- [группировка и общий downlink](experiment/scenarios/constellation.md),
- [графовый Transformer](experiment/scenarios/graph_transformer.md),
- [внешняя decision model](experiment/scenarios/decision_model.md),
- [геометрия солнечного экрана](experiment/scenarios/sunshade_geometry.md),
- [РСДБ космос–космос](experiment/scenarios/space_space_vlbi.md).

<!-- tutorials: generated:start -->

Нумерация начинается с 01 отдельно в каждой папке, включая вложенные.
Каждый файл содержит собственную постановку опыта и не загружает другие туториалы.

## Наземные антенны

| Пример | Python API | Аргументы командной строки |
| --- | --- | --- |
| [01. Блок наблюдений и перенос сеанса](../tutorials/antenna/01_hierarchy.py) | [demo_intent](../src/mission_planner/scenarios/antenna/antennaarray.py); [MissionPlanner](../src/mission_planner/app/manipulator.py) | См. функции в файле |
| [02. Отказ станции и неопределённость результата](../tutorials/antenna/02_uncertainty.py) | [demo_intent](../src/mission_planner/scenarios/antenna/antennaarray.py); [MissionPlanner](../src/mission_planner/app/manipulator.py) | См. функции в файле |
| [03. Перепланирование выбранного временного окна](../tutorials/antenna/03_planning_window.py) | [demo_intent](../src/mission_planner/scenarios/antenna/antennaarray.py); [MissionPlanner](../src/mission_planner/app/manipulator.py) | См. функции в файле |
| [04. Просмотр телеметрии антенной сети](../tutorials/antenna/04_telemetry_inspector.py) | [demo_intent](../src/mission_planner/scenarios/antenna/antennaarray.py); [render_plot](../src/mission_planner/adapters/web/plots.py) | `--output` |
| [05. Импорт каталога источников ICRF3](../tutorials/antenna/05_antenna_catalogue.py) | [MissionPlanner](../src/mission_planner/app/manipulator.py); [ProjectStore](../src/mission_planner/storage/local_project_store.py) | `--data-root`, `--project`, `--intent`, `--catalogue-file`, другие — в файле |
| [06. Смена цели и торможение оси антенны](../tutorials/antenna/06_antenna_axis_motion.py) | [axis_motion](../src/mission_planner/physics/antenna/antenna_motion.py); [braking_motion](../src/mission_planner/physics/antenna/antenna_motion.py) | См. функции в файле |
| [07. Участие станций и покрытие неба](../tutorials/antenna/07_antenna_quality.py) | [demo_intent](../src/mission_planner/scenarios/antenna/antennaarray.py); [MissionPlanner](../src/mission_planner/app/manipulator.py) | См. функции в файле |
| [08. Правила повторных посещений источников](../tutorials/antenna/08_antenna_visits.py) | [compile_visit_rules](../src/mission_planner/plugins/scheduler/antenna/antenna_visit_rules.py); [demo_intent](../src/mission_planner/scenarios/antenna/antennaarray.py) | См. функции в файле |
| [09. Оценка восстановления после отказа](../tutorials/antenna/09_antenna_recovery.py) | [demo_intent](../src/mission_planner/scenarios/antenna/antennaarray.py); [validate_assessment](../src/mission_planner/app/fidelity.py) | См. функции в файле |
| [10. Настройка отказов антенной сети](../tutorials/antenna/10_antenna_failures.py) | [failure_catalogue](../src/mission_planner/plugins/twin/antenna/antenna_failures.py); [demo_intent](../src/mission_planner/scenarios/antenna/antennaarray.py) | См. функции в файле |
| [11. Резерв доступных станций](../tutorials/antenna/11_antenna_network.py) | [network_availability](../src/mission_planner/physics/antenna/antenna_network.py); [EngineProfile](../src/mission_planner/domain/__init__.py) | См. функции в файле |
| [12. Графики результатов антенных наблюдений](../tutorials/antenna/12_antenna_plots.py) | [observation_progress](../src/mission_planner/plugins/science/antenna/antenna_progress.py); [summarize_eop_errors](../src/mission_planner/plugins/science/antenna/antenna_statistics.py) | См. функции в файле |
| [13. Экспорт сохранённого антенного результата](../tutorials/antenna/13_antenna_report.py) | [antenna_plan_report](../src/mission_planner/scenarios/antenna/antenna_report.py); [EngineProfile](../src/mission_planner/domain/__init__.py) | См. функции в файле |
| [14. Сопровождение аппарата наземной антенной по сохранённой траектории](../tutorials/antenna/14_spacecraft_tracking.py) | [earth_matrix](../src/mission_planner/physics/astrometry/geometry.py); [eop_values](../src/mission_planner/physics/astrometry/geometry.py) | `--run` |
| [15. Внешний L5: PPO/Gym, сохранение модели и проверка предложения](../tutorials/antenna/15_external_ppo.py) | [by_role](../src/mission_planner/plugins/training/core/storage.py); [read_json](../src/mission_planner/plugins/training/core/storage.py) | `--output`, `--steps` |
| [16. Внешний L4: радиометрические измерения и спектральный индекс через SciPy](../tutorials/antenna/16_external_spectrum.py) | [radiometer_sigma](../src/mission_planner/physics/instrumentation/radiometry.py); [demo_intent](../src/mission_planner/scenarios/antenna/antennaarray.py) | `--science` |
| [17. Выбор источника и состава сети без генерации научных данных](../tutorials/antenna/17_network_search_example.py) | [demo_intent](../src/mission_planner/scenarios/antenna/antennaarray.py) | `--output` |
| [18. Расширение приложения: показатель расписания и сохранённый отчёт](../tutorials/antenna/18_plugin_example.py) | [schedule_metrics](../src/mission_planner/plugins/scheduler/planning_metrics.py); [demo_intent](../src/mission_planner/scenarios/antenna/antennaarray.py) | `--output` |

## Космический аппарат

| Пример | Python API | Аргументы командной строки |
| --- | --- | --- |
| [01. Каталог наблюдений космического телескопа](../tutorials/spacecraft/01_spacecraft_catalogue.py) | [GdsScheduler](../src/mission_planner/plugins/scheduler/optimization/gds_adapter.py); [SingleDishObservationEngine](../src/mission_planner/plugins/science/spacecraft/spacecraft.py) | См. функции в файле |
| [02. Сканирование и перенаведение аппарата](../tutorials/spacecraft/02_spacecraft_scan_and_slew.py) | [GdsScheduler](../src/mission_planner/plugins/scheduler/optimization/gds_adapter.py); [SingleDishObservationEngine](../src/mission_planner/plugins/science/spacecraft/spacecraft.py) | `--output` |
| [03. Добавление внеплановой цели](../tutorials/spacecraft/03_spacecraft_target_event.py) | [check_schedule](../src/mission_planner/plugins/scheduler/checker.py); [GdsScheduler](../src/mission_planner/plugins/scheduler/optimization/gds_adapter.py) | `--output`, `--project-output` |
| [04. Распределение наблюдений по кампаниям](../tutorials/spacecraft/04_mission_campaigns.py) | [demo_intent](../src/mission_planner/scenarios/spacecraft/spacecraft.py); [generate_catalogue](../src/mission_planner/scenarios/spacecraft/spacecraft.py) | `--mode`, `--output`, `--project-output` |
| [05. Наблюдение и связанная калибровка](../tutorials/spacecraft/05_spacecraft_calibration.py) | [check_schedule](../src/mission_planner/plugins/scheduler/checker.py); [SingleDishObservationEngine](../src/mission_planner/plugins/science/spacecraft/spacecraft.py) | `--output`, `--project-output`, `--reuse-block` |
| [06. Последовательность точек спектрального обзора](../tutorials/spacecraft/06_spacecraft_spectral_survey.py) | [check_schedule](../src/mission_planner/plugins/scheduler/checker.py); [SingleDishObservationEngine](../src/mission_planner/plugins/science/spacecraft/spacecraft.py) | `--output`, `--write-inputs`, `--cache-directory` |
| [07. Разгрузка и расход топлива](../tutorials/spacecraft/07_native_propulsion.py) | [check_schedule](../src/mission_planner/plugins/scheduler/checker.py); [SoapTwin](../src/mission_planner/plugins/twin/spacecraft/soap_twin.py) | `--output` |
| [08. Стабилизация после разгрузки маховиков](../tutorials/spacecraft/08_dump_stabilization.py) | [check_schedule](../src/mission_planner/plugins/scheduler/checker.py); [GdsScheduler](../src/mission_planner/plugins/scheduler/optimization/gds_adapter.py) | `--output` |
| [09. Выбор ранней разгрузки маховиков](../tutorials/spacecraft/09_automatic_momentum_dump.py) | [DecisionCodec](../src/mission_planner/plugins/outer/optimization/nsga.py); [OuterOptimizer](../src/mission_planner/plugins/outer/optimization/nsga.py) | `--output` |
| [10. Документ каталога космического телескопа](../tutorials/spacecraft/10_spacecraft_catalogue_document.py) | [ExportScienceCatalogue](../src/mission_planner/scenarios/spacecraft/spacecraft_catalogue.py); [GenerateScienceCatalogue](../src/mission_planner/scenarios/spacecraft/spacecraft_catalogue.py) | См. функции в файле |
| [11. Условия пригодности научного наблюдения](../tutorials/spacecraft/11_observation_contracts.py) | [SingleDishScienceEngine](../src/mission_planner/plugins/science/spacecraft/spacecraft.py); [SpacecraftObservations](../src/mission_planner/scenarios/spacecraft/spacecraft_observations.py) | См. функции в файле |
| [12. Прибор на аппарате: общая программа и исполнение через SoapAdapter](../tutorials/spacecraft/12_system_instrument.py) | [compose_experiment](../src/mission_planner/scenarios/composition.py); [demo_intent](../src/mission_planner/scenarios/spacecraft/spacecraft.py) | `--run` |
| [13. Допуск наземного приёмника к бортовому потоку данных](../tutorials/spacecraft/13_receiver_admission.py) | [earth_matrix](../src/mission_planner/physics/astrometry/geometry.py); [eop_values](../src/mission_planner/physics/astrometry/geometry.py) | `--run` |
| [14. Общий опыт двух КА и полные задержки космос–космос](../tutorials/spacecraft/14_space_space_delays.py) | [system_product](../src/mission_planner/plugins/experiment/experiment_system.py); [check_schedule](../src/mission_planner/plugins/scheduler/checker.py) | `--run`, `--nominal`, `--ephemeris`, `--eop`, другие — в файле |
| [15. Короткая экспозиция SOAP с учебной радиометрией](../tutorials/spacecraft/15_radiometer_example.py) | [demo_intent](../src/mission_planner/scenarios/spacecraft/spacecraft.py); [ParameterRecord](../src/mission_planner/plugins/parameters.py) | `--output` |
| [16. Пороговое обнаружение событий и задержка результата](../tutorials/spacecraft/16_solar_event_example.py) | [SolarEventScienceEngine](../src/mission_planner/plugins/science/spacecraft/solar_events.py); [solar_dataset](../src/mission_planner/plugins/science/spacecraft/solar_events.py) | См. функции в файле |

### SoapAdapter

`spacecraft/soap`

| Пример | Python API | Аргументы командной строки |
| --- | --- | --- |
| [01. Состояние установки SoapAdapter](../tutorials/spacecraft/soap/01_status_and_install.py) | [SoapAdapter](../external/spacecraft/soap_adapter/src/soap_adapter/__init__.py) | См. функции в файле |
| [02. Проверка входных данных SOAP](../tutorials/spacecraft/soap/02_validate_payload.py) | [SoapAdapter](../external/spacecraft/soap_adapter/src/soap_adapter/__init__.py) | См. функции в файле |
| [03. Расчёт орбиты и ориентации через SoapAdapter](../tutorials/spacecraft/soap/03_run_propagation.py) | [SoapAdapter](../external/spacecraft/soap_adapter/src/soap_adapter/__init__.py) | См. функции в файле |
| [04. Исполнение одной команды аппарата](../tutorials/spacecraft/soap/04_run_single_action.py) | [SoapAction](../external/spacecraft/soap_adapter/src/soap_adapter/__init__.py); [SoapAdapter](../external/spacecraft/soap_adapter/src/soap_adapter/__init__.py) | См. функции в файле |
| [05. Исполнение последовательности команд аппарата](../tutorials/spacecraft/soap/05_run_sequence.py) | [SoapAction](../external/spacecraft/soap_adapter/src/soap_adapter/__init__.py); [SoapAdapter](../external/spacecraft/soap_adapter/src/soap_adapter/__init__.py) | См. функции в файле |
| [06. Короткий ввод и временная история SoapAdapter](../tutorials/spacecraft/soap/06_short_example.py) | [SoapAdapter](../external/spacecraft/soap_adapter/src/soap_adapter/__init__.py); [soap_data_root](../external/spacecraft/soap_adapter/src/soap_adapter/paths.py) | См. функции в файле |

## Астрометрия и каталоги

| Пример | Python API | Аргументы командной строки |
| --- | --- | --- |
| [01. Получение и сохранение данных ALMA](../tutorials/astrometry/01_alma_flux_snapshot.py) | [calibration_catalogue](../src/mission_planner/scenarios/data_products.py); [MissionPlanner](../src/mission_planner/app/manipulator.py) | `--source`, `--date`, `--frequency-hz`, `--output`, другие — в файле |
| [02. Один скан с полной ARIADNA и явной моделью ошибок](../tutorials/astrometry/02_eop_example.py) | [demo_intent](../src/mission_planner/scenarios/antenna/antennaarray.py) | `--ephemeris`, `--eop`, `--output` |

## Оптимизация и ограничения

| Пример | Python API | Аргументы командной строки |
| --- | --- | --- |
| [01. Проверка полноты заданных ограничений](../tutorials/optimization/01_constraint_coverage.py) | [MissionPlanner](../src/mission_planner/app/manipulator.py); [ConstraintSpec](../src/mission_planner/domain/__init__.py) | См. функции в файле |
| [02. Использование библиотечных процедур](../tutorials/optimization/02_routines.py) | [MissionPlanner](../src/mission_planner/app/manipulator.py); [EngineProfile](../src/mission_planner/domain/__init__.py) | См. функции в файле |
| [03. Мягкие предпочтения при планировании](../tutorials/optimization/03_soft_constraints.py) | [Action](../src/mission_planner/domain/__init__.py); [ConstraintSpec](../src/mission_planner/domain/__init__.py) | См. функции в файле |
| [04. Обязательные временные ограничения](../tutorials/optimization/04_hard_constraints.py) | [ConstraintSpec](../src/mission_planner/domain/__init__.py); [bind_formula](../src/mission_planner/domain/formula_constraints.py) | См. функции в файле |
| [05. Перенос целого блока наблюдений](../tutorials/optimization/05_block_search.py) | [DecisionCodec](../src/mission_planner/plugins/outer/optimization/nsga.py); [check_schedule](../src/mission_planner/plugins/scheduler/checker.py) | См. функции в файле |
| [06. Выбор параметров общего опыта и повторный расчёт найденного варианта](../tutorials/optimization/06_system_design.py) | [design_candidate](../src/mission_planner/plugins/experiment/system_search_tasks.py); [demo_intent](../src/mission_planner/scenarios/antenna/antennaarray.py) | `--directory` |
| [07. Внешний оптимизатор SciPy через стандартный L1 API](../tutorials/optimization/07_external_optimizer.py) | [DecisionCodec](../src/mission_planner/plugins/outer/optimization/nsga.py); [demo_intent](../src/mission_planner/scenarios/antenna/antennaarray.py) | `--output` |
| [08. Замена L2 алгоритмом назначения SciPy и ремонт расписания](../tutorials/optimization/08_external_scheduler.py) | [demo_intent](../src/mission_planner/scenarios/antenna/antennaarray.py); [application_plugin](../src/mission_planner/scenarios/builtin.py) | См. функции в файле |

## Сценарии нескольких предметных областей

| Пример | Python API | Аргументы командной строки |
| --- | --- | --- |
| [01. КРСДБ-сеанс внутри программы аппарата](../tutorials/scenarios/01_fixed_svlbi_session.py) | [demo_intent](../src/mission_planner/scenarios/spacecraft/spacecraft.py); [demo_intent](../src/mission_planner/scenarios/svlbi.py) | `--output`, `--mission-intent`, `--session-intent` |
| [02. Орбита и поиск окон наблюдения](../tutorials/scenarios/02_svlbi_orbit_window.py) | [OrbitTable](../src/mission_planner/physics/spacecraft/orbits.py); [SoapAdapter](../src/mission_planner/plugins/twin/spacecraft/soap_adapter/__init__.py) | `--orbit`, `--target`, `--search-start-utc`, `--search-end-utc`, другие — в файле |
| [03. Сканы, обслуживание и калибровки КРСДБ](../tutorials/scenarios/03_svlbi_service_chain.py) | [demo_intent](../src/mission_planner/scenarios/svlbi.py); [execution_dependencies](../src/mission_planner/scenarios/svlbi_sequence.py) | `--output`, `--intent` |
| [04. Выбор калибратора из каталога](../tutorials/scenarios/04_svlbi_calibrator_selection.py) | [catalogue_demo_intent](../src/mission_planner/scenarios/svlbi.py); [execution_dependencies](../src/mission_planner/scenarios/svlbi_sequence.py) | `--output`, `--intent` |
| [05. Разбиение многосуточного сеанса на окна](../tutorials/scenarios/05_svlbi_multiday_session.py) | [allocate_session](../src/mission_planner/plugins/outer/svlbi.py); [refine_next_window](../src/mission_planner/plugins/scheduler/mission.py) | `--orbit-receipt`, `--output`, `--resume`, `--max-windows`, другие — в файле |
| [06. Создание задачи по орбитальному окну](../tutorials/scenarios/06_orbit_window_workflow.py) | [MissionPlanner](../src/mission_planner/app/manipulator.py); [ProjectStore](../src/mission_planner/storage/local_project_store.py) | `--data-root`, `--project`, `--intent`, `--orbit`, другие — в файле |
| [07. Подготовка вариантов приёмников и записи](../tutorials/scenarios/07_svlbi_receiver_modes.py) | [demo_intent](../src/mission_planner/scenarios/svlbi.py) | `--output` |
| [08. Геометрическое покрытие и диаграмма РСДБ](../tutorials/scenarios/08_svlbi_geometry.py) | Самостоятельный пример | См. функции в файле |
| [09. Общий опыт: наблюдение на борту, доставка и научный скан приёмной сети](../tutorials/scenarios/09_system_downlink.py) | [az_el](../src/mission_planner/physics/antenna/antenna.py); [earth_matrix](../src/mission_planner/physics/astrometry/geometry.py) | `--run`, `--two-spacecraft` |
| [10. Две станции: общий пункт сборки и независимые получатели](../tutorials/scenarios/10_multistation_delivery.py) | [az_el](../src/mission_planner/physics/antenna/antenna.py); [earth_matrix](../src/mission_planner/physics/astrometry/geometry.py) | `--run`, `--separate-receivers` |
| [11. Один скан SOAP и ARIADNA с комплексными видностями](../tutorials/scenarios/11_svlbi_image_example.py) | [visibility](../src/mission_planner/physics/antenna/antenna.py); [eop_values](../src/mission_planner/physics/astrometry/geometry.py) | `--ephemeris`, `--eop`, `--output` |
| [12. Конструктор и повторные pipeline через номинальный L4](../tutorials/scenarios/12_science_workflow.py) | [read_channel_result](../src/mission_planner/plugins/science_channels.py); [demo_intent](../src/mission_planner/scenarios/antenna/antennaarray.py) | `--output` |

## Обучение

| Пример | Python API | Аргументы командной строки |
| --- | --- | --- |
| [01. Подготовка данных и обучение модели](../tutorials/training/01_training.py) | [dataset_pipeline](../src/mission_planner/plugins/training/graph_transformer/workflow/pipelines.py); [training_pipeline](../src/mission_planner/plugins/training/graph_transformer/workflow/pipelines.py) | `--data-root`, `--project`, `--benchmark-config` |
| [02. Отключение обученной модели в новой задаче](../tutorials/training/02_disable_learned.py) | Самостоятельный пример | См. функции в файле |

## Механика и внешние цифровые двойники

| Пример | Python API | Аргументы командной строки |
| --- | --- | --- |
| [01. Новый внешний симулятор MuJoCo и физические пробы GDS](../tutorials/mechanics/01_mujoco_example.py) | [GdsScheduler](../src/mission_planner/plugins/scheduler/optimization/gds_adapter.py); [application_plugin](../src/mission_planner/scenarios/builtin.py) | `--output` |

Указатель обновляется командой `python scripts/check_documentation.py --update-tutorials`.
Ссылки Python API ведут к исходным определениям. Физический смысл, формулы,
входы, результаты и примеры описываются в главах Markdown-руководства.

<!-- tutorials: generated:end -->
