# Python API: от задачи наблюдений к результату

В простом расчёте исследователь задаёт наблюдения и получает расписание.
Для физического вывода этого недостаточно: нужно проверить, что прибор
исполнил действия, определить пригодные измерения и решить задачу
оценивания. `MissionPlanner` связывает эти стадии, сохраняя их отдельные
входы и результаты.

Основные объекты не являются взаимозаменяемыми. `ExperimentIntent` —
постановка задачи, `ScheduleCandidate` — размещение действий,
`TwinRunResult` — исполнение, `SyntheticDataset` — измерения,
`ScienceEvaluation` — научный результат. `PlanEvaluation` объединяет
результаты оценивания одного варианта.

Вызов из блокнота выполняется в текущем процессе Python. Браузер и
сценарная команда CLI передают те же операции вычислительной очереди.
Это позволяет использовать общий расчётный код, но не означает, что
произвольный вызов в блокноте автоматически стал заданием очереди.

## `MissionPlanner(project, ...)` — общая точка входа

Обязательный аргумент — `MissionProject`, содержащий объекты опыта.
В обычном случае модели выбираются из установленного набора по профилю
сценария. Дополнительные параметры нужны для сохранения, расширения
состава моделей и управления вычислением:

| Параметр конструктора | Назначение |
| --- | --- |
| `project` | Проект, в который добавлены входы и куда будут помещаться результаты |
| `run_directory` | Каталог текущего расчёта; требуется внешнему поиску |
| `journal_path` | Необязательный файл журнала обращений |
| `artifact_store` | Хранилище крупных данных, используемое операциями |
| `payload_threshold_bytes` | Порог вынесения данных; сам по себе не является общим пределом памяти |
| `registry`, `plugins` | Явно подключаемые реализации и расширения |
| `control`, `progress` | Управление выполнением и получение сообщений о ходе расчёта |

Ниже используются небольшие синтетические задачи антенной сети.
Они не требуют SOAP и не включают научный генератор по умолчанию.
Так можно сначала освоить работу с объектами, не смешивая её с подготовкой
полной модели задержек.

## `evaluate(intent, repair_limit=3)` — оценить один вариант

Операция строит расписание, рассчитывает исполнение и при необходимости
передаёт нарушения обратно планировщику. `repair_limit` ограничивает число
повторных исправлений; допустимы целые значения от 0 до 100.
После успешного исполнения запускается L4, если он явно выбран.

Схема расчёта имеет вид

$$
\text{задача}\longrightarrow\text{расписание}
\longrightarrow\text{исполнение}
\longrightarrow\text{измерения}\longrightarrow\text{оценка параметров}.
$$

Первые три стадии применимы и без научного генератора. Для включения L4
нужны одновременно `profile.observation` и `profile.science`; половина
такого профиля вызывает `SCIENCE_PROFILE_INCOMPLETE`.

<!-- example: runnable evaluate_antenna -->
```python
from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import MissionProject
from mission_planner.scenarios.antenna.antennaarray import demo_intent

intent = demo_intent(seed=42, scan_count=1)
project = MissionProject(name='notebook-evaluation')
project.add_item(intent)
planner = MissionPlanner(project)

result = planner.evaluate(intent)
assert result.feasible
assert result.twin.success
assert result.science is None
print(result.objectives)
```

Возвращается `PlanEvaluation`. В нём доступны:

- `schedule` — найденные действия, статус и нарушения;
- `twin` — исполнение, если до него удалось дойти;
- `science` — результат L4 либо `None`;
- `objectives` и `objective_units` — выбранные критерии и единицы;
- `feasible` — допустимость полученного варианта в выполненной цепочке.

Неудача L2 или L3 сохраняется как недопустимая оценка. Она не превращается
в хороший научный результат с нулевой ошибкой. Если L4 включён, его ранг,
модель шума и смысл показателей нужно читать отдельно: один общий признак
успеха не объясняет научную идентифицируемость задачи.

## `schedule(intent)` — построить расписание

Вход — `ExperimentIntent`; результат — `ScheduleCandidate`.
Операция использует выбранный в профиле L2 и сохраняет как успешную,
так и неудачную попытку. Для действий аппарата проверки переходов
могут вызывать физическую модель уже на этой стадии.

У каждого действия есть `start_s`, `duration_s`, `target_id`, `resources`
и параметры исполнения. Время отсчитывается от эпохи сценария.
Читать список действий как утверждённый план следует после проверки статуса.

