# Подключение внешнего планировщика (L2)

L2 назначает время действий для заданных целей. Для диспетчерской эвристики достаточно синхронной функции `solve(intent, context)`. Для собственного метода проверки или локального ремонта реализуйте [интерфейс класса](#интерфейс-класса). Пример с очередью можно выполнить в Python с установленными моделями APS. Для примеров SciPy сначала [установите расширение](#отдельный-устанавливаемый-пакет).

## Вход функции

Создайте `Module(name, 'L2', solve, scenarios)` из `planner.integration`. В `scenarios` перечислите поддерживаемые области. Вызов `module.use(intent, **options)` задаёт планировщик в `intent.scenario.profile.scheduler` и проверяет настройки по схеме `parameters` модуля. Передайте этот вход в `planner.schedule(intent)`.

| Объект | Обязательные поля | Дополнительные поля |
| --- | --- | --- |
| `ExperimentIntent` | `name`, снимок `scenario`, коллекция `goals` | Решения L1 в `decisions`, `seed`, исходный план `initial_schedule`, размещённые блоки `blocks` |
| `ScenarioSnapshot` | `name`, область `scenario`, эпоха `epoch_utc`, горизонт `horizon_s`, шаг `time_quantum_s`, профиль движков `profile` | `time_scale` равна UTC. В `config` укажите каталог, параметры моделей, ограничения и ресурсы опыта. Систему координат укажите в `frame` |
| `ObservationGoal` | `name`, источник `target_id`, вид `kind`, минимальная длительность `duration_s` | Окна `windows`, ресурсы `resources`, параметры команды `parameters`, неотрицательный `priority` (обычно 1), `optional` (обычно `False`) |
| `TimeWindow` | `name`, `start_s`, `end_s` | Пустой список окон допускает весь горизонт |
| `Action` | Уникальное `name`, имя цели `goal_id`, `kind`, `target_id`, `start_s`, `duration_s` | Перенесите `resources` и `parameters` из цели. Сохраните закрепление `locked` и принадлежность блоку `block_id` |

Время отсчитывайте в секундах СИ от эпохи UTC, например `2026-10-09T00:00:00Z`. Используйте конечные числа, положительные шаг и длительности. Начало должно лежать на сетке. Действие должно целиком помещаться в одно окно и в горизонт. Интервалы полуоткрытые. Начало следующего действия на правой границе допустимо по ресурсу, но привод может потребовать дополнительное время. Учитывайте единицы, режимы и условия выбранной модели. Отклоняйте неподдерживаемые входы явно.

| Поле или метод `context` | Что получает или делает алгоритм |
| --- | --- |
| `source`, `scenario` | Вход и его снимок. Сохраняйте исходные цели, параметры, ограничения, блоки и эпоху |
| `parameters`, `seed` | Настройки из `config['module_parameters'][name]` с умолчаниями схемы и начальное значение генератора |
| `operation` | `plan` для планирования, `repair` для ремонта. При ремонте `intent.initial_schedule` содержит исходное расписание |
| `fixed_actions` | Копии записей `config['locked_actions']` и действий начального плана с `locked=True` или началом раньше `config['past_until_s']`. Сохраните все их поля |
| `inputs['feedback']` | При ремонте объект `DynamicConstraintFeedback`. Поля описаны [ниже](#ручная-правка-независимая-проверка-и-ремонт) |
| `check()` | Проверяет отмену и бюджет. Вызывайте внутри поиска и до дорогих операций. Передавайте исключение вызывающему коду |

## Ответ функции

Верните список или кортеж действий `Action` либо их словарей. Для передачи статуса и диагностики верните `context.schedule(actions, **fields)`. Метод собирает `ScheduleCandidate` с именем, копиями снимка, целей, блоков и действий. Он добавляет отсутствующие по имени действия из `fixed_actions`. Для проб доступны `goals`, `horizon_s` и `include_fixed=False`.

| Статус | Когда использовать |
| --- | --- |
| `DRAFT` | Обычная попытка. Адаптер проверит структуру и затем динамику через выбранный L3. Отсутствие обязательного действия нарушает условия |
| `FEASIBLE` | Проверка прошла. Для ответа функции адаптер повторит проверку даже при этом статусе |
| `INFEASIBLE` | Установлено нарушение или отсутствие назначения в исследованной области. Укажите причины в `violations` |
| `PARTIAL` | Назначена только часть программы. Укажите, что осталось назначить |
| `TIMEOUT` | Истекло время самого решателя. Допустимость неизвестна |

Последние три статуса функция может вернуть без проверки L3. Адаптер снимает подтверждение. Для отмены задания сохраните ошибку отмены. В `diagnostics` запишите область поиска, причину остановки и единицы величин. Публикуйте только конечные числа. Для неизвестной стоимости используйте `None`. Не заполняйте `checked_hash` вручную.

## Очередь по приоритету и первый свободный интервал

В примере все сканы занимают одну сеть. Сначала назначаем обязательные цели, затем необязательные. В каждой группе выше приоритет получает более раннее свободное время. При равном приоритете выбираем по имени. Эвристика не перебирает перестановки и не поддерживает блоки. В учебной сети все станции наблюдают один источник, время успокоения задано равным нулю.

<!-- example: runnable external_l2_priority -->
```python
from math import ceil, floor
from planner import MissionPlanner
from planner.domain import Action, MissionProject, TimeWindow
from planner.integration import Module, notebook_plugins
from planner.presets.antenna import build_antenna_input

def solve(intent, context):
    scene = intent.scenario
    step = scene.time_quantum_s
    past = scene.config.get('past_until_s', 0.)
    booked = {a.goal_id: a for a in context.fixed_actions}

    def first_free(goal):
        for tick in range(ceil(past / step), floor(scene.horizon_s / step) + 1):
            context.check()
            start = tick * step
            end = start + goal.duration_s
            if end > scene.horizon_s:
                break
            if goal.windows and not any(w.start_s <= start and end <= w.end_s for w in goal.windows):
                continue
            if all(end <= a.start_s or a.get_end_s() <= start for a in booked.values()):
                return start

    queue = sorted(intent.goals.get_items(), key=lambda g: (g.optional, -g.priority, g.name))
    for goal in queue:
        if goal.name in booked:
            continue
        start = first_free(goal)
        if start is None:
            if goal.optional:
                continue
            return context.schedule(booked.values(), status='PARTIAL',
                                    diagnostics={'unplaced': goal.name})
        booked[goal.name] = Action(
            name=goal.name, goal_id=goal.name, kind=goal.kind, target_id=goal.target_id,
            start_s=start, duration_s=goal.duration_s,
            resources=goal.resources, parameters=goal.parameters)
    return sorted(booked.values(), key=lambda a: a.start_s)

module = Module('priority', 'L2', solve, ('antennaarray',))
intent = build_antenna_input(scan_count=3)
module.use(intent)
for goal in intent.goals.get_items():
    goal.target_id = 'source-0'
    goal.windows = [TimeWindow(name='session', start_s=30., end_s=80.)]
intent.goals.get('scan-1').priority = 2.
intent.goals.get('scan-2').optional = True
for station in intent.scenario.config['stations']:
    station['settle_s'] = 0.

with MissionPlanner(MissionProject(name='session'), plugins=notebook_plugins(module)) as planner:
    plan = planner.schedule(intent)
    assert plan.status == 'FEASIBLE'
    assert [(a.goal_id, a.start_s) for a in plan.actions] == [('scan-1', 30.), ('scan-0', 55.)]
    strict = intent.clone()
    strict.goals.get('scan-2').optional = False
    partial = planner.schedule(strict)
    assert partial.status == 'PARTIAL' and partial.diagnostics['unplaced'] == 'scan-2'
```

Первый скан заканчивается в 55 с. Второй начинается в 55 с и заканчивается ровно на границе окна в 80 с. Для третьего места нет. При `optional=True` его можно пропустить. Если сделать его обязательным, эвристика вернёт частичное решение. При времени успокоения 2 с L3 отклонит два смежных скана с кодом `1213_SLEW_TOO_LONG`.

## Интерфейс класса

Реализуйте [SchedulerEngine](../../../src/planner/ports/engines.py). В `spec` укажите `EngineSpec` с ролью `kind='scheduler'`, именем, уникальным `plugin_id`, версией `plugin_version`, идентификатором реализации `implementation_digest` и списком `scenarios`. Для класса из файла их можно сформировать через `engine_spec` из `planner.runtime.registry`. В `capabilities` перечислите реализованные возможности. Укажите зависимости класса в `IMPLEMENTATION_PACKAGES`. Для функции список библиотек задаётся в `Module(packages=...)`.

| Метод | Контракт |
| --- | --- |
| `plan(intent)` | Примите `ExperimentIntent`. Верните `ScheduleCandidate` |
| `check(schedule, *, twin, revalidate_block_configuration=False)` | Проверьте ровно эти действия. При повторной проверке конфигурации блока обновите только подтверждение. Для структурной проверки при `physical_checks=False` передаётся `twin=None` |
| `repair(schedule, feedback)` | Верните новую попытку с сохранением прошлого и закреплений. При `local_window=True` принимайте также `window_s` и `goal_ids`. При `local_quantum=True` дополнительно принимайте `quantum_s`. Отдельный шаг требует локального окна. Если метод требует окно при каждом вызове, укажите `global_repair=False`. Тогда в расписании скрыт ремонт всего плана |
| `with_twin(twin)` | При `physical_checks=True` верните отдельный экземпляр с выбранным L3. Сохраните исходный экземпляр реестра |
| `bind_run_control(control)` | Дополнительный метод. Вызывайте `control.check()` в точках остановки |

Все три операции над расписанием возвращают `ScheduleCandidate`. Для статуса `FEASIBLE` требуются действующее подтверждение и пустой список нарушений. Класс сам вызывает проверку, например `check_schedule` из `planner.plugins.scheduler.checker` с `dynamics=True` и выбранным `twin`. Структурная проверка не подтверждает движение антенн. Ядро [сверяет ответ с исходным входом](../../../src/planner/domain/plans/scheduling.py).

Фабрика создаёт отдельный движок для каждого контекста запуска. Пример регистрирует готовый класс через фабрику `ScipySlotScheduler` из [пакета ниже](#отдельный-устанавливаемый-пакет). Для своего класса замените фабрику и задайте тот же идентификатор в профиле опыта и `spec.plugin_id`.

<!-- example: runnable external_l2_class -->
```python
from planner import MissionPlanner
from planner.domain import MissionProject
from planner.integration import ApplicationPlugin, EngineFactory
from planner.plugins.builtin import application_plugin as builtin
from scipy_scheduler_example import ScipySlotScheduler, example_intent

intent = example_intent()
factory = EngineFactory('scheduler', intent.scenario.profile.scheduler,
                        lambda context: ScipySlotScheduler(context=context))
extension = ApplicationPlugin(name='slots', engine_factories=(factory,))
with MissionPlanner(MissionProject(name='study'), plugins=(builtin(), extension)) as planner:
    plan = planner.schedule(intent)
    assert plan.status == 'FEASIBLE'
    assert plan.diagnostics['check_level'] == 'dynamics'
```

## Назначение интервалов через SciPy

[Учебный решатель](../../../tutorials/optimization/08_external_scheduler.py) вызывает [scipy.optimize.linear_sum_assignment](https://docs.scipy.org/doc/scipy/reference/generated/scipy.optimize.linear_sum_assignment.html). Каждой обязательной цели нужен один интервал. В каждом интервале можно разместить один скан. Передайте настройки в `scheduler_module.use(intent, ...)`. Форма приложения использует ту же схему `scheduler_module.parameters`.

| Поле | Смысл и ограничения |
| --- | --- |
| `slots_s` | От 1 до 32 начал интервалов в секундах от эпохи. Укажите их по возрастанию на сетке |
| `slot_duration_s` | Положительная длина интервала в секундах. Скан должен помещаться целиком. Интервалы не пересекаются и не выходят за горизонт |
| `preferred_start_s` | Необязательный словарь желательных начал по именам целей в секундах |

Адаптер принимает от 1 до 32 обязательных целей без блоков и решений в `intent.decisions`. Он исключает назначения, нарушающие окна, сетку, прошлое и закрепления. При ремонте без явного пожелания используется прежнее начало действия. Если оба значения отсутствуют, стоимость каждого допустимого назначения равна нулю. Ранний старт не гарантирован.

Пусть `p_i` задаёт желательное начало цели, а `t_j` задаёт начало интервала. Стоимость назначения равна модулю их разности.

$$
c_{ij}=|t_j-p_i|.
$$

Переменная `x_ij` равна единице при назначении. SciPy минимизирует суммарное смещение в секундах.

$$
\min_x\sum_i\sum_j c_{ij}x_{ij},\qquad
\sum_j x_{ij}=1,\qquad \sum_i x_{ij}\leq 1,\qquad
x_{ij}\in\{0,1\}.
$$

Функция возвращает `context.schedule(actions, diagnostics=diagnostics)`. Даже при успешном назначении в `diagnostics['assignment']` итоговый статус может быть `INFEASIBLE`. Например, антенна не успела повернуться. Адаптер не ищет следующее назначение после такого отказа. Он проверяет отмену до и после вызова SciPy. Внутри этого вызова остановка по запросу недоступна.

## Физические пробы во время поиска

Если внешний алгоритм принимает callback, передайте ему `context.oracle`.
В объявлении `Module(..., oracle=bridge)` укажите функцию перевода запроса.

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

Алгоритм передаёт словарь начал по целям. Длительности, параметры и ресурсы берутся из задачи.
Для другого формата измените `bridge`. Поля `query.args` и `query.kwargs` содержат все аргументы вызова.

`context.simulate(trial)` проверяет структуру полной программы и вызывает L3 из профиля.
Для прогноза по начальной части программы укажите `forecast=True`. Двойник должен поддерживать `forecast_prefix`.
После поиска адаптер отдельно проверит полное расписание.

### Готовая связь с GDS

Для GDS история команд, преобразование его состояния, кэш, бюджет проб
и ответы duration/transition уже реализованы в `GdsOracleAdapter`.
Функция получает подготовленный `query.schedule`, текущую цель и фазу запроса.

```python
from planner.integration import GdsOracleAdapter

def mechanism_oracle(query, context):
    if query.phase == 'transition':
        # Явное свойство идеального привода: команда момента меняется мгновенно.
        return context.decision(0.0)
    execution = context.simulate(query.schedule, forecast=True)
    return context.decision(query.duration_s, execution,
                            unknown_codes=('1811_MUJOCO_UNCONFIRMED',))

adapter = GdsOracleAdapter(mechanism_oracle, max_evaluations=30)
```

В [примере MuJoCo](../L3_simulator/external.md) нулевая длительность относится к смене команды момента. Поворот занимает время.

Если переход занимает время, та же функция возвращает
`context.decision(seconds, action=command)`, где `command` — реальная команда
`Action` с началом и длительностью перехода. Ядро создаёт служебную цель и включает команду в историю проб и итоговое расписание. Положительное время без команды недопустимо.

Ответ `FEASIBLE` для операции принимается только после расчёта именно её
типовой программы через `context.simulate`. Сохраняются исходная эпоха,
предшествующие команды и начальное состояние. При последней обязательной
операции учитывается конец горизонта. В `unknown_codes` укажите причины, по которым модель не смогла подтвердить результат.
При исчерпании бюджета проб адаптер возвращает `TIMEOUT`. В кэше остаются краткие ответы и история команд.

Передайте адаптер в движок GDS.

```python
from planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler

GdsScheduler(dynamics_adapter=adapter,
             scenarios=('example-mujoco-mechanism',),
             plugin_id='example-mujoco-gds')
```

Имя L3 берётся из `scenario.profile.twin`. Сервер и блокнот используют одну связь.

## Отдельный устанавливаемый пакет

Скопируйте [пример SciPy](../../../tutorials/optimization/08_external_scheduler.py) в
`src/scipy_scheduler_example/__init__.py`. Рядом с `src` поместите
`pyproject.toml`.

```toml
[build-system]
requires = ["setuptools>=68"]
build-backend = "setuptools.build_meta"

[project]
name = "example-scipy-scheduler"
version = "0.1.0"
dependencies = ["asc-mission-planner>=0.1.1,<0.2", "scipy>=1.16,<2"]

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

Три антенны дважды наблюдают один источник по 25 с. Метод `evaluate` строит и проверяет расписание, запускает L3 и вычисляет показатели плана. L4 выключен.

<!-- example: runnable external_l2_evaluate -->
```python
from scipy_scheduler_example import example_planner

planner, intent = example_planner()
result = planner.evaluate(intent)
assert result.feasible and result.twin.success
assert result.science is None
assert len(result.schedule.actions) == 2
assert result.schedule.diagnostics['assignment']['cost_s'] == 0.
assert result.schedule.actions[1].start_s >= result.schedule.actions[0].start_s + 25
assert len(result.twin.executed_actions) == 2
print(result.schedule.diagnostics['assignment'])
```

Стоимость назначения равна нулю, поскольку оператор не указал желательные начала. Для научной оценки подключите L4.

## Ручная правка, независимая проверка и ремонт

Передайте в `planner.repair(plan, feedback=...)` объект `DynamicConstraintFeedback` или его словарь. Если не передать обратную связь, APS возьмёт её из динамической проверки того же расписания. При отсутствии актуальной проверки APS передаст нарушения плана.

| Поле обратной связи | Что учитывать |
| --- | --- |
| `violations` | Для каждой причины `Violation` задайте имя, `code` и `message`. По возможности укажите действия `activity_ids`, интервал `time_range` в секундах, `observed`, `limit` и `causal_tags`. Уровни `severity` различают нарушение `hard`, предпочтение `soft` и нехватку данных `unknown` |
| `realized_durations` | Фактические длительности в секундах по именам целей |
| `resource_profiles`, `suggested_cuts` | Профили ресурсов и предложенные исключения. Формат записей зависит от модели |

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
assert attempt.violations[0].code == '1799_ASSIGNMENT_INFEASIBLE'
```

Оба обязательных наблюдения попадают в один интервал. Назначения на заданной сетке нет. Другие времена решатель не исследовал.

## Очередь и диагностика ошибок

[`aps_app.jobs.scenario_runner.run`](../../../src/app/backend/jobs/scenario_runner.py) принимает явно собранный вход и выбранную операцию
либо граф. Подпись `example-scipy-assignment` не выбирает сценарный код.
Операция по умолчанию — `evaluate`. Установите то же расширение и SciPy в среде worker. При запуске он загрузит модуль по точке входа `planner.plugins`. Сверьте имена целей, начала, длительности, стоимость и уровень проверки с результатом в Python.

| Код | Что проверять |
| --- | --- |
| `1130_SCHEDULER_CONTRACT_INVALID` | Методы, сигнатуры и объявленные возможности внешнего L2 |
| `1134_SCHEDULER_RESULT_INVALID` | Тип ответа, статус и действительность проверки |
| `1128_SCHEDULER_CHECK_CHANGED` | `check` изменил физическое содержание расписания |
| `1133_SCHEDULER_PROTECTED_CHANGED` | Изменилось закреплённое действие или прошлое |
| `1800_ASSIGNMENT_INPUT` | Интервалы, единицы, сетку, размеры входа и закрепления |
| `1801_ASSIGNMENT_UNSUPPORTED` | Постановку вне ограниченной области этого примера |
| `0360_ENGINE_CAPABILITY_MISSING` | Запрошено локальное окно или другая незаявленная возможность |

См. также
[SchedulerEngine](../../../src/planner/ports/engines.py),
[проверка и вызов L2](../../../src/planner/runtime/engines/scheduling.py),
[контракт ответа](../../../src/planner/domain/plans/scheduling.py).

[Все уровни расширений](../architecture/EXTENSIONS.md),
[Навигация по примерам](../TUTORIALS.md).
