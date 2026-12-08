# Подключение внешнего планировщика (L2)

## Что нужно написать и зачем

Нужна одна функция solve(intent, context). Она переводит цели, временные окна
и ресурсы в API алгоритма и возвращает список Action либо context.schedule(actions).
Привязку выбранного L3, оформление ScheduleCandidate, независимую проверку
и общий ремонт предоставляет ядро. Собственные with_twin, check, repair
и EngineSpec писать не требуется.
При ремонте та же функция получает context.operation == 'repair',
context.inputs['feedback'] и intent.initial_schedule. Защищённые действия
доступны в context.fixed_actions; их сохранение проверяет ядро.
Для оракула добавляется одна функция bridge(query, context): типовая
физическая программа, context.simulate(...), перевод ответа модели.
Подробный способ связи с GDS разобран ниже.

Объявите `Module(level='L2', run=solve, ...)` и выберите его имя
в `intent.scenario.profile.scheduler`. Функция получает `ExperimentIntent`.
Выбранный `profile.twin` независимо проверяет физическое исполнение плана;
ручная правка проверяется через `check`, перестроение — через `repair`.

Настройки лежат в `scenario.config['module_parameters'][module.name]`.
[Объявление Module, блокнот, установка и проверки пакета](../architecture/EXTENSIONS.md)
одинаковы для всех уровней; ниже — физическая задача и полный пример.

## Связь L2 с цифровым двойником: одна функция

Если внешний алгоритм принимает callback, передайте ему `context.oracle`.
В объявлении `Module(..., oracle=bridge)` укажите одну функцию:

```python
from planner.domain import Action

def bridge(query, context):
    starts = query.args[0]  # API этого алгоритма: {goal_id: start_s}.
    goals = {goal.name: goal for goal in context.source.goals.get_items()}
    actions = [Action(
        name=f'probe-{goal_id}', goal_id=goal_id,
        kind=goals[goal_id].kind, target_id=goals[goal_id].target_id,
        start_s=start_s, duration_s=goals[goal_id].duration_s,
        resources=list(goals[goal_id].resources),
        parameters=dict(goals[goal_id].parameters),
    ) for goal_id, start_s in starts.items()]
    trial = context.schedule(actions)
    execution = context.simulate(trial)
    return execution.success
```

В этом примере алгоритм предлагает словарь времён начала для существующих
целей; длительности, приборные параметры и ресурсы берутся из задачи.
Если API библиотеки передаёт другой формат, меняется только тело `bridge`.
Второй функции связи или собственного класса оракула не требуется.
`query.args` и `query.kwargs` сохраняют аргументы callback без предположений
об API алгоритма. Типовую программу выбирает автор связи: её команды,
горизонт и цели должны соответствовать проверяемому физическому условию.

`context.simulate(trial)` проверяет структуру полной типовой программы и
вызывает выбранный в профиле L3. `forecast=True` используется для неполной
программы и требует действительно поддержанного `forecast_prefix`.
Нельзя выдавать префикс за исполненную полную программу. После поиска
ядро в любом случае независимо проверяет итоговое расписание выбранным L3.

### Готовая связь с GDS

Для GDS история команд, преобразование его состояния, кэш, бюджет проб
и ответы duration/transition уже реализованы в `GdsOracleAdapter`.
Внешний код не пишет `prepare`, `install`, `with_twin` или `transition_action`.
Функция получает подготовленный `query.schedule`, текущую цель и фазу запроса:

```python
from planner.integration import GdsOracleAdapter

def mechanism_oracle(query, context):
    if query.phase == 'transition':
        # Явное свойство идеального привода: команда момента меняется мгновенно.
        return context.decision(0.0)
    execution = context.simulate(query.schedule, forecast=True)
    return context.decision(query.duration_s, execution,
                            unknown_codes=('MUJOCO_UNCONFIRMED',))

adapter = GdsOracleAdapter(mechanism_oracle, max_evaluations=30)
```