## `check(plan, inputs=None)` — повторно проверить текущую версию

После изменения расписания прежняя проверка уже не относится к новым
действиям. `check` вызывает проверяющую часть выбранного L2 с соответствующим
двойником. Возвращается новая сохранённая версия расписания с актуальными
нарушениями. Параметр `revalidate_block_configuration=True` запрашивает
повторную проверку конфигурации вложенных блоков, когда это требуется.

## `simulate(plan, seed=..., inputs=None)` — рассчитать исполнение

Операция принимает только проверенную текущую версию плана. Она возвращает
`TwinRunResult`: выполненные действия, телеметрию, конечное состояние и
обратную связь. Зерно передаётся явно либо берётся из сценария.

Если физической модели нужны данные другого расчёта, передайте `inputs` —
словарь из имени её входа в имя сохранённого объекта проекта. Этот параметр
поддерживают `check` и `simulate`:

```python
checked = planner.check(plan, inputs={'spacecraft-track': 'saved-trajectory'})
execution = planner.simulate(checked)
```

При проверке входы материализуются и фиксируется их содержимое. `simulate`
использует те же ссылки автоматически. Если данные изменились, нужна новая
проверка; прежнее свидетельство не переносится на другую траекторию.
Модель должна явно поддерживать дополнительные входы. Они не меняют реестр
моделей и не должны изменяться при вычислении. В результате ссылки находятся
в `provenance['runtime_inputs']`. Пример применения —
[сопровождение аппарата](../../tutorials/antenna/14_spacecraft_tracking.py).
Для SOAP имена дополнительных входов совпадают с ID наземных станций,
а значения указывают на сохранённые допуски потока. Пример связывает
[сопровождение и бортовую очередь](../../tutorials/spacecraft/13_receiver_admission.py);
область физической применимости объяснена в
[руководстве накопителей](../L3_simulator/spacecraft/storage.md).

Эти стадии можно вызывать раздельно, если нужно исследовать промежуточный
результат или отдельно повторить физическое исполнение.

<!-- example: runnable separate_planning_and_execution -->
```python
from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import MissionProject
from mission_planner.scenarios.antenna.antennaarray import demo_intent

intent = demo_intent(scan_count=1)
project = MissionProject(name='separate-stages')
project.add_item(intent)
planner = MissionPlanner(project)

plan = planner.schedule(intent)
assert plan.status == 'FEASIBLE'
checked = planner.check(plan)
execution = planner.simulate(checked, seed=42)
assert execution.success
print([(a.target_id, a.start_s, a.duration_s) for a in checked.actions])
```

## `edit(plan, changes=...)` — изменить действия

`changes` — список словарей с `action_id` и `patch`. Идентификатором служит
`action.name`, а `patch` содержит изменяемые поля. Операция создаёт черновую
версию и снимает прежнее подтверждение допустимости. Исходный план
не заменяется изменёнными данными.

<!-- example: runnable edit_and_recheck -->
```python
from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import MissionProject
from mission_planner.scenarios.antenna.antennaarray import demo_intent

intent = demo_intent(scan_count=1)
project = MissionProject(name='editing-example')
project.add_item(intent)
planner = MissionPlanner(project)
plan = planner.schedule(intent)

draft = planner.edit(plan, changes=[{
    'action_id': plan.actions[0].name,
    'patch': {'start_s': intent.scenario.horizon_s + 1.0},
}])
assert draft.status == 'DRAFT'
checked = planner.check(draft)
assert checked.status == 'INFEASIBLE'
print([violation.code for violation in checked.violations])
```

Здесь действие намеренно вынесено за горизонт. Пример показывает разницу
между сохранением правки и подтверждением физически допустимого плана.
Защищённые действия и внутренности фиксированных блоков имеют отдельные
ограничения редактирования.

## `repair(plan, ...)` — найти исправленную версию

Обратную связь можно передать словарём `DynamicConstraintFeedback` в
аргументе `feedback`. Если она не задана, операция использует сохранённую
обратную связь текущей версии либо её нарушения.

Для локального исправления задаются `window_s=[start, end]` и при
необходимости `goal_ids`. Выбор целей без временного окна отклоняется.
Отдельный `quantum_s` поддерживается только тем L2, который объявляет
возможность менять шаг локального окна. Результат снова нужно читать
по статусу: название операции не гарантирует существования исправления.

