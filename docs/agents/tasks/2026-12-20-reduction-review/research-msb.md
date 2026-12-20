# MSB. Как сократить число классов без второго исполнителя

Исследование на `240301a1a2ec5d9274e31cdca0c08bf1f06f73f4`. При осмотре изменены только SESSION.md и каталог этой задачи. Проверены исходники, девять main.py и установленный `msb_arch 3.3.0` из `.venv/lib/python3.12/site-packages/msb_arch`. Прототипы в рабочем каталоге исследования отделены от исходников. Тестовые наборы и научные расчёты не запускались.

**Первая очередь — свести 41 класс операций к шести статическим группам, сохранив пять самостоятельных реализаций.** Уходит 35 классов. Оценка чистой экономии в src составляет 32–47 строк. Вторая возможность — убрать 43 авторских класса задач. Для неё стоимость поддержки второго способа объявления может поглотить всю экономию. Массовое удаление самих шагов по отсутствию в main.py нарушит интерфейс редактора и установленных расширений.

## Точная граница подсчёта

Подсчитаны строки от class до конца тела по AST, без пустых строк и полнострочных комментариев, со строками документации. Включено наследование через промежуточные типы и импорт с псевдонимом. Для src получается 100 конкретных классов, 2207 строк.

| Семейство | Классы | Строки | Состав |
|---|---:|---:|---|
| Операции planner вне L5 | 27 | 346 | 25 наследников PlannerOperation, Snapshot и ConstraintCoverage напрямую от Super |
| Общий L5 | 2 | 22 | Train, Propose |
| Графовый L5 | 16 | 174 | 14 собственных операций и две специализации общих |
| Приложение | 1 | 110 | RunScript в src/app/backend/scripts/operation.py |
| ScenarioTask | 54 | 1555 | 53 прямых наследника, RunTrainingExperimentCase через RunExperimentCase |

У 46 операций 44 различных имени, 512 строк методов обработки, 4 строки инициализатора Snapshot, 46 заголовков, 46 строк описаний классов и 44 строки OPERATION. У задач 976 строк методов run_*, 164 строки остальных методов, 253 строки объявлений и псевдонимов, по 54 строки заголовков, описаний и TASK. Два базовых публичных класса учитываются отдельно — PlannerOperation 12 строк, ScenarioTask 65. Оба экспортированы в `src/planner/integration.py`. За пределами src есть живые ComparePolicies (86 строк) в `external/learning/decision_transformer/aps_decision_transformer.py:236` и SummarizePlannedScans (19) в `tutorials/antenna/18_plugin_example.py:72`.

## Что действительно делает MSB

* В `src/planner/runtime/runs/manipulator.py:94–115,155–183` MissionPlanner подключает метрики, журнал и измерения, собирает реализации и контракты, регистрирует каждую операцию, сверяет набор имён и подключает OperationBoundary. Сборка в `runtime/catalogue/operation_catalogue.py:103–160` различает стандартный глагол, замену провайдером и новый глагол с пространством имён. Фактические входы выводятся из наличия методов. Схемы параметров, результатов, права и очереди задаются явно. Именно так базовый train работает без графового поставщика и получает дополнительный вход DatasetManifest при его подключении.
* В установленном `mega/manipulator.py:754–791,932–947,1412–1454` register_operation принимает объект с execute и явное имя. Он назначает экземпляру _operation, создаёт фасад и вызывает execute выбранного объекта. В `super/super.py:375–453,501–526` выбор идёт по имени, MRO входа и общему обработчику. Кэш принадлежит экземпляру. Общий реестр методов манипулятора индексируется по классу и запоминает первый экземпляр, поэтому отдельно проверить именованные методы. Для штатного вызова Super.execute берёт метод с текущего экземпляра.
* `catalogue.py:68–104,205–251,298–327` строит таблицу из исходных методов класса и предков. Он следует также вызовам других методов этого класса. `register_method` для методов объекта, `register_deferred` для отложенной сборки и добавление атрибута во время выполнения не заменят статические объявления. При запросе каталога отложенные объекты создаются. `get_catalogue` отдаёт и `operations` MSB, и `public_operations`, и задачи. Серверный маршрут находится в `src/app/backend/adapters/web/api.py:318`, CLI использует тот же источник.
* ScenarioTask относится к APS. В MSB все такие задачи проходят через одну операцию RunTask из `src/planner/operations/tasks.py`. В `ports/tasks.py:29–83` класс строит OperationDescriptor и связывает публикации с именем TASK. В `runtime/registry.py:104–122` выбирается установленная задача. После допуска RunTask выбирает run_<тип> по MRO. Публичный контракт расширений и его ограничения на классы заданы в `ports/__init__.py`, `runtime/extensions.py:148–156,204–213`.

### Наблюдения на установленном пакете