Это действующая связь из [примера MuJoCo](../L3_simulator/external.md).
Нулевая длительность здесь означает смену команды момента, а не мгновенное
изменение угла. Для другого объекта физическая постановка будет другой.

Если переход занимает время, та же функция возвращает
`context.decision(seconds, action=command)`, где `command` — реальная команда
`Action` с этими началом и длительностью. Ядро включает её в историю следующих
проб и в итоговое расписание. Служебная цель создаётся автоматически;
произвольное положительное время без команды отклоняется.

Ответ `FEASIBLE` для операции принимается только после расчёта именно её
типовой программы через `context.simulate`. Сохраняются исходная эпоха,
предшествующие команды и начальное состояние; при последней обязательной
операции учитывается конец горизонта. Численная неподтверждённость отделена
от нарушения ограничения через `unknown_codes`; бюджет заканчивается
статусом `TIMEOUT`. Кэш хранит краткие ответы и истории команд, не все
массивы телеметрии.

Подключение готового адаптера к существующему движку:

```python
GdsScheduler(dynamics_adapter=adapter,
             scenarios=('example-mujoco-mechanism',),
             plugin_id='example-mujoco-gds')
```

Имя выбранного L3 берётся из `scenario.profile.twin`; сервер и блокнот
используют одну связь. Для других алгоритмов используется общий callback
`Module.oracle`; их собственные типы запросов и ответов переводит тот же
единственный `bridge`.

## Пример: SciPy: назначение сканов

Внешний L2 решает, когда выполнять заданные наблюдения. Цели, их длительности,
окна видимости и ресурсы уже определены входным `ExperimentIntent`.
Это отличается от внешнего L1: тот меняет параметры опыта и сравнивает
получившиеся физические результаты. Здесь заменяется именно способ размещения
действий во времени.

Учебный [адаптер SciPy](../../../tutorials/optimization/08_external_scheduler.py)
использует `scipy.optimize.linear_sum_assignment`. Исходный алгоритм остаётся
в установленной SciPy; GDS в этом маршруте не вызывается. Полученное расписание
проверяет выбранный антенный двойник. Внешний планировщик и физический
исполнитель поэтому могут заменяться независимо, если понимают одинаковые
команды и параметры модели.

## Задача назначения и её физические пределы

Предположим, что оператор отвёл несколько непересекающихся интервалов для
сканов. Начало каждого интервала известно; каждое наблюдение должно целиком
поместиться в один интервал. Алгоритм выбирает соответствие между наблюдениями
и интервалами. В этом примере одному интервалу соответствует один сетевой
скан, даже если некоторые антенны могли бы работать параллельно.

Для наблюдения с индексом i желательное начало обозначим p, а начало
интервала с индексом j — t. Стоимость назначения измеряется в секундах:

$$
c_{ij}=|t_j-p_i|.
$$

Бинарная переменная равна единице, если наблюдение назначено в этот интервал.
Минимизируется сумма временных смещений:

$$
\min_x\sum_i\sum_j c_{ij}x_{ij},\qquad
\sum_j x_{ij}=1,\qquad \sum_i x_{ij}\leq 1,\qquad
x_{ij}\in\{0,1\}.
$$

Пары, не проходящие окна цели, временную сетку, прошлое или закрепления,
исключаются из назначения бесконечной внутренней стоимостью. Эта бесконечность
никогда не публикуется как измерение. При отсутствии полного назначения
`cost_s` остаётся `None`, статус — `INFEASIBLE`, причина —
`ASSIGNMENT_INFEASIBLE`. Это неразрешимость на заданном наборе интервалов;
другие времена и другие постановки задачи не исследованы.

