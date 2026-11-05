# Обучение движков L1/L2

Код расположен в `src/mission_planner/plugins/training`. Физические модели остаются в
сценарных плагинах. Антенная сеть использует свой twin и оценку ПВЗ; spacecraft
и SVLBI используют SOAP и ресурсную модель L3. Их разделение видно в
`training/antenna/features.py`, `training/spacecraft/features.py` и
`training/masks.py`. Общая сеть не требует от антенной задачи ресурсы КА.
Учебный адаптер прибора подключается через `ApplicationPlugin.training_domains`:
[канонический вход и graph/action контракт](INSTANCES.md),
[выбор учителя и структурного checker](TEACHERS.md). Общие entrypoints
используют состав плагинов проекта; новый прибор не требует новой MSB-операции.
Состав задачи и параметров действий описан в [контракте §1](INSTANCES.md#задача-планирования-1),
а поддержанные роли и незакрытые требования к L1 — в [контракте §2](NETWORK.md#роли-learned-компонентов-2).

Точные версии выбранных конфигураций, датасетов, запусков и моделей можно
связать в отдельный [состав TrainingProject](PROJECT.md). Изменение конфигурации
создаёт новую revision, сохраняя исходные данные прежних запусков.

Для КА/SVLBI training использует общую для этих сценариев границу SOAP:
[неизменная база и отображение действий](../../development/upstream/soap/adapter/PAYLOAD.md#неизменная-база-и-последовательность-исполнения).
Учебные labels не меняют физический JSON исходной конфигурации.

Текущая схема графа — `planning-graph-1.2`: station nodes сохраняют положение,
скорости обеих осей и время состояния после управляемой остановки, чтобы случаи с движущейся и неподвижной антенной не
сливались в одинаковые входы. Старые графы/датасеты и weights схем 1.0/1.1
отвергаются явно; требуется пересоздать instances/dataset и обучить модель
на сервере. Сохранённые артефакты не перезаписываются и legacy weight mapping
не добавляется. Физический контракт: [ANTENNA_MOTION.md](../antenna/ANTENNA_MOTION.md).

## Выполнить учебный расчёт

После [установки зависимостей](../../deployment/DEPENDENCIES.md), включая PyTorch из
`external/dependency_manifests/requirements-training-cpu.lock`, выполните в контейнере:

```bash
python tutorials/training/01_training.py --data-root /data/tutorial-training
```

Пример создаёт четыре семейства антенных задач, по три запуска GDS на каждое,
локальные изменения планов и до 12 выбранных оценок L3/L4. Он обучает небольшую
сеть примерно на 1,1 млн параметров и сохраняет `TrainingRun`.
С `--benchmark-config benchmark.json` пример выполняет также benchmark и
регистрацию; неуспешные критерии оставляют результат сравнения без записи
реестра. Малый учебный набор не гарантирует прохождение критериев.
Это проверка программного пути, а не достаточный набор для научного применения.
Повторный запуск использует сохранённые teacher, simulation и epoch checkpoints.

В браузере: создайте проект → на вкладке «Обзор» выберите «Обучение
планировщика» → добавьте пример → «Собрать датасет». После завершения откройте
результат, проверьте параметры и нажмите «Обучить модель». Отдельный процесс
`worker --kind trainer` обслуживает эти задания. После обучения выберите `TrainingRun` → «Сравнить модель», укажите
закреплённый DatasetManifest и конфигурацию benchmark. Если критерии пройдены,
вернитесь к TrainingRun → «Зарегистрировать экспериментальную модель» и
задайте `benchmark` — имя результата сравнения. Регистрация не меняет
активный классический GDS.
Состав артефакта, проверки перед регистрацией и разрешённые статусы описаны
в [контракте и реестре моделей](MODEL_REGISTRY.md).
В запросе доступны [веса ошибок, размер пакета и выбор оптимизатора](OPTIMIZATION.md);
раскрытые настройки сохраняются в `TrainingRun.config`.
Успешный `train` также публикует [итоговый JSON обучения](TRAINING_RESULT.md).
После benchmark его можно сформировать заново с сохранённым evidence L1/L2;
рекомендация отчёта не переключает активную модель. Полные критерии допуска
и все десять ограничений первой версии описаны в [ADMISSION.md](ADMISSION.md).

## Датасет и происхождение меток

Обязательные поля, сохранённые версии, hash и повторная публикация описаны в
[паспорте датасета](DATASET_MANIFEST.md). Неполный manifest отвергается до обучения.
Поля отдельной последовательности, смысл неизвестных labels, упакованные маски
и prefix index описаны в [контракте episode](EPISODES.md).

`ScenarioGeneratorConfig.config` содержит следующие разделы:

| Поле | Назначение |
|---|---|
| `generation.max_instances` | Положительный целый предел числа исходных задач; сумма всех families проверяется до генерации |
| `generation.families` | Уникальный непустой `family_id`, один `split`, положительное целое `instances`, неотрицательный целый `seed` |
| `families[].intent` | Полная пользовательская задача; альтернатива `scenario` + `options` учебного генератора |
| `families[].parameters` | Явные диапазоны: `target=options` до фабрики либо `config` после; `uniform` или целочисленное `uniform_integer`. [Настройка N, ресурсов и среды](CONFIGURATION.md) |
| `families[].objective_names` | Подмножество уже объявленных целевых метрик, если требуется |
| `teacher.restarts` | Число запусков выбранного учителя на instance, от 2 до 1000; штатный учитель — GDS |
| `teacher.physical_checks` | Включить дорогие callbacks уже при teacher search; по умолчанию только структура |
| `perturbations` | `per_plan`, `seed`, `move_slots`: локальные move/drop/swap |
| `selection` | Целая неотрицательная квота номинальных планов `max_rollouts` и `per_instance` на каждый generator данного instance; дополнительные assessment/native вызовы считаются отдельно |
| `simulation` | Только L3: `workers` от 1 до 32, `diagnostic_every` |
| `science` | Отдельный L4: `enabled` (boolean), `workers` от 1 до 32 |
| `dataset.max_pairs_per_instance` | Предел сохраняемых однозначных Pareto ranking pairs |

Порядок стадий — сериализуемый `Manipulator.pipeline`; каждый шаг является MSB
операцией и попадает в журнал: `generate_training_instances`, `solve_teacher`,
`perturb_plans`, `select_simulation_batch`, `simulate_training`,
`run_science_generator`, `build_dataset`.
Операция `dataset` выполняет всю последовательность. В `simulate_training`
для КА выполняется native validation каждого уникального SOAP template, затем
полный изолированный rollout. Имя операции общее, потому что антенный сценарий
не использует SOAP. L4 читает сохранённое исполнение отдельной операцией;
[граница L3/L4, повтор и перенос](EVALUATION.md) описывает её ссылки и ошибки.

### Сохранить и повторить определение pipeline

`plugins.training.pipelines.dataset_pipeline(config, source=source.name)` возвращает
обычный JSON-совместимый словарь. Первый шаг — встроенный MSB `inspect/get_item`:
он находит `ScenarioGeneratorConfig` в открытом проекте. Остальные шаги получают
результаты через `@instances`, `@teacher` и следующие ссылки. В определении
нет живых Python-объектов или импорта пользовательского кода.

```python
import json
from pathlib import Path
from mission_planner.plugins.training.pipelines import dataset_pipeline

path = Path("pipeline.json")
path.write_text(json.dumps(dataset_pipeline(source.config, source=source.name)))
result = planner.pipeline(json.loads(path.read_text())).output
```

Проект должен содержать исходную конфигурацию с этим именем и её артефакты.
Для переноса нужен экспорт проекта вместе с blobs; один `pipeline.json` их не
заменяет. Выполняйте расчёт в подготовленном серверном контейнере. Учебный
пример `tutorials/training/01_training.py` сохраняет такую последовательность, добавляет
`train`, а при заданном `--benchmark-config` — `benchmark` и `register_model`;
исполняется именно прочитанный JSON.

Полную последовательность возвращает `training_pipeline`. Результат
`@dataset` передаётся в benchmark непосредственно; сравнение получает
`@training` до появления записи реестра:

```python
from mission_planner.plugins.training.pipelines import training_pipeline

pipeline = training_pipeline(source.config, source=source.name,
                             training=training_configuration,
                             benchmark=benchmark_configuration)
# Последние шаги:
# training: train(@dataset)
# comparison: benchmark(@training, dataset=@dataset)
# registry: register_model(@training, benchmark=@comparison)
result = planner.pipeline(pipeline, raise_on_error=False)
store.save(project.name, project)  # сохраняет также завершённые стадии при отказе
if not result.failed:
    entry = result.output
    assert entry.state == "EXPERIMENTAL"
```

`training_configuration` и `benchmark_configuration` — заранее подготовленные
настройки [стадий](STAGES.md) и [критериев сравнения](BENCHMARK_REPORT.md).
Python/GUI также принимают имена сохранённых DatasetManifest/BenchmarkRun.
Если benchmark завершился с `passed=false`, результат сохраняется, а
регистрация возвращает `MODEL_BENCHMARK_FAILED`. Если расчёт benchmark
завершился исключением, MSB пропускает зависимую регистрацию. Ни один случай
не создаёт запись реестра. Для двух ролей передайте `benchmarks=[l1, l2]`;
критерии каждой роли проверяются независимо. Повышение статуса остаётся
отдельным действием. [Матрица тестов](TESTS.md) отделяет replay программной
цепочки от научного воспроизведения настоящего обучения.

Поля всех семи разделов проверяются до первого шага. Неизвестные поля,
включая `operation`, `obj`, `method`, `after`, `attributes`, в параметрах стадий
дают `TRAINING_PIPELINE_CONFIG_INVALID`; диапазоны значений проверяют сами
операции. Параметры передаются через отдельное поле MSB `attributes`.
При ошибке MSB пропускает зависимые стадии, записывает отказ в журнал и
сохраняет уже завершённые результаты. Сборка pipeline не меняет конфигурацию.

Сервер ставит операции обучения в очередь `trainer`; обычный `worker` их не
забирает. В Python прямой `planner.pipeline` синхронен: его вызывают из
вычислительного процесса, а не из обработчика HTTP. `train`, `benchmark`,
`register_model` и `promote_model` — отдельные MSB операции; регистрация
требует успешного evidence и оставляет `EXPERIMENTAL`, повышение статуса
выполняется явно с повторной проверкой evidence.

Сохранённый журнал повторяется публичным MSB replay после восстановления
исходного проекта. Записи исполняются последовательно, потому что входы
следующих стадий появляются в предыдущих. Общий `app.replay_run` читает и пишет
артефакты в копии проекта, включая потоковые JSONL/files; исходный проект не
изменяется. Внешняя операция `dataset` тоже записывается в журнал вместе с
внутренними стадиями: её replay повторно вызывает последовательность и может
использовать checkpoints. Для явного журнала каждой стадии используйте плоское
определение из `dataset_pipeline`, как в примере выше.

Структурная допустимость, успех L3 и научные метрики — разные поля. Невызванный
L3 означает `simulation_success: null`. Ошибка L4 сохраняется с диагностикой;
отсутствующая научная метрика не становится нулём. Неудачные plans/rollouts
остаются в индексе. `expensive_label_count` считает записи оценки, включая
структурные отказы, `expensive_rollout_count` — полученные исходы L3,
`full_native_calls` — полные вызовы SOAP.

Разделы: `train`, `validation`, `test`, `ood_test`. Семейство нельзя разделить
между ними. Все четыре раздела должны быть непустыми перед `train`; train-only
delta сначала объединяется с основным набором. Index, instance и episode
сверяются до расчёта нормировки. Подробности и ошибки:
[разделение данных](DATA_PARTITIONS.md). Дополнительно отклоняются одинаковые задачи, различающиеся только
служебным именем/seed, L1/L2 профилем, бюджетом поиска или начальным
приближением и помещённые в разные splits. Физические движки L3/L4, эпоха,
ограничения и параметры аппаратуры сохраняются в identity. Независимость более сложных
семейств определяет автор генератора: hash сам по себе не доказывает отсутствие
статистической утечки через общие наблюдения или орбиты.

## Хранение и масштаб

Исходная задача и её статический graph сохраняются один раз. Episode содержит
ссылки на задачу и plan, последовательность teacher actions, компактные состояния
и packed bit masks. Prefix index хранит только `(episode_id, step_index, split)`.
Полная телеметрия не размножается для каждого prefix. JSONL indices пишутся
потоком, ranking pairs группируются SQLite во временном каталоге run.

Artifacts находятся в `objects/sha256`, пути относительны проекту. Hash и размер
проверяются при чтении; экспорт переносит их вместе с проектом. Нормировка
mean/std/min/max рассчитывается только по train. Статический graph участвует
в ней один раз на instance, независимо от числа запусков учителя.

Для каждого SOAP результата сохраняются hashes output files, exact upstream
commit, build receipt, версия адаптера, input/plan hashes и seed. Сырые файлы
копируются в immutable project artifacts для test/OOD, неудачных rollout и
диагностической подвыборки `seed % diagnostic_every == 0`, если период больше
нуля. Остальные episodes сохраняют компактные summaries.

## Состав примеров (§7)

Планы получают из решений учителя и предложений policy; равномерной выборки
всех возможных расписаний нет. Текущий состав `informed sampling`:

| Источник | Действующая граница |
| --- | --- |
| GDS и stochastic restarts | `solve_teacher` сохраняет каждый restart с отдельным seed; другой прибор выбирает учителя своим training-адаптером |
| Локальные изменения | `perturb_plans` поддерживает move/drop/swap, сохраняет locked/past и повторяет внешний checker; исходные и отрицательные планы остаются в наборе |
| Текущая policy | `collect_model_plans` сохраняет отличающиеся предложения после A→B→C, с hash модели и результатом checker |
| Расхождение с учителем | Сравниваются общие поля действий, включая режим, ресурсы и предметные параметры; подробности ниже |
| Высокая неопределённость | Отбор по заданным порогам дисперсии общего head минимум двух checkpoints; без ensemble значение неизвестно |
| Граничные случаи | Явный порог запаса до границы временного окна; не универсальный запас всех физических ограничений |
| Неисправные/деградированные конфигурации | Задаются входными templates/families и выбранным L3; метки происходят из его результатов, а не из имени family |

**§7 реализован не полностью.** Нет `insert`, непрерывных возмущений вокруг
хорошего решения и `RANDOMIZED_GREEDY`. Нынешние perturbations применяются ко
всем teacher plans с изменяемыми действиями, без отдельного отбора «хороших».
`families[].parameters` варьирует аргументы фабрики и входную конфигурацию
по явным целочисленным/вещественным диапазонам; это другой механизм,
он не заменяет непрерывный поиск около решения.
Пороги качества исходного плана и физические bounds нельзя вывести из одного
универсального score: они должны происходить из выбранных метрик и моделей.

## Соответствие стадий (§8)

Логические шаги vision выполняются существующими операциями:

| Шаги vision | Операция и результат |
| --- | --- |
| GenerateScenarioInstances | `generate_training_instances`: instance, graph и CAS index |
| SolveTeacher → SaveTeacherPlans | `solve_teacher`: планы всех restarts, их версии и checkpoints |
| CheapFeasibilityAndFeatureExtraction | Внешний checker учителя/perturbations; статический graph хранится с instance, prefix features формируются при сборке episode |
| SelectPlansForExpensiveSimulation | `select_simulation_batch`: явные квоты; при aggregation — критерии `collect_model_plans` |
| ValidateSOAPInput → RunSOAP → ParseSOAPOutcome | `simulate_training`: preflight выбранного SOAP template, L3 через адаптер и сохранение результата; для другого twin действует его контракт |
| RunL4IfConfigured | `run_science_generator`: выбранный L4 читает сохранённый L3, отсутствие обоих L4 engines оставляет `science=null` |
| BuildEpisodeRecords → DerivePrefixIndex → BuildPairwiseRankingRecords → WriteDatasetManifest | `build_dataset`: episodes, ссылки на prefixes, сравнимые Pareto pairs и итоговый manifest |

Дополнительная стадия `perturb_plans` находится после teacher и до отбора.
Расширение через `dataset_aggregation` описано ниже: операция получает уже
зарегистрированные модели, создаёт delta и новую версию набора. `train` и
benchmark и регистрация следующей модели выполняются отдельными операциями; сборка
датасета сама не запускает обучение.

Короткая проверка проходит публичные `dataset` и `dataset_aggregation` на
четырёх готовых шаблонах по два действия и одном новом train-шаблоне.
Настоящие checker, CAS, episode/prefix/ranking builders и объединение manifest
сохраняют holdout-ссылки и отрицательные исходы. Учитель, model proposals и
L3/L4 возвращают заданные данные; веса не загружаются, приборы не моделируются.
Это проверка соединения стадий, а не полный цикл обучения новой модели и
измерения её качества. Последний остаётся отдельной приёмкой §§8/28.

## Объём датасета и ресурсы (§22)

[Vision §22](../../sources/requirements/vision_training.md) задаёт инженерный ориентир
первой общей модели, а не размер уже полученного датасета:

| Категория | Ориентир |
| --- | ---: |
| Исходные задачи для GDS teacher | 200 000 |
| Оценённые полным симулятором планы учителя | 10 000 |
| Оценённые локальные изменения хороших планов | 5 000 |
| Оценённые hard/disagreement случаи | 5 000 |
| Дорогие исполнения при непересекающихся трёх квотах | 20 000 |

Размеры задаются явно в `generation.families[].instances` и
`generation.max_instances`. Это положительные целые числа; дроби, строки,
boolean, пропущенный seed и превышение общей квоты отклоняются до вызова
фабрики первой задачи и записи индекса. Фиксированного потолка 200 000 в коде
нет. Проверить арифметику существующей конфигурации без генерации можно так:

```python
from mission_planner.plugins.training.generation import generation_size

size = generation_size(source.config['generation'])  # source — ScenarioGeneratorConfig
print(size['instance_count'], size['family_counts'], size['split_counts'])
```

Функция обходит только описания семейств. Она не создаёт задачи, не вызывает
GDS/SOAP и не подтверждает физическую корректность templates. Полученный
`TrainingInstances.provenance.requested_size` сохраняет заданные числа, а
`instance_count` — количество опубликованных записей.

Число задач не равно числу plans/episodes. При `N` входах и `r` restarts
teacher сохраняет `N × r` результатов; `p` perturbations на план дают не
более `N × r × p` дополнительных записей. Планы без изменяемых действий
возмущений не создают. Отрицательные результаты остаются в наборе.
Текущий минимальный `teacher.restarts=2` означает 400 000 teacher plans на
200 000 входов ещё до perturbations.

Указанные в vision примерно 100 млн action labels — это `200 000 × 500`
для одного плана на задачу. При двух сохранённых планах средней длины 500
получается около 200 млн action labels; EOS добавляет ещё одну prefix-позицию
на episode. Это арифметика объёма при заданной средней длине, не измеренный
объём проекта. Prefix index содержит ссылки/номера шагов; полные входы,
графы и телеметрия не копируются столько раз.

`selection.max_rollouts` ограничивает выбранные номинальные планы, а не все
низкоуровневые вызовы. Квота `per_instance` применяется отдельно к каждому
generator; общей квоты недостаточно, чтобы автоматически получить состав
10 000/5 000/5 000. Для разных источников задаются отдельные batches и их
бюджеты, после чего датасеты объединяются с проверкой splits. Preflight,
физические callbacks teacher при `physical_checks=true`, robustness,
reference и repair могут дать дополнительные вызовы. Их фактические
счётчики и [паспорта](ROLLOUTS.md) нужно учитывать отдельно.

При условной одинаковой длительности одного исполнения 600 с последовательные
20 000 исполнений требуют 12 000 000 с, то есть около 139 суток. При 32
независимых workers идеальная оценка `ceil(20 000 / 32) × 600` даёт около
4,34 суток. Это расчёт по допущению из vision: длительность должна сохраняться
при выбранной параллельности, а простои, I/O и дополнительные вызовы здесь не
учтены. Производительность реального сервера этим не измерена и линейное
ускорение не обещается. Для собственного расчёта используйте сохранённые
измерения на целевом сервере при сопоставимом размере задач и числе workers.

`simulation.workers` и `science.workers` задаются в GUI/Python; ограниченная
очередь и отдельные каталоги SOAP описаны в [PARALLEL.md](PARALLEL.md).
CPU/RAM задаются бюджетом задания в родительском контейнере. Допуск числа
instances не гарантирует достаточную память или диск: при генерации хранятся
hashes уже встреченных задач, а рабочие массивы L3/L4 зависят от входа.
Локальная проверка использует только четыре числовых описания семейств,
готовые короткие записи и два подставных workers; больших датасетов и
нагрузочных замеров здесь нет.

## Планирование вычислительного бюджета (§39)

Для одной NVIDIA A100 40 GB и модели 40–80 млн параметров
[resource quick reference, §4](../../sources/articles/04_robot_planning_resource_quick_reference.pdf)
задаёт ориентиры: GDS pretraining — 1–3 GPU-суток; simulator value/outcome
fine-tuning — 0,5–1,5; ещё 2–3 эксперимента с архитектурой/loss — суммарно
2–4; полный исследовательский цикл — около 4–8 A100-суток.

Это исходные оценки планирования ресурсов, не измерения этого проекта и
не гарантированный срок. Их нельзя масштабировать на другое оборудование
только отношением объёма VRAM или числа CPU. Календарное время зависит также
от подготовки данных, длительности L3, параллельных workers, дискового I/O и
повторов. Для серверного расчёта задайте [квоты ресурсов](../../deployment/COMPUTE_BUDGETS.md)
и бюджеты стадий. GUI показывает фактический статус и progress задания;
из этих ориентиров он не назначает дату завершения.

## Архитектура и потери

Формулы, размеры, ограничения памяти и область коротких проверок описаны
в [NETWORK.md](NETWORK.md). Наличие метки и факт обучения конкретного выхода
различаются в [LABELS.md](LABELS.md).

Graph содержит goals, resource hubs и global node. Resource conflicts кодируются
рёбрами goal↔hub, а не полной clique целей. Attention считается по sparse edge
list. Для ребра `j→i` используется
`softmax_j(q_i·k_j/√d + b(edge_ji))`; это применение scaled dot-product attention
к заданному графу, а не утверждение о физическом законе.
[Исходная работа об attention](https://arxiv.org/abs/1706.03762).

Prefix decoder использует GRU, текущее известное состояние с флагами пропусков
и graph embedding. Он сначала выбирает группу целей, затем цель внутри группы.
Pointer указывает на входные goals, поэтому число действий может меняться.
[Pointer Networks](https://arxiv.org/abs/1506.03134).

Hard masks вычисляются внешним checker до softmax. Известные запреты дают
точную нулевую вероятность. Непроверенная динамика требует последующего L3;
нейросеть не объявляет её допустимой. Если teacher action запрещён маской,
его imitation loss отключается, а причина и отрицательная episode сохраняются.
Пустая маска не исправляется искусственным разрешением EOS.

Стандартная архитектура: hidden size 256, 6 attention layers, 8 heads,
feed-forward width 16384, около 53 млн параметров. CPU tutorial явно выбирает
исследовательский вариант 128/4/8/512. `max_parameters` проверяется на meta
device до выделения памяти весов; размер graph/decoder ограничен episode budget.

Стадии выполняются в следующем порядке:

1. `gds_imitation_pretrain`: сумма negative log-likelihood допустимых teacher
   actions сразу по всей последовательности. Опциональный continuous head
   учит mean/log-scale начала действия в долях горизонта по Gaussian NLL;
   его выходы пока не подключены к runtime proposals. Размещение и физическое
   уточнение времени выполняет внешний solver.
2. `simulator_value_training`: BCE структурной допустимости и успеха L3,
   MSE каждой доступной нормированной метрики. Отдельные L1/L2 heads получают
   вектор целей и ресурсов. Слагаемые суммируются с заданными `loss_weights.outcome` (default 1);
   внутри каждого BCE/MSE усредняются prefix positions. Пропуски исключаются
   по каждому head отдельно и не меняют вес остальных компонент.
3. `pairwise_ranking`: `softplus(-(V_better−V_worse))` с направлением конкретного
   objective, сумма по участвующим выходам L1/L2. Пара сохраняется, только если один plan Pareto-доминирует другой
   по всем выбранным измеренным objectives. Несравнимые планы не получают
   выдуманного общего reward. Если подходящих train/validation pairs нет,
   стадия завершается явной ошибкой `TRAINING_LABELS_EMPTY`.

[Порядок стадий и продолжение](STAGES.md) проверяются до выделения модели.
Checkpoint для результата выбирается по validation loss последней выполненной
стадии. Test/OOD данные в обучение и выбор checkpoint не входят. Выбор AdamW/SGD,
параметры optimizer, batch size, loss weights, gradient clipping, seeds и budgets
записаны в TrainingRun. Resume сохраняет
optimizer и RNG state; незаконченная эпоха повторяется от последней завершённой.
Файлы выбранных весов и resume подтверждаются одним атомарным `progress.json`;
перед чтением проверяются hashes. Resume загружается с `weights_only=True` и CPU mmap.
[Контракт PyTorch 2.8](https://docs.pytorch.org/docs/2.8/generated/torch.load.html).

При применении модели `ModelBundle` проверяет hash и размер CAS файла,
архитектуру на устройстве `meta`, затем отображает checkpoint через
`torch.load(mmap=True, weights_only=True)` и присваивает storage параметров
с `load_state_dict(assign=True)`. Это устраняет отдельную инициализированную
CPU модель и копирование полного набора загруженных весов. Такой порядок
загрузки описан в [рецепте PyTorch](https://docs.pytorch.org/tutorials/recipes/recipes/module_load_state_dict_tips.html).

Checkpoint должен быть записан штатным `torch.save` в ZIP формате, как делает
этот training workflow. Ключи, формы и типы тензоров должны соответствовать
архитектуре; ошибка возвращает `MODEL_STATE_INVALID`. Проверка конечности
весов выполняется по частям, без временной булевой матрицы размера большого
слоя. Чтение и проверка обращаются к страницам файла: mmap не означает нулевой
расход RAM, а модель и промежуточные tensor по-прежнему входят в бюджет задания.
Этот загрузчик относится к inference; [восстановление optimizer при обучении](STAGES.md)
использует отдельный согласованный checkpoint. Малый тест `tests/training/test_model_loading.py` проверяет равенство
выходов и общий storage параметров без обучения модели.

## Текущая проверка и границы

Текущий аудит использует короткие проверки [контракта модели и регистрации](MODEL_REGISTRY.md),
загрузки небольшого checkpoint и сохранённого evidence допуска L1/L2.
Обучение, генерация датасета и реальные сценарии локально не запускаются.

`tests/training/test_training_workflow_contract.py` проверяет порядок и параметры стадий,
сохранение/чтение JSON, journal replay, потоковый CAS в копии, остановку зависимых
шагов и очередь trainer. Вычислительные функции заменены малыми заранее заданными
результатами; эти проверки не подтверждают научную правильность labels.
`tests/training/test_training_evaluation_contract.py` отдельно проверяет L3→CAS→L4
на готовой телеметрии неизвестного прибора, включая перенос проекта, частичный
отказ и отмену. Номинальное исполнение L3 при отдельном вызове L4 не повторяется.

`tests/training/test_training_pipeline.py` содержит интеграционные проверки цепочки
GDS→twin→L4→dataset, split, стадий обучения, inference и aggregation;
их наличие не означает повторную приёмку этой цепочки на текущем коде.
Исследовательская и серверная приёмка учитываются отдельно в
[аудите](../../audit/REQUIREMENTS_AUDIT.md). Экспериментальный learned L1
использует preselection и отдельный [benchmark допуска L1](L1_BENCHMARK.md).
Полный цикл обучения на 40–80 млн параметров на научном датасете здесь не выполнялся.

## Применить модель к расписанию

Операция `propose(intent, model_entry=entry.name, configuration=...)` принимает:

```json
{
  "mode": "neural_guided_search",
  "beam_width": 8,
  "top_k": 4,
  "max_expansions": 256,
  "max_repairs": 2,
  "policy_weight": 0.5,
  "objective_preference": {"objective:sigma_ut1": 1.0},
  "ood_range_tolerance": 0.0
}
```

Здесь `sigma_ut1` — объявленная метрика антенного примера; для другого
прибора укажите собственные objectives и их единицы. Числа в примере задают
пользовательские предпочтения поиска, не являются результатом подбора.

| Режим | Порядок работы L2 |
| --- | --- |
| `teacher_assist` | Исходный solver сохраняет допустимый baseline P0. Подключаемый teacher создаёт структурные варианты с отдельными seeds. Value ранжирует P0 и варианты; лучшие варианты проходят внешний repair. При ошибке сети или неудачных repairs возвращается сохранённый P0 |
| `neural_proposal_gds_repair` | Pointer policy предлагает порядок действий с внешними hard masks. Предложение исправляет исходный solver. Ошибка сети или отсутствие допустимого исправления запускают baseline с исходными настройками/seed |
| `neural_guided_search` | Общий encoder, policy и value участвуют в beam search. На каждом шаге действует внешняя mask; завершённые предложения проходят repair. Ошибка сети или отсутствие допустимого результата запускают baseline |

Пример первого рекомендуемого режима эксплуатации из §3:

```json
{
  "mode": "teacher_assist",
  "teacher_restarts": 2,
  "max_repairs": 2,
  "objective_preference": {"objective:sigma_ut1": 1.0}
}
```

`teacher_restarts` — число **дополнительных** структурных вариантов (1–100),
с seeds `intent.seed + 1`, `+2` и далее. P0 рассчитывается один раз исходным
solver с исходным seed. Если P0 недопустим, результат остаётся недопустимым;
нейронное ранжирование не запускается. Если P0 лучший по value, повторный
repair не нужен. Полные планы вариантов обрабатываются по одному; сохраняются
только лучшие `max_repairs` вариантов, превосходящие P0 по заданному value.
Отмена задания и ошибка внешнего solver не маскируются
нейронным fallback.

Для двух режимов с value нужны измеренные обучающие labels выбранных heads
и `objective_preference`. Веса конечны и неотрицательны, хотя бы один положителен;
имена имеют вид `objective:<name>`, направления min/max берутся из сценария.
Единицы весов обратны единицам метрик, чтобы получить безразмерную сумму.
Для `neural_guided_search` также обязателен `policy_weight` строго между 0 и 1.
[Формула поиска и источник](NETWORK.md) отделены от фактических научных метрик.
Значения NaN/Inf и повреждённые выходы сети не допускаются к ранжированию.

`max_expansions` ограничивает число раскрытий, включая EOS; `beam_width`
ограничивает незавершённые ветви и отдельно сохранённые завершённые предложения.
Полный список всех раскрытых путей не хранится. `max_repairs` — максимум попыток
внешнего repair; после первого допустимого результата следующие не запускаются.
В диагностике доступны `solver_calls`, `structural_teacher_calls`, `repair_calls`,
`search.value_calls`, сведения о P0 и причина fallback. Счётчики не означают
число native вызовов: его публикует адаптер прибора.

`propose` возвращает **L2 ScheduleCandidate** с `final_validation_required=true`.
Финальную допустимость определяет общий `evaluate`: L2 → выбранный L3 → при
необходимости repair → L4. Неудачный L3 не даёт feasible PlanEvaluation, даже
если policy/value предсказывали успех. Для нового прибора solver, teacher,
features/masks и L3/L4 подключаются через [адаптер и plugins](INSTANCES.md),
без дополнительных операций MSB и сценарного кода в общем workflow.

Тот же engine выбирается через `scenario.profile.scheduler = "learned"` и
`scenario.config.learned_scheduler = {"model_entry": "...", "search": {...}}`.
Возврат к `scheduler = "gds"` отключает learned L2 без изменения L3/L4.
L1 переключается независимо: `outer = "nsga"`. [Инструкция GUI/Python и
границы действия](ADMISSION.md#отключить-learned-l1-или-l2).
Experimental модели разрешены только в sandbox и специальном benchmark.

OOD проверяет schema/domain version, список сценариев, новые action/resource
types, неизвестные constraints, размеры графа по validation и выход node/edge
features за train ranges. Для признаков допуск выражен в train standard
deviations и явно записывается в запросе. Размеры сравниваются с точными
включительными границами для своего сценария, без этого допуска.
[Происхождение диапазонов и причины отказа](INFERENCE.md#размер-графа-и-validation).

Размер графа проверяется до выделения массивов признаков. При раннем отказе
`score=null`, `features_checked=false`; неизвестный диапазон старого артефакта
также вызывает fallback. Неконечные features и неправильная форма массивов
отклоняются, их расстояние не определено. При OOD используется подключённый
baseline, а причина попадает в `diagnostics.learned`. Неизвестный type не
преобразуется молча в допустимый embedding. Пустая маска, исчерпанный search
budget и отсутствие успешного repair также дают явный fallback.

Проверки границ не являются вероятностью физического отказа или гарантией
отсутствия всех видов OOD. Полный §37 пока не реализован: ensemble uncertainty
и обнаружение необычных patterns valid-action masks остаются открытыми;
произвольные пороги или заменяющие их эвристики не добавлены.

Python/MSB поддерживает `propose(intent, model_entry=..., configuration=...)`
и публичный JSON §35 через `propose(intent, request=...)`.
[Протокол запроса L2](INFERENCE.md) описывает схемы, prefix, текущее состояние,
маску и fallback; прямой JSON→JSON вход — `infer_request`.
[Протокол L1](OUTER_INFERENCE.md) `outer-planner-inference-1.0` (§36)
принимает pool кандидатов и сохранённый Pareto archive, возвращая отобранные
решения с непроверенными прогнозами. Оба формата используют ту же операцию `propose`.

## Benchmark и допуск

`benchmark(entry, dataset=dataset.name, configuration=...)` использует только
`test`/`ood_test` того dataset manifest, на котором обучалась модель. Набор
фиксируется до обучения; test нельзя заменить train-эпизодами. Конфигурация:

| Поле | Смысл |
|---|---|
| `confidence` | Совместный уровень доверия; Bonferroni по проверяемым метрикам |
| `minimum_test_families` | Минимум независимых test families для допуска |
| `minimum_structural_feasible_fraction` | Обязательный порог L2 в (0,1]: доля FEASIBLE после repair среди всех test попыток. Без значения по умолчанию; это наблюдаемая доля, не доверительная граница |
| `max_instances`, `split_limits` | Общий бюджет и отдельные квоты test/OOD |
| `max_ranking_pairs` | Предел проверяемых пар с реальными L3/L4 labels |
| `maximum_failure_increase` | Допустимая верхняя граница вероятности нового отказа в семействе |
| `minimum_cost_reduction` | Минимальная нижняя граница относительного сокращения времени |
| `minimum_ranking_gain` | Требуемое превышение ranking accuracy над 0.5 |
| `objective_absolute_tolerance` | Допуск ухудшения каждой метрики в её физических единицах |
| `ranking_preference` | Явные веса objectives для проверки value ranking |
| `inference` | Полная конфигурация проверяемого learned search |
| `diagnostics` | Квоты measured episodes и bins калибровки; [полный отчёт](BENCHMARK_REPORT.md) |
| `previous_model_entry` | Прежняя PRODUCTION запись, если подходящих моделей несколько |

Baseline и learned получают одинаковые instances/seeds. Порядок запуска
чередуется по seed, а загрузка модели измеряется отдельно. Время сравниваемого
расчёта включает fallback, GDS repair, финальный L3 и L4. Сохраняются
feasibility/physical success rates, p50/p95 времени и фактическое число native
calls, включая prefix replay. Заявление об ускорении относится к прогретой
модели; cold loading опубликован отдельно.

Spearman, Brier/reliability bins, ресурсы и запасы L3, качество по размеру
задачи и сравнение с предыдущей production моделью описаны в
[BENCHMARK_REPORT.md](BENCHMARK_REPORT.md). Полные планы L2 сохраняются как
`plan_ref`; отчёт не собирает все расписания и телеметрию в RAM. Фактическое
число GDS restarts измеряется в C++ и суммируется для всех поисков метода.

Objectives сравниваются попарно с учётом их min/max направления. Restarts и
instances одного family сначала усредняются; confidence interval строится по
независимым family means как `mean ± t*s/sqrt(n)`. Применимость Student interval
требует обоснованного дизайна независимых семейств и распределения их средних;
автоматическое разбиение по именам этого не доказывает.
[NIST: paired comparisons](https://www.itl.nist.gov/div898/handbook/eda/section3/eda353.htm).

Для новых отказов используется точный Clopper–Pearson interval: даже если
отказов не наблюдалось, верхняя граница их вероятности остаётся положительной.
Событие — хотя бы один новый physical failure в семье, где соответствующий
baseline был успешен. Оно даёт консервативное ограничение, а не нулевой риск.
[SciPy: exact binomial intervals](https://docs.scipy.org/doc/scipy-1.16.2/reference/generated/scipy.stats.binomtest.html).

`promote_model(entry, state="VALIDATED", benchmark=benchmark.name)` проверяет
hash весов/dataset, сохранённые evidence, текущие версии кода/зависимостей и все
gates. Затем отдельной операцией можно создать версию `PRODUCTION`.
HTTP-доступ к promotion имеет только администратор. Завершение обучения или
benchmark само по себе статус не повышает. `RETIRED`/`REJECTED` не участвуют
в inference. После изменения кода или зависимости устаревший production
benchmark вызывает fallback и требует повторной проверки.

Все семь [критериев готовности §49](ADMISSION.md#критерии-готовности-49)
и [рабочий контур §51](ADMISSION.md#контур-исполнения-51) разобраны отдельно.
Инженерный сценарий может выполнять L2/L3 без L4; научные цели требуют
полную пару observation/science. Бюджет повторного repair и отказы конфигурации
проверяются до планирования.

Телеметрический признак угловой скорости КА получается из `H = I omega`: поля
SOAP `ang_x/y/z` делятся на заданные диагональные моменты инерции. Это перевод
реальной телеметрии, а не нейросетевая оценка динамики. Максимальный момент
маховика берётся только из `rw_1`, `rw_2`, …; суммарные `rw_x/y/z` не смешиваются
с индивидуальными пределами.
[MIT: inertia tensor](https://ocw.mit.edu/courses/16-07-dynamics-fall-2009/resources/mit16_07f09_lec26/).

Дополнительно выполнена настоящая короткая spacecraft dataset pipeline: четыре
SOAP rollout в двух worker threads, все четыре успешно завершены, для каждого
сохранены семь hashes выходных файлов и 45 доступных компонент метрик. Локальный
паспорт: `data/projects/training-native-cert/runs/short-native/certification-summary.json`.
Это проверка параллельного адаптера и dataset contracts, не научная приёмка миссии.

## Расширение датасета

Создайте новые `TrainingInstances` только с `split="train"`. Операция
`dataset_aggregation` принимает исходный dataset, имя новых instances, список
model registry entries после A→B→C, конфигурацию отбора и настройки L3/L4.
Незавершённый supervised префикс не допускается к aggregation. Внутри выполняется
MSB pipeline `collect_model_plans → simulate_training → run_science_generator
→ build_dataset → merge_datasets`.

Для каждого instance сохраняются структурный план выбранного [учителя](TEACHERS.md)
(штатно GDS) и отличающиеся raw proposals текущей policy.

### Active learning (§30)

`collect_model_plans` и `dataset_aggregation` принимают в `models` также
имена/объекты завершённых TrainingRun. Проверка артефактов та же, что перед
benchmark, но запись реестра не создаётся. Поэтому дообучение кандидатов не
зависит от предварительного прохождения критериев приёмки.

Вектор `ensemble_variance` — выборочная дисперсия
предсказаний разных model checkpoints, с `ddof=1`, отдельно для каждой метрики
в квадрате её исходных единиц:

\[
\bar V_j=\frac{1}{K}\sum_{k=1}^{K}V_{kj},\qquad
s_j^2=\frac{1}{K-1}\sum_{k=1}^{K}(V_{kj}-\bar V_j)^2.
\]

Это оценка разброса ансамбля, а не подтверждённая погрешность науки. При одной
модели, OOD хотя бы одной модели или отсутствии сравнимых heads вектор равен
`null`; это не нулевая неопределённость. Сравнимость требует обучения head у всех
моделей и одинакового полного `label_source`, включая единицу, определение,
producer и fidelity. Разные нормировки допустимы: inference уже вернул прогнозы
в исходных единицах. Автоматического преобразования единиц между моделями нет.
Паспорт сохраняется в `variance_sources`, причины исключения общих heads —
в `variance_excluded`. Критерий `high_uncertainty` требует минимум две разные
обученные модели и непустые `variance_thresholds` по сравнимым heads. Срабатывание
строгое: `variance > threshold`; неконечная дисперсия отклоняется.

Критерии §30 и действующая граница:

| Критерий | Реализация |
| --- | --- |
| High uncertainty | `high_uncertainty`, отдельный порог каждой величины; компоненты разных единиц не складываются |
| Learned vs GDS | `disagreement`: точное отличие от подключённого учителя, штатно GDS |
| Несколько learned models | `model_disagreement`: хотя бы одна, но не все доступные модели предложили этот план |
| Границы feasibility | `window_boundary` для времени; `physical_boundary` для обученных физических heads с явно заданными единицами и границами. Конечное состояние не заменяет экстремум траектории |
| Потенциальное улучшение Pareto front | `pareto_improvement`: средний HVI прогнозов относительно успешных измеренных train episodes той же задачи; явные масштабы, reference point и порог |
| OOD | `ood`: хотя бы одна модель отклонила graph по своей действующей OOD-проверке; её proposals/value не вызываются |
| Прошлое расхождение surrogate и SOAP | `prediction_error`: сохранённый value-прогноз и L3/L4 label того же плана; явные пороги и scope=instance/family. Источник SOAP определяется выбранным исполнителем, отдельный заменяющий SOAP surrogate не установлен |

Форматы новых критериев, формулы, первичные источники, работа с измеренным
архивом и ограничения памяти: [отбор дорогих расчётов](ACTIVE_LEARNING.md).

`proposal_models` сохраняет hashes всех моделей, предложивших план, в том числе
при совпадении с учителем и после удаления дубликатов. `eligible_models` — модели,
которые действительно участвовали в декодировании этого instance. Межмодельное
сравнение доступно при наличии хотя бы двух таких моделей; иначе
`model_disagreement_available=false`, критерий не выбирает план. OOD-модель не
считается голосом против. Это сравнение конечных предложений, не математическое
сравнение распределений policy; разброс value учитывается отдельным критерием.

Для
`disagreement` и удаления дубликатов сравниваются `goal_id`, `kind`, `target_id`,
`start_s`, `duration_s`, `resources`, `parameters`, `locked`, `block_id` каждого
действия. Поэтому изменение физического параметра или режима сохраняется,
даже если порядок и времена прежние. Служебное имя записи и provenance
решением не считаются. Это точное сравнение содержимого; физическая
эквивалентность разных параметризаций автоматически не устанавливается.
Порядок
`selection_priority` задаёт явный приоритет расходования бюджета, а не новый
физический показатель качества. В пределах бюджета `max_rollouts` семейства
получают по одному кандидату по очереди; внутри семьи применяется выбранный
порядок. Структурно недопустимые планы сохраняются как дешёвые отрицательные
примеры и не занимают SOAP budget.

Бюджеты и seed требуют целых чисел, не boolean или округляемых дробей; неверные
настройки и несравнимые выбранные heads отклоняются до загрузки весов и учителя.
`max_rollouts=0` сохраняет кандидатов без дорогой оценки. Эта квота относится к
выбранным планам, а не ко всем вложенным native вызовам, см.
[объём и ресурсы](#объем-датасета-и-ресурсы-22). Выбранные ID и очередь отбора
хранятся в SQLite, с потоковой публикацией итогового индекса; в памяти остаются
модели, один instance и ограниченные `max_proposals_per_model` предложения.
Это устройство хранения не является замером памяти большого расчёта.

`tests/training/test_training_active_learning.py` проверяет заданные прогнозы 1 и 3 s
(выборочная дисперсия 2 s²), несовпадающие паспорта, OOD, точные предложения,
порог окна, повторяемость, квоту и чередование двух семейств на трёх готовых
входах. Обучение, реальные scientific/native вычисления и нагрузка не запускаются.

Отбор по ошибкам собственной policy соответствует идее dataset aggregation;
программа использует описанный в проекте supervised вариант, без заявления о
реализации всех теоретических предпосылок DAgger.
[Исходная работа](https://arxiv.org/abs/1011.0686).

Пример параметров для одной модели:

```json
{
  "max_ensemble_parameters": 80000000,
  "max_instances": 100,
  "max_proposals_per_model": 4,
  "max_rollouts": 20,
  "seed": 42,
  "selection_priority": ["ood", "disagreement", "window_boundary"],
  "window_boundary_s": 5.0,
  "search": {"mode": "neural_guided_search", "max_expansions": 256,
             "beam_width": 8, "top_k": 4, "policy_weight": 0.5,
             "objective_preference": {"objective:sigma_ut1": 1.0}}
}
```

Перед collection проверяются имена held-out families и hashes физических задач
без служебных seeds и параметров поиска. Identity пересчитывается из immutable
intent, а не принимается из ранее сохранённого поля с устаревшей версией hash.
Автоматическое отождествление произвольно переименованных source/goal ID не
выполняется; их общее происхождение обязан отражать family_id генератора.
После оценки delta dataset объединяется с исходным без
пересчёта и изменения validation/test/OOD episodes. Нормировки train объединяются
по сохранённым числу samples, средним и дисперсиям; новые типы/heads расширяют
явный vocabulary/contract следующей модели. Совпадающие имена objectives обязаны
иметь одинаковые определения и единицы. Затем новая версия датасета снова
передаётся операции `train`; обучение новой модели начинается с заданного seed.

## Learned L1

Установите `scenario.profile.outer="learned"` и задайте:

```json
{
  "learned_outer": {
    "model_entry": "имя-записи-model-registry",
    "offspring_multiplier": 2,
    "exploration_fraction": 0.25,
    "ood_range_tolerance": 0.0
  }
}
```

Поддержаны decision variables `preferred_start` и `duration`. NSGA/GA из pymoo
создаёт расширенный pool offspring. Структурный учитель строит план, а отдельный
`l1_values` head предсказывает вектор objectives. Для штатных сценариев учитель —
GDS, для другого прибора его выбирает учебный адаптер. Nondominated sorting и crowding
distance pymoo выбирают часть кандидатов, остальная доля отводится воспроизводимой
случайной exploration. Только выбранные кандидаты проходят настоящий L2–L4;
только эти реальные objective values возвращаются в `algorithm.tell` и Pareto
archive. Отклонённый prediction не превращается в выдуманную science penalty.

До загрузки весов проверяются `offspring_multiplier` (целое от 1 до 32),
`exploration_fraction` (конечное число от 0 до 1) и необязательный
`ood_range_tolerance` (конечное неотрицательное число, по умолчанию 0).
Boolean, строки и дробный размер pool вызывают `INFERENCE_CONFIG_INVALID`.
Общие `generations` и `population` должны быть целыми, не меньше 1 и 4;
ошибка `OPTIMIZER_CONFIG` возникает до создания каталога и популяции.
Если проверка допуска L1 предписывает fallback, неиспользуемые параметры
learned не препятствуют переходу к baseline. В sandbox с экспериментальной
моделью параметры проверяются до весов так же.

При `exploration_fraction=1` отбор полностью случайный и воспроизводится
по seed; `offspring_multiplier=1` оставляет исходный pool без preselection.
Эти явно заданные режимы допустимы в runtime, но не доказывают learned выигрыш:
benchmark требует множитель не меньше 2 и exploration строго меньше 1.
Обе границы используют одну проверку конфигурации.

Checkpoint хранит исходный pool, выбранные индексы, predictions, repaired
decisions и реальные оценки. Resume восстанавливает ask/tell без повторного
screening или science calls для сохранённых поколений; новые поколения
вычисляются в оставшемся бюджете.

Ошибка загрузки/исполнения модели, неполный или неконечный прогноз и OOD
дают явный `learned_fallback`. Если ошибка или OOD возникли при отборе
offspring, learned отбор отключается до конца поиска. Текущее поколение
берёт первые `population` кандидатов в исходном порядке генератора;
следующие поколения используют обычный размер offspring. Все они проходят
тот же L2–L4 evaluator. Уже оценённые планы и cache сохраняются, повторный
поиск с нулевого поколения не запускается. Это продолжение текущего поиска;
его траектория не обязана совпадать с отдельным запуском classical от начала.

Причина отключения сохраняется как `selector_fallback` в checkpoint и
`result.json`; resume повторяет изменение размера offspring в том же месте.
Сбойный раунд не увеличивает `screening_rounds`, поэтому один лишь fallback
не доказывает использование learned planner для benchmark. Ошибки solver,
физического модуля и отмена задания передаются вызывающему коду. Ссылка на
непригодные веса и traceback ошибки освобождаются до продолжения baseline.
Совпадение входов/версий по-прежнему обязательно для resume: изменённый
контракт не принимается за прежний checkpoint.

`test_training_outer_fallback.py` проверяет этот переход, бюджеты, истинный
archive и resume на заданных ask/tell, прогнозах и готовых оценках неизвестного
прибора. Это программная проверка, без реального поиска, обучения или физики.

Рабочий L1 требует отдельного подтверждения роли `l1` и совпадения параметров
поиска/определений objectives. При отсутствии подтверждения, неподдерживаемых
decision features, режиме extrema или OOD применяется обычный L1. Переход
L2-модели в production не подтверждает L1. Конфигурация сравнения, gate criteria
и ограничения готовности: [L1_BENCHMARK.md](L1_BENCHMARK.md).

### Учебные данные L1 (§29)

Реализован первый допустимый вариант §29 — `value/ranking`. Отдельный
`l1_values` обучается на измеренных outcome labels и Pareto ranking pairs
обычных episodes: стадия B использует BCE/MSE, стадия C — покоординатный
ranking с объявленными min/max направлениями. Эти heads имеют отдельные
параметры от L2, хотя graph encoder общий. Прогноз после обратной нормировки
используется только при отборе offspring. Реальное качество обучения требует
отдельного [допуска](ADMISSION.md#критерии-готовности-49).

Полный `Training sample L1` из §29 пока не выпускается и не принимается
обучающим pipeline. Ни отдельная голова, ни checkpoint оптимизатора не
заменяют этот контракт:

| Поле sample | Что хранится сейчас и чего не хватает |
| --- | --- |
| `instance_id` | Обычный episode связан с immutable instance; отдельная L1 запись с этой связью отсутствует |
| `parent_decision_vector` | Родительское происхождение offspring в общем ask/tell checkpoint не сохраняется. Родитель не восстанавливается догадкой по близости векторов |
| `population_context` | Checkpoint хранит запрошенный pool, а не отдельный снимок родительской population и Pareto context для sample |
| `proposed_delta` | Отдельное изменение относительно определённого родителя не записывается |
| `child_decision_vector` | В checkpoint есть `requested` и `repaired` в порядке `variables`; именованного поля L1 sample нет |
| `l2_feasible` | Статус L2 есть в сохранённом `PlanEvaluation.schedule.status`; итоговый `PlanEvaluation.feasible` включает последующие проверки и не равен этой метке |
| `repaired_schedule_id` | Cache хранит весь исправленный schedule, результат ссылается на его имя и `cache_key`; отдельной ссылки в L1 sample нет |
| `objective_vector` | Cache и Pareto result содержат реальные objectives с единицами; прогнозы хранятся отдельно в screening |
| `dominance_relation` | Builder ranking pairs сравнивает планы одного instance; отношение parent/child как поле L1 sample не формируется |
| `hypervolume_delta` | Benchmark измеряет HV фронта с явной reference point. Это не вклад отдельного offspring, и он не переносится в sample |
| `evaluation_cost` | Benchmark хранит время и вызовы на задачу/метод; стоимость отдельной parent/child записи не собирается |

Вспомогательный `l1_proposal` сети выдаёт распределение времени старта; runtime
не использует его как `DeltaDecisionVector`. Мутации и скрещивание остаются
классическому оптимизатору. Требование §29 остаётся частичным до внедрения
полной учебной записи с фактическим происхождением и её потребителя.

`test_training_outer_ranking.py` проверяет mixed min/max отбор на восьми
заданных offspring, крайние точки trade-off front, воспроизводимую exploration,
истинные значения в `tell`/archive и отказ по бюджету до загрузки весов.
`test_training_network_contract.py` проверяет независимые L1/L2 heads на малых
tensors, `test_training_loss_contract.py` — арифметику outcome/ranking losses
без optimizer и обучения. Возобновление и fallback проверяются отдельно в
`test_training_outer_fallback.py`.

## Квоты источников и закрепление версий

`config.selection.sampling_mix` ограничивает состав episodes и выбор L3
отдельно для каждого источника. `config.generation.version_policy`
задаёт запись происхождения либо строгие pins adapter/engines;
политика наследуется последующими учебными стадиями. При pinned новая
версия не принимается автоматически и несовпадение запрещает cache hit.
Формат, сохранение через GUI и точные границы — в
[настройках учебного эксперимента](CONFIGURATION.md).