Под общим ограничителем запускались `python3 "$T/scan.py"` и `.venv/bin/python -I "$T/probe2.py"`, T — рабочий каталог reduction/msb. Временный модуль содержит статически восстановленные из AST тела методов и исходное наследование. Сравнение `msb_arch.catalogue.derive` для 46 пар «класс, глагол» до и после группировки ниже не нашло отличий. Это проверка метаданных исходников, тела алгоритмов APS в этой пробе не исполнялись.

Дополнительно два настоящих фасада Manipulator над простым объектом вернули 19, 42, 27 в последовательности plan, simulate, plan. При регистрации одного и того же экземпляра под обоими именами plan вернул 42 вместо 19. Метод, присвоенный после определения класса, вернул 19, но каталог plan оказался пустым. При объединении всех методов без разделения префиксов у prepare появился вход optimization_schedulecandidate, у edit — block_plannode, у dataset — aggregation_datasetmanifest. Это воспроизведённые ошибки, проверка только факта исполнения их пропускает.

## Группы операций

В каждой строке заменить перечисленные объявления одним классом в том же модуле. Сохранить тела и имена обработчиков с буквальными ключами параметров.

| Модуль относительно src/planner | Исходные классы |
|---|---|
| operations/workflow.py | Prepare, Configure, Freeze, Schedule, Check, Edit, Repair, Simulate, Synthesize, Infer, Evaluate, Optimize, Assess |
| operations/hierarchy.py | ReferenceBlock, ForkBlock, EditBlock, ExpandBlock, InsertBlock, MoveBlock, AdvanceHorizon, PrepareOptimization |
| operations/pipelines.py | RunPipeline, RunTrainingPipeline |
| plugins/training/core/operations.py | Train, Propose |
| plugins/training/graph_transformer/workflow/operations.py, набор данных | GenerateTrainingInstances, SolveTeacher, PerturbPlans, SelectSimulationBatch, SimulateTraining, RunScienceGenerator, BuildDataset, Dataset |
| Там же, обучение и применение | Train, RegisterModel, Propose, Benchmark, PromoteModel, CollectModelPlans, MergeDatasets, DatasetAggregation |

Последняя группа наследует общий L5. У train сохраняются оба типа, у propose сохраняется переход через super() к внешней модели. Раздельно остаются Snapshot, ConstraintCoverage, InstantiateRoutine, RunTask и RunScript. Перенос одиночных реализаций потребует новых зависимостей между модулями. У RunScript отдельно контролируются установленный поставщик, среда процесса и закреплённые файлы. У RunTask остаётся единственная точка исполнения именованных задач.

**Как привязать.** У группы хранить отображение «имя глагола → его прежнее описание». Для одиночной операции сохранить OPERATION. Собирать пары имени и класса в прежнем порядке контрактов, проверять совпадение имён и дубли. В `plugins/builtin.py:174` заменить позиционную связку классов и контрактов явной привязкой по глаголу. В `assemble_operations` брать описание выбранного глагола, не общее описание группы. Создавать на глагол отдельный объект, передавать имя в register_operation и устанавливать публичное instance.OPERATION до инициализации Super для корректного пространства имён keep_result. Не записывать закрытые поля MSB. В `validate_plugins` проверять принадлежность глагола объявлениям группы, оставив проверку Super, версии и владельца.

**Цена.** Точно затронуто 494 строки, из них 373 строки методов сохраняются. Модель замены — 373 + 6 заголовков + 41 строка пар имени и описания + 12 строк границ словарей = 432. Валовая разница 62 строки. На выбор и проверку реализации, регистрацию экземпляров, извлечение описания и обновление списков закладывается 15–30 дополнительных строк за вычетом заменяемых. Это оценка до реализации. Отдельно потребуется изменить прямые импорты Evaluate в test_orbit_window_operations и test_metric_units, Configure в test_engine_context, RunTrainingPipeline в test_scenario_workflows, Propose в test_training_inference_modes. Внешние прямые импорты этих конкретных классов станут несовместимы. Простое присвоение старого имени объединённому классу не сохраняет его OPERATION.

## Задачи APS

Возможная замена — одно объявление с именем, типами входа, схемами, обработчиком и результатами. Контекст конкретного вызова содержит planner, права и пространство публикации. Один дескриптор обслуживает доску, проверку и запуск. Глобальный объект не удерживает проект. Нельзя разрешать загрузку Python-функций из входного JSON.