Математическая постановка и возвращаемые индексы описаны в
[официальном API SciPy](https://docs.scipy.org/doc/scipy/reference/generated/scipy.optimize.linear_sum_assignment.html).
Формирование входной матрицы и физическая проверка принадлежат адаптеру.

Одного назначения недостаточно, чтобы подтвердить наблюдение. Антенна может
не успеть повернуться, источник может уйти ниже допустимой высоты или станция
может оказаться недоступной. После SciPy выполняется `check_schedule` с явно
выбранным L3: он проверяет всю последовательность от исходной эпохи и состояния
приводов. Успех назначения сохраняется в `diagnostics.assignment`, но итоговый
статус при физическом нарушении остаётся `INFEASIBLE`.

Этот адаптер не перебирает следующие назначения после неудачи L3. Оптимальность
стоимости в матрице не означает научный оптимум или полноту поиска физических
расписаний. Для последовательностных ограничений движений обычно нужен более
сложный алгоритм с физическими пробами во время поиска, как в
[связи GDS с новым симулятором](../L3_simulator/external.md).

## Как пример использует общую связку

Функция `solve(intent, context)` строит матрицу стоимости из научных целей,
окон и закреплений. После настоящего вызова SciPy она переводит индексы
матрицы обратно в команды и возвращает:

```python
rows, columns = linear_sum_assignment(matrix)
# В actions переносятся цель, ресурс, время, длительность и параметры каждого скана.
return context.schedule(actions, diagnostics=diagnostics)
```

Формирование команд — необходимый перевод предметных данных. Проверка
движения, связывание L3 и ремонт выполняются общим адаптером `Module`.
Отдельный класс `ScipySlotScheduler` не пишется: одноимённая фабрика в примере
возвращает `scheduler_module.engine()` для прямых вызовов Python.
Невозможное назначение оформляется тем же `context.schedule` со статусом
`INFEASIBLE` и причиной; ядро не заменяет этот исход фиктивным успехом.

## Какие методы предоставляет общий адаптер L2

```python
engine.plan(intent)
engine.check(schedule, *, twin, revalidate_block_configuration=False)
engine.repair(schedule, feedback)
engine.with_twin(twin)
```

| Вызов | Вход и результат |
| --- | --- |
| `plan` | `ExperimentIntent` → `ScheduleCandidate`; строит новую версию, включая неудачную попытку |
| `check` | Расписание и выбранный L3 → проверенная версия тех же действий; не выполняет новый поиск |
| `repair` | Расписание и `DynamicConstraintFeedback` → новая попытка с сохранением прошлого и закреплений |
| `with_twin` | Возвращает отдельный экземпляр того же L2, использующий переданный L3; общий экземпляр реестра не меняется |
| `bind_run_control` | Получает управление текущим заданием; адаптер вызывает его в точках безопасной остановки |

`bind_run_control` получает объект управления заданием с методом `check()`;
это не функция. Последний метод необязателен для регистрации, но нужен алгоритму, который
поддерживает остановку внутри процесса. В учебном адаптере проверка происходит
перед SciPy, после него и перед L3. В самом коротком вызове назначения обратного
вызова остановки нет. Размер входа ограничен 32 целями и 32 интервалами;
общие ограничения процесса применяются дополнительно.

`engine.spec` — `EngineSpec` с `kind='scheduler'`, собственным `plugin_id`
и поддерживаемыми `scenarios`. Функция `engine_spec` включает происхождение
кода адаптера и объявленных библиотек. Здесь `IMPLEMENTATION_PACKAGES`
включает SciPy и планировщик. Параметры алгоритма сохраняются в snapshot,
поэтому входят в обычное происхождение расчёта и не теряются между процессами.

Реестр проверяет наличие и сигнатуры `plan`, `check`, `repair`; для
`physical_checks=True` — также `with_twin`. Возможности `local_window` и
`local_quantum` требуют соответствующих аргументов `repair`: `window_s`,
`goal_ids`, `quantum_s`. Параметры возможностей должны быть логическими;
локальная сетка без локального окна не допускается.

Общие операции вызывают L2 на копии входа. Ответ должен иметь тип
`ScheduleCandidate`; для `FEASIBLE` нужны отсутствие нарушений и действующая
проверка содержания. Проверка не может незаметно перестроить действия.
При ремонте и использовании `initial_schedule` защищённые действия сравниваются
с исходными. Это проверка данных на границе Python API; она не удостоверяет
научную корректность произвольной внешней программы.

Для структурного L2 с `physical_checks=False` операция `check` передаёт
`twin=None`. Его структурная допустимость не подтверждает физическое исполнение.
Учебный SciPy-адаптер использует `physical_checks=True` и выбранный антенный L3.

## Параметры конкретного адаптера

Параметры находятся в
`intent.scenario.config['module_parameters']['example-scipy-assignment']`.
Их схема объявлена в `scheduler_module.parameters`, поэтому те же поля
появляются рядом с выбранным движком в HTTPS:

| Поле | Смысл и ограничения |
| --- | --- |
| `slots_s` | Список из 1–32 начал интервалов, секунды от `epoch_utc`, по возрастанию на сетке сценария |
| `slot_duration_s` | Положительная длина интервала; интервалы не пересекаются и не выходят за горизонт |
| `preferred_start_s` | Словарь «имя цели → желательное начало в секундах»; только существующие цели |

Поддерживаются 1–32 обязательные цели, каждую представляет одно действие.
Длительность цели не превышает длину интервала. Нет optional-целей,
иерархических блоков, локального окна ремонта или отдельных решений L1
в `intent.decisions`; неподдерживаемые входы отклоняются.

Если желательное время цели не задано, при ремонте используется её прежнее
начало, а при первом поиске — первый интервал. В примере все желательные времена
заданы явно. Ресурсы, цель, длительность и параметры команды переносятся из
`ObservationGoal` в `Action`. Сохраняются секунды исходной эпохи; перенос начала
расчёта на ноль при ремонте не выполняется.

`action.locked` и `scenario.config['past_until_s']` защищают существующие
действия. Полные записи защищённых действий передаются независимой проверке
через `locked_actions`. При несовместимости закреплённого действия с простой
целью адаптер выдаёт ошибку, а не переписывает прошлое.

## Отдельный устанавливаемый пакет

Создайте каталог пакета и скопируйте учебный файл в
`src/scipy_scheduler_example/__init__.py`. Рядом с `src` поместите
`pyproject.toml`:

```toml
[build-system]
requires = ["setuptools>=68"]
build-backend = "setuptools.build_meta"

[project]
name = "example-scipy-scheduler"
version = "0.1.0"
dependencies = ["asc-mission-planner>=0.1,<0.2", "scipy>=1.16,<2"]

[project.entry-points."planner.plugins"]
scipy_scheduler = "scipy_scheduler_example:application_plugin"

[tool.setuptools.packages.find]
where = ["src"]
```

Установите пакет в ту же среду, где работают приложение и дочерние процессы.
После установки обычный `MissionPlanner` обнаружит расширение через entry point.
Фабрика `example_planner()` ниже регистрирует его явно и тоже пригодна для
блокнота. Ручная регистрация действует только в текущем процессе.

## Построение и исполнение

Этот блок сам создаёт входы. Две цели используют одну учебную область неба,
три антенны и по 25 секунд экспозиции. `evaluate` выполняет общий маршрут:
построение L2, физическая проверка, исполнение L3 и показатели расписания.
Генерация научных данных остаётся выключенной.

<!-- example: runnable external_l2_evaluate -->
```python
from scipy_scheduler_example import example_planner

planner, intent = example_planner()
result = planner.evaluate(intent)
assert result.feasible and result.twin.success
assert result.science is None
assert len(result.schedule.actions) == 2
assert result.schedule.actions[1].start_s >= result.schedule.actions[0].start_s + 25
assert len(result.twin.executed_actions) == 2
print(result.schedule.diagnostics['assignment'])
```

`assignment.cost_s` содержит сумму смещений относительно первого интервала равномерной сетки.
Для сравнения физического качества следует использовать результаты L3 и
явно подключённого L4, а не эту стоимость назначения.

## Ручная правка, независимая проверка и ремонт

<!-- example: runnable external_l2_repair -->
```python
from scipy_scheduler_example import example_planner
from planner.domain.plans import require_checked

planner, intent = example_planner()
original = planner.schedule(intent).clone()
original.actions[0].locked = True
original = planner.check(original)
fixed = original.actions[0].to_dict()
changed = planner.edit(original, changes=[
    {'action_id': original.actions[1].name, 'patch': {'start_s': fixed['start_s']}},
])
rejected = planner.check(changed)
assert rejected.status == 'INFEASIBLE'
repaired = planner.repair(rejected)
require_checked(repaired)
assert repaired.actions[0].to_dict() == fixed
assert repaired.actions[1].start_s >= fixed['start_s'] + fixed['duration_s']
print(repaired.diagnostics['repair_feedback_codes'])
```

После ручной правки два скана конкурируют за одни антенны. `check` сохраняет
их начала и сообщает нарушение. `repair` заново решает задачу назначения,
сохраняет закреплённое первое действие и проверяет динамику всей новой версии.
Исходные результаты остаются в проекте.

Адаптер сохраняет коды обратной связи, но не переводит произвольные динамические
запреты из `feedback` в новые ограничения матрицы. При изменившихся физических
условиях нужно обновить snapshot. Повторяемый физический отказ остаётся отказом;
данный ограниченный пример не обещает исправлять любые нарушения L3.

## Отсутствие допустимого назначения

<!-- example: runnable external_l2_infeasible -->
```python
from scipy_scheduler_example import example_planner
from planner.domain import TimeWindow

planner, intent = example_planner()
for goal in intent.goals.get_items():
    goal.windows = [TimeWindow(name='same-slot', start_s=30.0, end_s=60.0)]
attempt = planner.schedule(intent)
assert attempt.status == 'INFEASIBLE'
assert attempt.checked_hash is None
assert attempt.diagnostics['assignment']['cost_s'] is None
assert attempt.violations[0].code == 'ASSIGNMENT_INFEASIBLE'
```

Оба обязательных наблюдения здесь могут занять лишь один интервал. Ни одно
несуществующее исполнение не превращается в научные данные.

## Очередь и диагностика ошибок

`app.scenario_runner.run` принимает явно собранный вход и выбранную операцию
либо граф. Подпись `example-scipy-assignment` не выбирает сценарный код.
Операция по умолчанию — `evaluate`. Дочерний worker должен иметь тот же пакет и SciPy в своей среде;
он загружает расширение сам, а не наследует объект планировщика из блокнота.

| Код | Что проверять |
| --- | --- |
| `SCHEDULER_CONTRACT_INVALID` | Методы, сигнатуры и объявленные возможности внешнего L2 |
| `SCHEDULER_RESULT_INVALID` | Тип ответа, статус и действительность проверки |
| `SCHEDULER_CHECK_CHANGED` | `check` изменил физическое содержание расписания |
| `SCHEDULER_PROTECTED_CHANGED` | Изменилось закреплённое действие или прошлое |
| `ASSIGNMENT_INPUT` | Интервалы, единицы, сетку, размеры входа и закрепления |
| `ASSIGNMENT_UNSUPPORTED` | Постановку вне ограниченной области этого примера |
| `ENGINE_CAPABILITY_MISSING` | Запрошено локальное окно или другая незаявленная возможность |

Исходные определения:
[SchedulerEngine](../../../src/planner/ports/engines.py),
[проверка и вызов L2](../../../src/planner/runtime/scheduling.py),
[контракт ответа](../../../src/planner/domain/scheduling.py).

[Все уровни расширений](../architecture/EXTENSIONS.md),
[Навигация по примерам](../TUTORIALS.md).
