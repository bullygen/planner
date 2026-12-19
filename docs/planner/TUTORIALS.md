# Примеры для самостоятельной сборки опыта

В S01–S09 для одного расчёта нужны **world.py** и **main.py** из одной папки. Установите planner, пакеты нужных моделей и подготовьте научные данные. Откройте папку и выполните `python -I main.py`. Путь к сохранённому проекту появится в терминале. По умолчанию проекты сохраняются в `results/projects`. Другой корневой каталог можно задать в `PLANNER_DATA_ROOT`.

В `world.py` функция `make_world()` задаёт модели, приборы, связи, цели и входы обучения. В `main.py` функция `run_experiment(planner, project)` задаёт порядок вычислений. Декоратор `@experiment('имя')` запускает опыт при выполнении файла. При импорте функция остаётся доступной для вызова с собственным проектом. В APS вставьте оба файла в IDE или соберите мир и вычисления в конструкторе.

Для SOAP укажите `PLANNER_SOAP_FILES`, если таблицы Files лежат отдельно от установки. Для ARIADNA задайте `PLANNER_EPHEMERIS` с путём к эфемериде JPL. Таблицу C04 и соседние каталоги можно выбрать через `PLANNER_EOP`. Библиотека проверяет содержимое файлов по ссылкам в мире. Пример запуска из папки S03 в оболочке Linux

```sh
export PLANNER_EPHEMERIS=/path/to/linux_p1550p2650.440t
python -I main.py
```

Для серии расчётов добавьте **variants.py** и выполните `python -I variants.py`. В S01–S07 и S09 меняйте точки перебора в `values`, изменение мира в функции `change` или её аналоге, критерий в `score`. Для каждой точки скрипт собирает свежий мир и вызывает ту же функцию вычислений. В S08 скрипт сравнивает два положения секции экрана. Два уже сохранённых наблюдения передайте через `--compare-files trial.json reference.json`.