* 36 обычных задач с одним обработчиком, 828 строк — CreateAssetStudy, CollectReceiverData, ExperimentMatrix, CollectExperimentRun, EvaluationMeasurements, FreezeExperimentProtocol, ReviseExperimentProtocol, AnalyzeExperiment, ExperimentAnalysisView, ExportExperiment, OptimizeExperimentSystem, SelectExperimentDesign, InspectExperimentSystem, BindExperimentSystem, InspectSystemBindings, CompileExperimentSystem, EvaluateExperimentSystem, AllocateMission, SearchOrbitWindows, MaterializeOrbitWindow, CompareOrbitWindows, CaptureParameterPassport, ParameterPassportView, GenerateAntennaCandidates, AllocateAntennaWindows, SaveSurveyBlock, ApplyCalibrationFlux, ApplyCalibrationCatalogue, GenerateScienceCatalogue, ExportScienceCatalogue, CreateCatalogueIntent, ScienceChannelsView, SaveTrainingFiles, TrainingResult, EvaluateResourceLedger, RecoverSchedule.
* 7 задач с одним телом для нескольких входов, 126 строк — InspectSystemInput, RefineMission, ImportIcrf3, PlanSurvey, RefreshCalibrationFlux, AntennaQuality, SpacecraftObservations. Сохранить 17 привязок к типам, отдельные схемы и форматы.
* 11 специальных задач, 601 строка — EvaluateAssetStudy, RunExperimentCase, RunTrainingExperimentCase, ParameterPassport, ApplyAntennaEvent, AddTargetOfOpportunity, SynthesizeInstrument, AnalyzeExecutionChannels, SaveTrainingProject, FailureComparison, CheckSpacecraftTransition. Оставить до решения о смене интерфейса расширений. Здесь есть выбор обработчика по типу, дополнительные публикации, особые проверки, бюджет и наследование с другой очередью. Например, RunTrainingExperimentCase занимает четыре строки и меняет исполнителя при том же алгоритме.

Первые две группы — 954 строки. При сохранении 640 строк методов, 43 описаний и 185 строк метаданных за вычетом 12 псевдонимов и 43 RESULT_TYPES, перенесённых в заголовки, плюс 43 заголовка объявлений и 43 закрывающие строки получится около 899. Валовая экономия 55 до переноса длинных заголовков. Для настоящего отказа от классов понадобится поддержка значений в проверке плагинов, построении контрактов, вызове, контроле прав и фиксации версий. При бюджете 55–90 дополнительных строк чистая экономия от нуля до роста на 35. Декоратор, создающий подкласс через type, всего лишь скроет классы и потребует явной привязки к исходнику. Два параллельных формата ради экономии вводить не стоит.

Особенно важны `runtime/system/workflow.py:45` (валидация сценария и запрет trainer), `src/app/backend/jobs/job_manager.py:98` (бюджет и исполнитель), `adapters/web/api.py:389` (только чтение). `runtime/source_version.py:114–116` и `runtime/engines/implementation.py:54` хешируют файлы и MRO реализации. Для задачи-функции потребуются идентичности самой функции, контекста и зависимостей. Один хеш общего адаптера не отражает изменение предметного расчёта. Внешний пример интерфейса — `docs/planner/external_modules/MSB.md:373`.

## Где достаточно функций

Для новых численных методов уже есть `Module` и `plugin` в `src/planner/runtime/engines/functional_modules.py`, экспортированные из `planner.integration`. Общие исполнители связывают функцию с L1–L5, заданным прибором, типом ответа, проверяемыми параметрами, остановкой и версиями пакетов. S07 показывает границу этого механизма. Внешний модуль поставляет функции обучения и применения, а независимое сравнение моделей остаётся отдельной задачей очереди trainer. Если встраивается только ещё один метод решения уже существующей задачи, лишний класс операции не нужен.

Перед переносом стоит определить, входят ли в поддерживаемую поверхность прямые импорты конкретных классов обработчиков из внутренних файлов. Если нужны именно они, группировку можно начать с операций иерархии и генерации данных без переименования Evaluate, Configure, RunTrainingPipeline и Propose. Это уменьшит экономию. Поддержка публичных PlannerOperation, ScenarioTask, старых имён глаголов и идентификаторов задач возможна в обоих вариантах.

## Проверка после решения владельца

1. Сохранить эталоны обеих частей каталога, задач, прав, портов, описаний и команд с полным набором провайдеров, без графового L5 и без GDS. Проверить совпадение типов, calls, accepts, requires, названий, действий с повторяющимися префиксами и отказов на несовместимую версию. Повторить test_operation_plugins, test_operation_contracts, test_scenario_workflows, test_domain_contracts и test_execution_requirements в tests/planner/runtime.
2. Запустить девять main.py с установленным planner без приложения и те же графы из конструктора. S01–S03, S08 и S09 вызывают prepare, schedule, check, simulate, synthesize, infer. S05 заканчивается inspect. S04 дважды вызывает synthesize_instrument через run_task. S06 проходит сборку данных, train, benchmark и propose. S07 вызывает train трижды, затем propose, repair и задачу внешнего поставщика compare_decision_policies. Оба маршрута L5 нужны. Сверить результаты, типы и имена опубликованных объектов.
3. Проверить L1 и L2 через optimize и schedule, физическую L3, научную L4, замену L5 и пользовательский плагин. Разделить проверку ролей учётной записи, чтение HTTP и реальные job worker, trainer и script. В новом проекте воспроизвести журнал через MissionPlanner.replay, проверить вложенные шаги, отмену, версии и воспроизводимость отказов. Изменение кода должно по-прежнему выявляться при проверке происхождения.