## `synthesize(execution, seed=...)` и `infer(dataset)` — научные стадии

Первая операция передаёт фактическое исполнение генератору выбранного
научного профиля и возвращает `SyntheticDataset`. Частичный отказ исполнения
не обязательно запрещает анализ той части данных, которая действительно
получена и пригодна. Вторая операция возвращает `ScienceEvaluation`.

Выбор формулы, модели источника, ковариации и оценённых параметров принадлежит
научному модулю, а не общей операции. Поэтому самостоятельные примеры этих
вызовов приведены вместе с их физическими входами:
[радиометрия](../L4_science/spacecraft/radiometry.md),
[наземная РСДБ](../L4_science/astrometry/eop.md),
[космическая РСДБ](../L4_science/spacecraft/interferometry.md).

## `pipeline(definition)` — связать операции по их результатам

В определении каждой стадии указывается `operation` и вход `obj`.
Ссылка `@имя` означает результат другой стадии. Такой вызов позволяет
задать зависимость вычислений без ручного переноса промежуточных объектов.
`run.output` содержит выход связанной последовательности.

<!-- example: runnable operation_chain -->
```python
from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import MissionProject
from mission_planner.scenarios.antenna.antennaarray import demo_intent

intent = demo_intent(scan_count=1)
project = MissionProject(name='linked-operations')
project.add_item(intent)
planner = MissionPlanner(project)
run = planner.pipeline({
    'plan': {'operation': 'schedule', 'obj': intent},
    'execution': {'operation': 'simulate', 'obj': '@plan', 'seed': 42},
})
assert run.output.success
```

## `configure(project, entity=...)` — новая версия входа

Аргумент `entity` — словарь поддерживаемого входного объекта.
Вычисленные результаты нельзя получить простой сменой его поля `type`:
они создаются соответствующими расчётными операциями. Для нового физического
варианта сначала создайте отдельную конфигурацию, затем оцените её.

Если вход заполняется через объявленную форму, передайте её имя параметром
`input_form`. Операция проверит JSON-схему и запишет выбранную форму в
происхождение объекта; следующие версии с этой отметкой проверяются так же.
Схема и пустой черновик доступны в `get_catalogue()['input_forms']`.
Это проверка заполнения, а не физической исполнимости. Описание форм находится
в [инструкции расширений](EXTENSIONS.md).

<!-- example: runnable new_input_version -->
```python
from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import MissionProject
from mission_planner.scenarios.antenna.antennaarray import demo_intent

original = demo_intent(scan_count=1)
project = MissionProject(name='input-versions')
project.add_item(original)
planner = MissionPlanner(project)

changed = original.clone()
changed.name = 'longer-observation'
changed.goals.get_items()[0].duration_s = 30.0
new_input = planner.configure(project, entity=changed.to_dict())
assert new_input.goals.get_items()[0].duration_s == 30.0
assert original.goals.get_items()[0].duration_s != 30.0
```

## `optimize(intent, variables=..., ...)` — серия вариантов

Операция вызывает внешний поиск над общей `evaluate`.
В `variables` задаются изменяемые величины и их границы. Критерии берутся
из `scenario.config['objectives']`; для каждого указан физический смысл,
единица и направление улучшения. Режимы — `pareto`, `extrema`, `sensitivity`.

Для поиска нужен `run_directory`: там сохраняются промежуточные оценки и
состояние поиска. Возвращается `OptimizationResult`, а не один якобы
универсально лучший план. Поля `results['front']`, `feasible_count` и
`evaluation_count` позволяют отличить фронт компромиссов от всего набора попыток.

<!-- example: runnable small_schedule_search -->
```python
from pathlib import Path
from tempfile import TemporaryDirectory
from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import MissionProject
from mission_planner.scenarios.antenna.antennaarray import demo_intent

intent = demo_intent(scan_count=1)
goal = intent.goals.get_items()[0]
variable = {
    'kind': 'preferred_start', 'goal_id': goal.name,
    'bounds': [goal.windows[0].start_s, goal.windows[0].end_s - goal.duration_s],
}
project = MissionProject(name='small-search')
project.add_item(intent)
with TemporaryDirectory() as directory:
    planner = MissionPlanner(project, run_directory=Path(directory))
    result = planner.optimize(intent, variables=[variable], population=4, generations=1)
    print(result.results['evaluation_count'], result.results['feasible_count'])
```