По умолчанию скрипт создаёт в `study` таблицу `results.csv` и график `results.png`. Для каждого исполнения можно открыть [расписание, таблицу целей, связи GDS и числовые ряды](experiment/RESULTS.md#открыть-локальную-серию). Для графиков нужен Matplotlib. Полные объекты MSB открываются через `planner.client.study.open_run`. [Пример чтения телеметрии](experiment/scenarios/single_dish.md). При изменении порядка или состава результатов обновите распаковку в `score`. В S06 и S07 каждая точка включает обучение. Учтите время и место для весов и научных файлов.

Параметры учебной сети меняйте в `build_antenna_input`. Функция `planner.presets.antenna.network_scan_program` переводит долготу, широту и высоту в геоцентрические координаты станций и задаёт поочерёдные сканы целей. Для космического телескопа задайте начальное состояние и геометрию в `soap_configuration`, баланс питания в `resource_inputs`, время и приёмники в `build_spacecraft_input`. Функция `planner.presets.spacecraft.pointing_program` вычисляет общее направление и разворачивает аппарат на источник в модели этого опыта.

[Девять наблюдательных программ](experiment/scenarios/README.md), [Python API](architecture/API.md), [Подключение моделей L1–L5](architecture/EXTENSIONS.md), [Единицы величин](physics/README.md).

<!-- tutorials: generated:start -->

В S01–S09 положите main.py и world.py рядом. Скрипт variants.py нужен для серии расчётов.
В остальных разделах каждый пронумерованный файл можно запускать отдельно.

## Наземные антенны

| Пример | Аргументы командной строки |
| --- | --- |
| [01. Блок наблюдений и перенос сеанса](../../tutorials/antenna/01_hierarchy.py) | См. функции в файле |
| [02. Отказ станции и неопределённость результата](../../tutorials/antenna/02_uncertainty.py) | См. функции в файле |
| [03. Перепланирование выбранного временного окна](../../tutorials/antenna/03_planning_window.py) | См. функции в файле |
| [04. Просмотр телеметрии антенной сети](../../tutorials/antenna/04_telemetry_inspector.py) | `--output` |
| [05. Импорт каталога источников ICRF3](../../tutorials/antenna/05_antenna_catalogue.py) | `--data-root`, `--project`, `--catalogue-file`, `--source-id` |
| [06. Смена цели и торможение оси антенны](../../tutorials/antenna/06_antenna_axis_motion.py) | См. функции в файле |
| [07. Участие станций и покрытие неба](../../tutorials/antenna/07_antenna_quality.py) | См. функции в файле |
| [08. Правила повторных посещений источников](../../tutorials/antenna/08_antenna_visits.py) | См. функции в файле |
| [09. Оценка восстановления после отказа](../../tutorials/antenna/09_antenna_recovery.py) | См. функции в файле |
| [10. Настройка отказов антенной сети](../../tutorials/antenna/10_antenna_failures.py) | См. функции в файле |
| [11. Резерв доступных станций](../../tutorials/antenna/11_antenna_network.py) | См. функции в файле |
| [12. Графики результатов антенных наблюдений](../../tutorials/antenna/12_antenna_plots.py) | См. функции в файле |
| [13. Собственная схема отчёта и сохранение DataProduct](../../tutorials/antenna/13_antenna_report.py) | См. функции в файле |
| [14. Сопровождение аппарата наземной антенной по сохранённой траектории](../../tutorials/antenna/14_spacecraft_tracking.py) | `--run` |
| [15. Внешний L5: PPO/Gym, сохранение модели и проверка предложения](../../tutorials/antenna/15_external_ppo.py) | `--output`, `--steps` |
| [16. Внешний L4: радиометрические измерения и спектральный индекс через SciPy](../../tutorials/antenna/16_external_spectrum.py) | `--science` |
| [17. Выбор источника и состава сети без генерации научных данных](../../tutorials/antenna/17_network_search_example.py) | `--output` |
| [18. Расширение приложения: показатель расписания и сохранённый отчёт](../../tutorials/antenna/18_plugin_example.py) | `--output` |
| [19. Одна динамическая антенна и отдельные модели нескольких приборов](../../tutorials/antenna/19_instruments.py) | `--installed-provider`, `--scans`, `--prepare-output` |

## Космический аппарат

| Пример | Аргументы командной строки |
| --- | --- |
| [01. Каталог наблюдений космического телескопа](../../tutorials/spacecraft/01_spacecraft_catalogue.py) | См. функции в файле |
| [02. Сканирование и перенаведение аппарата](../../tutorials/spacecraft/02_spacecraft_scan_and_slew.py) | `--output` |
| [03. Добавление внеплановой цели](../../tutorials/spacecraft/03_spacecraft_target_event.py) | `--output`, `--project-output` |
| [04. Распределение наблюдений по кампаниям](../../tutorials/spacecraft/04_mission_campaigns.py) | `--mode`, `--output`, `--project-output` |
| [05. Наблюдение и связанная калибровка](../../tutorials/spacecraft/05_spacecraft_calibration.py) | `--output`, `--project-output`, `--reuse-block` |
| [06. Последовательность точек спектрального обзора](../../tutorials/spacecraft/06_spacecraft_spectral_survey.py) | `--output`, `--write-inputs`, `--cache-directory` |
| [07. Разгрузка и расход топлива](../../tutorials/spacecraft/07_native_propulsion.py) | `--output` |
| [08. Стабилизация после разгрузки маховиков](../../tutorials/spacecraft/08_dump_stabilization.py) | `--output` |
| [09. Выбор ранней разгрузки маховиков](../../tutorials/spacecraft/09_automatic_momentum_dump.py) | `--output` |
| [10. Документ каталога космического телескопа](../../tutorials/spacecraft/10_spacecraft_catalogue_document.py) | См. функции в файле |
| [11. Условия пригодности научного наблюдения](../../tutorials/spacecraft/11_observation_contracts.py) | См. функции в файле |
| [12. Прибор на аппарате: общая программа и исполнение через SoapAdapter](../../tutorials/spacecraft/12_system_instrument.py) | `--run` |
| [13. Допуск наземного приёмника к бортовому потоку данных](../../tutorials/spacecraft/13_receiver_admission.py) | `--run` |
| [14. Общий опыт двух КА и полные задержки космос–космос](../../tutorials/spacecraft/14_space_space_delays.py) | `--run`, `--nominal`, `--ephemeris`, `--eop`, другие — в файле |
| [15. Короткая экспозиция SOAP с учебной радиометрией](../../tutorials/spacecraft/15_radiometer_example.py) | `--output`, `--stages`, `--on-off`, `--spectrum` |
| [16. Пороговое обнаружение событий и задержка результата](../../tutorials/spacecraft/16_solar_event_example.py) | `--dataset`, `--output` |

### SoapAdapter

`spacecraft/soap`

| Пример | Аргументы командной строки |
| --- | --- |
| [01. Состояние установки SoapAdapter](../../tutorials/spacecraft/soap/01_status_and_install.py) | См. функции в файле |
| [02. Проверка входных данных SOAP](../../tutorials/spacecraft/soap/02_validate_payload.py) | `--data-root` |
| [03. Расчёт орбиты и ориентации через SoapAdapter](../../tutorials/spacecraft/soap/03_run_propagation.py) | `--data-root` |
| [04. Исполнение одной команды аппарата](../../tutorials/spacecraft/soap/04_run_single_action.py) | `--data-root` |
| [05. Исполнение последовательности команд аппарата](../../tutorials/spacecraft/soap/05_run_sequence.py) | `--data-root` |
| [06. Короткий ввод и временная история SoapAdapter](../../tutorials/spacecraft/soap/06_short_example.py) | См. функции в файле |

## Астрометрия и каталоги

| Пример | Аргументы командной строки |
| --- | --- |
| [01. Получение и сохранение данных ALMA](../../tutorials/astrometry/01_alma_flux_snapshot.py) | `--source`, `--date`, `--frequency-hz`, `--output`, другие — в файле |
| [02. Один скан с полной ARIADNA и явной моделью ошибок](../../tutorials/astrometry/02_eop_example.py) | `--ephemeris`, `--eop`, `--output`, `--icrf3`, другие — в файле |

## Оптимизация и ограничения

| Пример | Аргументы командной строки |
| --- | --- |
| [01. Проверка полноты заданных ограничений](../../tutorials/optimization/01_constraint_coverage.py) | См. функции в файле |
| [02. Использование библиотечных процедур](../../tutorials/optimization/02_routines.py) | См. функции в файле |
| [03. Мягкие предпочтения при планировании](../../tutorials/optimization/03_soft_constraints.py) | См. функции в файле |
| [04. Обязательные временные ограничения](../../tutorials/optimization/04_hard_constraints.py) | См. функции в файле |
| [05. Перенос целого блока наблюдений](../../tutorials/optimization/05_block_search.py) | См. функции в файле |
| [06. Выбор параметров общего опыта и повторный расчёт найденного варианта](../../tutorials/optimization/06_system_design.py) | `--directory` |
| [07. Внешний оптимизатор SciPy через стандартный L1 API](../../tutorials/optimization/07_external_optimizer.py) | `--output` |
| [08. Замена L2 алгоритмом назначения SciPy и ремонт расписания](../../tutorials/optimization/08_external_scheduler.py) | См. функции в файле |
| [09. Серия опытов на трёх антеннах и поиск L1 с метрикой из скрипта](../../tutorials/optimization/09_antenna_study.py) | `--output`, `--algorithm`, `--metric`, `--limit`, другие — в файле |

## Проекты наблюдений S01–S09

| Пример | Один расчёт из папки проекта |
| --- | --- |
| [S01. Серия РСДБ космос–Земля с GDS, SOAP, ARIADNA и изображением](../../tutorials/scenarios/S01/main.py) · [world.py](../../tutorials/scenarios/S01/world.py) · [variants.py](../../tutorials/scenarios/S01/variants.py) | `python -I main.py` |
| [S02. Спектральная линия, общий опорный скан и две разгрузки аппарата](../../tutorials/scenarios/S02/main.py) · [world.py](../../tutorials/scenarios/S02/world.py) · [variants.py](../../tutorials/scenarios/S02/variants.py) | `python -I main.py` |
| [S03. Три станции, четыре источника ICRF3 и оценка параметров вращения Земли](../../tutorials/scenarios/S03/main.py) · [world.py](../../tutorials/scenarios/S03/world.py) · [variants.py](../../tutorials/scenarios/S03/variants.py) | `python -I main.py` |
| [S04. Два солнечных радиометра и доставка событий](../../tutorials/scenarios/S04/main.py) · [world.py](../../tutorials/scenarios/S04/world.py) · [variants.py](../../tutorials/scenarios/S04/variants.py) | `python -I main.py` |
| [S05. Общий опыт: наблюдение на борту, доставка и научный скан приёмной сети](../../tutorials/scenarios/S05/main.py) · [world.py](../../tutorials/scenarios/S05/world.py) · [variants.py](../../tutorials/scenarios/S05/variants.py) | `python -I main.py` |
| [S06. Графовый Transformer и GDS на отдельных семействах сеансов РСДБ](../../tutorials/scenarios/S06/main.py) · [world.py](../../tutorials/scenarios/S06/world.py) · [variants.py](../../tutorials/scenarios/S06/variants.py) | `python -I main.py` |
| [S07. Перенос внешнего Decision Transformer между программами наблюдений](../../tutorials/scenarios/S07/main.py) · [world.py](../../tutorials/scenarios/S07/world.py) · [variants.py](../../tutorials/scenarios/S07/variants.py) | `python -I main.py` |
| [S08. Две формы экрана, момент солнечного давления и нагрузка маховиков](../../tutorials/scenarios/S08/main.py) · [world.py](../../tutorials/scenarios/S08/world.py) · [variants.py](../../tutorials/scenarios/S08/variants.py) | `python -I main.py` |
| [S09. Совместные межбортовые видности и поток источника](../../tutorials/scenarios/S09/main.py) · [world.py](../../tutorials/scenarios/S09/world.py) · [variants.py](../../tutorials/scenarios/S09/variants.py) | `python -I main.py` |

## Сценарии нескольких предметных областей

| Пример | Аргументы командной строки |
| --- | --- |
| [01. Свой блок и явные области анализа одного исполнения](../../tutorials/workflows/01_user_blocks.py) | `--output` |
| [02. Орбита и поиск окон наблюдения](../../tutorials/workflows/02_svlbi_orbit_window.py) | `--orbit`, `--target`, `--search-start-utc`, `--search-end-utc`, другие — в файле |
| [03. Сканы, обслуживание и калибровки КРСДБ](../../tutorials/workflows/03_svlbi_service_chain.py) | `--output`, `--intent` |
| [04. Выбор калибратора из каталога](../../tutorials/workflows/04_svlbi_calibrator_selection.py) | `--output`, `--intent` |
| [05. Собственная программа окон и перенос физического состояния](../../tutorials/workflows/05_windowed_execution.py) | `--output` |
| [06. Создание задачи по орбитальному окну](../../tutorials/workflows/06_orbit_window_workflow.py) | `--data-root`, `--project`, `--orbit`, `--search-start-utc`, другие — в файле |
| [07. Подготовка вариантов приёмников и записи](../../tutorials/workflows/07_svlbi_receiver_modes.py) | `--output` |
| [08. Геометрическое покрытие и диаграмма РСДБ](../../tutorials/workflows/08_svlbi_geometry.py) | `--execution`, `--source-id`, `--output` |
| [09. Две станции: общий пункт сборки и независимые получатели](../../tutorials/workflows/09_multistation_delivery.py) | `--run`, `--separate-receivers` |
| [10. Конструктор и повторные pipeline через номинальный L4](../../tutorials/workflows/10_science_workflow.py) | `--output` |

## Обучение

| Пример | Аргументы командной строки |
| --- | --- |
| [01. Подготовка данных и обучение модели](../../tutorials/training/01_training.py) | `--data-root`, `--project`, `--benchmark-config` |
| [02. Отключение обученной модели в новой задаче](../../tutorials/training/02_disable_learned.py) | См. функции в файле |

## Механика и внешние цифровые двойники

| Пример | Аргументы командной строки |
| --- | --- |
| [01. Новый внешний симулятор MuJoCo и физические пробы GDS](../../tutorials/mechanics/01_mujoco_example.py) | `--output` |

Указатель обновляется командой `python scripts/planner/check_documentation.py --update-tutorials`.

<!-- tutorials: generated:end -->
