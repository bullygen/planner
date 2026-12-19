# Реальные внешние методы в библиотеке

На a06a435cee72731c6a0bd73c1cf381e642d0c4a8 выполнена проверка программ из docs/planner/L*/external.md. В начале изменены SESSION.md и каталог этой постановки. В work/python/native установлен asc-mission-planner 0.1.1. Доступны SciPy 1.16.2, mujoco-core 4.0.0, stable-baselines3 2.7.1, gymnasium 1.2.2, torch 2.8.0+cpu. Точек входа пяти учебных пакетов в исходном окружении не было.

## Как отличить подключение от исполнения

- L1. tutorials/optimization/07_external_optimizer.py объявляет example-scipy-de как outer. Через planner.optimize выполнено 10 оценок differential_evolution, максимальная среди них экспозиция 24,63382494424301 с. Глобальная оптимальность не установлена.
- L2. tutorials/optimization/08_external_scheduler.py регистрирует scheduler example-scipy-assignment. Два старта 30 и 60 с, стоимость 0 с. В schedule.diagnostics.assignment указан scipy.optimize.linear_sum_assignment. Назначение подтверждает отдельная антенная модель.
- L3. tutorials/mechanics/01_mujoco_example.py регистрирует пару example-mujoco-gds и example-mujoco для своего механизма. Время команд 0,4 с, native_runs=4, два вызова для префиксов, угол в конце −0,10402603152889157 рад.
- L4. tutorials/antenna/16_external_spectrum.py с --science явно включает example-spectrum-observation и example-spectrum-fit. Три измерения, ранг 2, индекс −0,6822545146269353. Модель синтетическая, одна идеальная станция.
- L5. tutorials/antenna/15_external_ppo.py --steps 4 обучает example-external-ppo. Состояние COMPLETE, четыре шага, предложение с экспозицией 20 с проверено, resume прочёл сохранение. Это проверка API, качество политики не оценивалось.

Общий прогон команд 1–5 упёрся в 60 с уже после L3. Отдельно повторены L4 и L5 как туториалы, 15,474 с, 334,82 МиБ. Рабочее окружение runtime создано штатными scripts/planner/build_consumer.py environment и providers из копии установленного wheel. Команда providers берёт pyproject.toml прямо из статей и собирает самостоятельные пакеты. Пик сборки 145,26 МиБ, время 9,633 с. В src/planner/runtime/extensions.py installed_plugins разрешает доверенные пакеты. Вызов planner.integration.Module.use задаёт EngineProfile, для L5 меняет scenario.config.training_module, настройки пишет в module_parameters. Импорт присланных исходников проектным анализатором не нужен. Каждый запускающий интерпретатор должен располагать своими установленными провайдерами.

## Один проект

Установленные пакеты автоматически обнаружены в новом MissionPlanner вместе с ProjectStore и run_directory. Подготовленный в рабочей папке runtime/sample/main.py пример передан ведущему. Три независимых входа ExperimentIntent нужны из-за несовместимых физических моделей. При попытке дать короткому входу три интервала сработал 1800_ASSIGNMENT_INPUT. Сетка должна помещаться в его горизонт.

- Один антенный скан с окном назначения 60 с, длительность интервала 30 с. L1 меняет экспозицию от 20 до 25 с, scipy назначает скан, штатная модель движений проверяет. При maxiter=0 и popsize=5 фактически исполнено пять оценок, выбранная экспозиция 24,09417734788765 с. На этом же входе L5 обучен через planner.train, проверен через propose(model_entry=model, sandbox=True) с экспозицией 20 с. Повторный train(resume=True) идентичен.
- Три скана одной цели с частотами 1, 2, 4 ГГц. L2 назначил 60, 120 и 180 с. После simulate вызваны synthesize(seed=7) и infer. Оценка 1,974068127633864 Ян, индекс −0,719877773286886, стандартная ошибка 0,04359126097953331.
- Механизм с двумя импульсами через evaluate, подтверждены четыре нативных вызова MuJoCo.

После store.save и store.open проверены 35 объектов, в том числе три исходных входа и результаты. Общая проверка на установленных пакетах 15,182 с, 361,29 МиБ. Каждая проверка выполнялась последовательно под flock и local_check.

## Подготовка мира

В src/planner/plugins/experiment/{antenna,spacecraft}/system_program.py оба списка CONFIGURATION_FIELDS разрешают module_parameters, но пропускают training_module. Подготовка отказывает с SYSTEM_PROGRAM_CONFIGURATION_UNSUPPORTED. Для L5 сохранять это имя в конфигурации физического входа безопасно, оно не ссылается на прежние цели. Проверка пригодности входа конкретной политике остаётся у соответствующего модуля.

У антенного мира нет передачи частот в новые цели. prepare_antenna_program переносит только явно выбранные instrument_ids, а external_spectrum отсутствует в разрешённых полях. Внешний генератор требует совпадения модели станции и цели с каждым исполненным сканом и action.parameters.frequency_hz. Для примера L4 выбран прямой вход, без выдуманной частоты и незаметной подстановки из старой программы. Собственный L3 механического шарнира также является отдельным прямым входом. Согласовано с ведущим.