Временный каталог выбран только для короткого примера. Для исследования
нужен сохраняемый каталог расчёта. Здесь исследуется время размещения
одного скана; пример не является сравнением научного качества алгоритмов.
Смысл переменных и целей подробнее разобран [в главе L1](../L1_optimizer/README.md).

## `run_task(obj, task=..., ...)` — предметный шаг или представление

Дополнительные действия объявляются установленными модулями. Имя задачи
не является путём к произвольному Python-файлу. Например, `antenna_report`
строит отчёт по уже сохранённой оценке и не запускает повторную симуляцию.

<!-- example: runnable saved_antenna_report -->
```python
from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import MissionProject
from mission_planner.scenarios.antenna.antennaarray import demo_intent

intent = demo_intent(scan_count=1)
project = MissionProject(name='report-example')
project.add_item(intent)
planner = MissionPlanner(project)
evaluation = planner.evaluate(intent)
report = planner.run_task(evaluation, task='antenna_report')
assert report['schema_version'] == 'antennaarray-plan-result-1.0'
```

## `train` и `propose` — внешняя обучаемая модель

Для `ExperimentIntent` операция `train` вызывает выбранный внешний L5.
Вызов над `DatasetManifest` относится к встроенному обучению и принимает
его собственную конфигурацию; это два варианта одной операции MSB по типу входа.

```python
model = planner.train(intent, parameters={'steps': 8})
result = planner.propose(intent, model_entry=model, sandbox=True)
```

В этом фрагменте `steps` — параметр учебного PPO-модуля. Другой внешний
алгоритм объявляет свою схему параметров; ядро не предполагает, что у всех
алгоритмов одинаковая единица шага. Полный пример с созданием проекта и
хранилища находится в [инструкции L5](../L5_training/external.md).

| Аргумент внешнего `train` | Значение |
| --- | --- |
| `module` | Необязательное имя установленного L5; по умолчанию `scenario.config['training_module']` |
| `parameters` | Настройки алгоритма поверх `module_parameters` задачи, проверяемые по схеме модуля |
| `resume` | При `True` использовать сохранённый шаг той же задачи; при отсутствии сохранения — явный отказ |

Результат — `TrainingRun` со ссылками на файлы модели, исходную задачу и
контракт. В Python требуются `ProjectStore` и `run_directory`. В очереди
эту операцию исполняет trainer. Историю, остановку и общий бюджет обслуживает
то же приложение; архитектуру и обновление весов реализует внешняя библиотека.

Внешний `propose` принимает `model_entry` — объект или имя `TrainingRun` в
проекте — и `sandbox=True`. Он проверяет сохранённые файлы и реализацию
модуля, затем вызывает её функцию предсказания. Предложение параметров опыта
даёт `PlanEvaluation` после L2–L4; предложение расписания даёт
`ScheduleCandidate` после независимой проверки выбранными L2/L3.
Оба результата сохраняются в проекте. Завершённое обучение не заменяет
оценивание на контрольных задачах и не присваивает модели production-допуск.

## `get_catalogue()` и `materialize(entity)`

`get_catalogue()` возвращает описание доступных операций, типов, полей,
задач и моделей. Это полезно для исследования установленного состава,
не запуская физический расчёт. Например, список полей входной задачи
доступен в `catalogue['fields']['ExperimentIntent']`.

`materialize(entity)` загружает вынесенные крупные данные через заданное
хранилище. Если хранилище не подключено, возвращается сам объект.
Эта операция не повторяет физическую модель и не создаёт недостающие измерения.

<!-- example: runnable inspect_installed_api -->
```python
from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import MissionProject

planner = MissionPlanner(MissionProject(name='api-inspection'))
catalogue = planner.get_catalogue()
assert 'scenario' in catalogue['fields']['ExperimentIntent']
assert 'goals' in catalogue['fields']['ExperimentIntent']
print(list(catalogue['fields']['ExperimentIntent']))
```

Объекты и файлы проекта сохраняются отдельно от вычислительных вызовов:
см. [Python API хранилища](STORAGE.md). [Определения общих операций](../../src/mission_planner/operations/workflow.py)
и [MissionPlanner](../../src/mission_planner/app/manipulator.py) позволяют
сверить поведение с кодом.
