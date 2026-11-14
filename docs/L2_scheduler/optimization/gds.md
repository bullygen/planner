# GdsScheduler: от целей наблюдения к проверенному расписанию

GDS работает с конечными вариантами размещения. Научная задача использует
другие понятия: источник, станцию, допустимую экспозицию, ориентацию аппарата,
состояние привода и запас ресурса. `GdsScheduler` связывает эти представления.
Он переводит цели в задачу библиотеки, подключает физические модели,
восстанавливает действия из выбранных индексов и проверяет полученный план.

Для обычного блокнота используйте `MissionPlanner.schedule`, `check` и
`repair`. Прямой класс нужен для исследования L2 и подключения новой модели.
[Публичные структуры самого GDS](../../external_modules/GDS.md) описаны отдельно;
их временные номера слотов не следует смешивать с секундами сценария.

## Конструктор и область действия

```python
GdsScheduler(spacecraft_twin=None, *, physical_checks=True, twin=None,
             dynamics_adapter=None, scenarios=None, plugin_id=None)
```

Штатные сценарии — `antennaarray`, `spacecraft`, `svlbi`.
Для наземной сети подключаются модели движения и видимости антенн;
для аппарата и КРСДБ — исполнение через SOAP и ресурсные модели.
`spacecraft_twin` позволяет передать соответствующий объект L3 явно.
При обычной работе его подключает приложение.

Для нового физического объекта используются `twin`, `dynamics_adapter`,
список `scenarios` и отдельный `plugin_id`. Параметр `twin` является общей
формой передачи L3; `spacecraft_twin` сохраняет прежнее назначение для
аппарата. Разные объекты в обоих аргументах дают `TWIN_BINDING_CONFLICT`.
`with_twin(twin)` возвращает отдельный связанный экземпляр L2, не меняя реестр.

Адаптер реализует `prepare(scenario, goals, twin=..., origin_s=...,
planning_quantum_s=..., prefix=..., forecast_end_s=..., constraint_goals=...)`.
Его контекст задаёт конечное `initial_state`, `resource_name` и
`install(problem, operation_wrapper=...)`. Для ненулевых переходов требуется
`transition_action(goal, start_s, duration_s)`, возвращающий действие и цель.
`diagnostics()` и `assert_model_unchanged()` могут предоставлять сведения
о пробах и проверку неизменности модели. Происхождение кода адаптера
включается в описание вычислителя.

Новому предметному сценарию не навязывается каталог астрономических источников.
Физику выбирает его динамический адаптер. Подробный пример —
[MuJoCo и механизм с шарниром](../../L3_simulator/external.md).

`physical_checks=True` — основной режим. Значение `False` используется
для явно структурной оценки, зарегистрированной как `gds_structure_teacher`.
Она может быть полезна для обучения и сравнения стоимости поиска, но
не подтверждает исполнение аппаратом. В результате сохраняются возможности
модели и `diagnostics['check_level']`: `structure` либо `dynamics`.

Конструктор проверяет возможности GDS 0.3.0, API 2, включая компактную оценку
и чтение отдельных областей размещений. Несовместимая
библиотека отклоняется с `ENGINE_CAPABILITY_REQUIRED`; постановка не
подменяется другим вычислителем.

## `compile(intent, window=None, revalidate_block_configuration=False)`

Вход — `ExperimentIntent`: снимок сценария, цели, решения L1, исходное
приближение и размещённые блоки. Метод возвращает `(problem, goals)`:
объект `gds.Problem` и список целей в порядке индексов его действий.
Чтобы получить области размещений самой библиотеки, нужно отдельно вызвать
`problem.compile()`.

Подготовка проверяет ссылки целей, каталоги, правила, состав процедур,
окна и защищённые действия. При вычислении допустимых размещений могут
вызываться физические функции. Поэтому `compile` — не просто перевод
словаря в другой формат и не гарантированно дешёвая операция.

### Временная сетка

Для начала окна o, его конца e и кванта q число слотов равно

$$
H=\left\lfloor\frac{e-o}{q}\right\rfloor,\qquad
 t_k=o+kq.
$$

Без локального окна o равно нулю, e — горизонту сценария,
q — `scenario.time_quantum_s`. Для цели длительностью d в разрешённом
окне от a до b предварительные границы стартов имеют вид

$$
k_{\min}=\left\lceil\frac{a-o}{q}\right\rceil,\qquad
k_{\max}=\left\lfloor\frac{b-d-o}{q}\right\rfloor.
$$

Затем учитываются резерв длительности в слотах, границы горизонта,
зафиксированное прошлое и остальные ограничения. Физическая длительность
действия в итоговом расписании остаётся в секундах. Для переходов
диагностика различает `physical_duration_s` и `reserved_duration_s`.

`scenario.config['max_gds_grid_cells']` ограничивает произведение числа
слотов и числа рассматриваемых целей. Значение по умолчанию — два миллиона.
Превышение даёт `COMPUTE_BUDGET`. Это предел размера постановки, а не обещание
конкретного потребления памяти или времени поиска.

### Обязательные цели и предпочтительные начала

Зафиксированные действия, уже начавшееся прошлое и защищённое содержимое
блоков сохраняют полные параметры, имена и длительности. Они не превращаются
в свободные optional-цели при повторном планировании.

`intent.decisions['omit_goal_ids']` позволяет исключить только свободные
необязательные цели. Попытка исключить обязательную или защищённую цель
даёт `GOAL_OMISSION_FORBIDDEN`.

`intent.decisions['preferred_starts_s']` задаёт мягкие предпочтения времени.
Для цели с предпочтительным началом p пригодность на сетке имеет вид

$$
S(k)=\exp\left[-\min\left(500,\frac{|o+kq-p|}{s}\right)\right],\qquad
s=\max(q,\text{заданная временная шкала предпочтения}).
$$

Шкала задаётся через `suitability_time_scale_s`. Такое предпочтение не
фиксирует время и не отменяет окно, видимость или ограничение ресурса.

<!-- example: runnable inspect_gds_domains -->
```python
from mission_planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler
from mission_planner.scenarios.antenna.antennaarray import demo_intent

intent = demo_intent(scan_count=1)
problem, goals = GdsScheduler().compile(intent)
compiled = problem.compile()
assert len(compiled.domains) == len(goals)
for goal, domain in zip(goals, compiled.domains, strict=True):
    placements = [p for p in domain if not p.omitted]
    print(goal.name, 'допустимых размещений:', len(placements))
    assert placements
```

Наличие размещения для каждой цели по отдельности ещё не означает,
что все цели можно выполнить совместно. Их согласованность проверяется
при поиске и полном физическом проходе.

## `plan(intent, window=None, revalidate_block_configuration=False)`

Метод возвращает `ScheduleCandidate`. Перед общим поиском предметные
модули могут выбрать калибратор, подготовить управление моментом или
обработать переменные составного блока. Эти варианты используют те же
публичные функции и физическую проверку.

Если задано `initial_schedule`, его времена переводятся в ближайшие
допустимые индексы областей. Обычно сначала вызывается локальное исправление
`min_conflicts`; при его неудаче — сетевой поиск. Если подключены динамические
ресурсные предпочтения, исходное назначение передаётся сразу сетевому
решателю, который умеет обновлять эти предпочтения.

После поиска:

1. Выбранные размещения переводятся из слотов в секунды и связываются
   с исходными именами целей.
2. Для аппарата восстанавливаются подтверждённые перенаведения и нужные
   интервалы удержания. Защищённые записи сохраняются целиком.
3. `check_schedule` проверяет полный получившийся кандидат в выбранном режиме.
4. В диагностику попадают фактические причины и стоимость поисковых попыток.

Словарь `scenario.config['gds']` передаёт параметры `SolverOptions`.
Неизвестное имя даёт `ENGINE_OPTION_UNKNOWN`. `intent.seed` задаёт исходное
случайное зерно. Параметры библиотеки не заменяют внешние ограничения
процесса и число разрешённых обращений к дорогому симулятору.

В штатном поиске `detailed_traces=False`: GDS сохраняет результат без плотных
рядов каждого ресурса по всему горизонту. Это не выключает ограничения и
физические обращения. Полный L3 по-прежнему проверяет восстановленный план.
Начальное приближение читается через числовые столбцы нужной области,
а условные проверки ресурсных предпочтений используют `evaluate_summary`.
Эти методы описаны в [руководстве внешнего GDS](../../external_modules/GDS.md).

Для измерительного счётчика вокруг встроенного антенного двойника допустима
обычная Python-обёртка с `__wrapped__`, указывающим на исходный `AntennaTwin`.
Её `simulate_nominal` остаётся вызываемым методом. Другому физическому
симулятору нужен собственный `dynamics_adapter`; название движка само по себе
не делает его совместимым со встроенными моделями движения антенны.

<!-- example: runnable gds_plan_with_measured_work -->
```python
from mission_planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler
from mission_planner.plugins.scheduler.optimization.statistics import measure_gds
from mission_planner.scenarios.antenna.antennaarray import demo_intent

intent = demo_intent(scan_count=1)
with measure_gds('one-antenna-plan') as counter:
    plan = GdsScheduler().plan(intent)
assert plan.status == 'FEASIBLE'
assert plan.diagnostics['check_level'] == 'dynamics'
work = counter.result()
assert work['compiled_problems'] >= 1
assert work['native_solver_invocations'] >= 1
assert work['native_solver_invocations'] == plan.diagnostics['gds_counters']['native_solver_invocations']
print('Вызовов поиска:', work['native_solver_invocations'])
print('Повторных стартов:', work['actual_restarts'])
```

### Как интерпретировать исход

| Данные результата | Значение |
| --- | --- |
| `status='FEASIBLE'` | Полный кандидат прошёл выполненную проверку; её уровень и допущения читаются отдельно |
| `diagnostics['gds_feasible']` | Допустимость по результату самого GDS |
| `diagnostics['stop_reason']` | Фактическая причина остановки поиска |
| `violations` | Нарушения конкретного кандидата |
| `GDS_DOMAIN_EMPTY` | Обязательная цель не имеет размещения в подготовленной постановке |
| `status='TIMEOUT'` | В частности, GDS не подтвердил результат в бюджете, хотя последующая проверка частного кандидата могла не найти нарушения |

`INFEASIBLE` у найденного кандидата не является доказательством, что никакое
расписание этой физической программы невозможно. Пустая область на выбранной
сетке также не исключает решения после содержательного изменения окон,
состава программы или временного разрешения.

`check(schedule, twin=..., revalidate_block_configuration=False, dynamics=True)`
делегирует проверку общему проверяющему модулю. Для обычной работы удобнее
`planner.check(schedule)`, который выбирает модель из профиля. Присвоение
строки статуса вручную не создаёт подтверждения допустимости.

## `repair` — исправление по обратной связи

```python
repair(
    schedule, feedback, *, window_s=None, goal_ids=None,
    revalidate_block_configuration=False, quantum_s=None,
)
```

`feedback` имеет тип `DynamicConstraintFeedback` и может содержать
`realized_durations` — требуемые физические длительности по ID целей.
Для свободной цели используется не меньшее из прежнего и измеренного
значений. Если обратная связь требует удлинить защищённое действие,
возникает `LOCKED_PLAN`; оно не переписывается молча.

Свободные автоматически созданные перенаведения и удержания строятся
заново. Цели и защищённые действия сохраняются. Новое расписание получает
`parent_ref` исходного и описание выполненного исправления в
`diagnostics['repair_receipt']`.

Через `MissionPlanner.repair` обратную связь можно не передавать:
операция использует имеющиеся сведения текущей версии. Самостоятельный
пример намеренно портит время действия, затем возвращает его в допустимую
программу:

<!-- example: runnable repair_outside_horizon -->
```python
from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import MissionProject
from mission_planner.scenarios.antenna.antennaarray import demo_intent

intent = demo_intent(scan_count=1)
project = MissionProject(name='repair-example')
project.add_item(intent)
planner = MissionPlanner(project)
original = planner.schedule(intent)
draft = planner.edit(original, changes=[{
    'action_id': original.actions[0].name,
    'patch': {'start_s': intent.scenario.horizon_s + 1},
}])
rejected = planner.check(draft)
assert rejected.status == 'INFEASIBLE'
repaired = planner.repair(rejected)
assert repaired.status == 'FEASIBLE'
assert all(action.get_end_s() <= intent.scenario.horizon_s for action in repaired.actions)
assert original.status == 'FEASIBLE'
```

## Локальное окно `PlanningWindow`

`window_s=[start, end]` ограничивает переменные поиска. Исходная эпоха,
предыдущие действия и причинное состояние аппарата или антенн сохраняются.
При необходимости передаются `goal_ids`; без них выбираются подходящие
свободные действия внутри окна.

`PlanningWindow.prepare(schedule, start_s, end_s, goal_ids=None, quantum_s=None)`
проверяет границы и формирует внутренний контекст для `compile` и `plan`.
`quantum_s` должен быть не меньше базового кванта и кратен ему. Границы
лежат на этой сетке и внутри горизонта. Окно не может разрезать действие,
исключить нужное предшествующее перенаведение или начинаться в
зафиксированном прошлом.

`local_goals()` возвращает выбранные цели вместе с неподвижными целями
внутри окна. `prefix()` строит предшествующий план в исходных координатах
времени. `boundary_limits(goal_id)` учитывает предшествования через границы
окна. Этот контекст не является самостоятельным доказательством исполнения.

<!-- example: runnable local_gds_repair_preserves_prefix -->
```python
from mission_planner.domain import DynamicConstraintFeedback
from mission_planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler
from mission_planner.scenarios.antenna.antennaarray import demo_intent

intent = demo_intent(scan_count=2)
scheduler = GdsScheduler()
plan = scheduler.plan(intent)
assert plan.status == 'FEASIBLE'
first, second = sorted(plan.actions, key=lambda action: action.start_s)
fixed_record = first.to_dict()
repaired = scheduler.repair(plan, DynamicConstraintFeedback(name='no-duration-change'),
    window_s=[first.get_end_s(), intent.scenario.horizon_s], goal_ids=[second.goal_id])
assert repaired.status == 'FEASIBLE'
assert next(action for action in repaired.actions if action.name == first.name).to_dict() == fixed_record
print('Сохранённое действие:', first.name)
print('Окно поиска, с:', repaired.diagnostics['search_window_s'])
```

Увеличение длительности цели за пределами выбранного окна вызывает
`WINDOW_FEEDBACK_OUTSIDE`: окно нужно расширить до затронутой цели.
Результат локального поиска проверяется вместе с сохранённой частью,
а не как независимая новая миссия с нулевым начальным состоянием.

## Динамические ресурсные предпочтения

`network_weight_provider(...)` — точка подключения внешней функции мягких
весов. В базовом классе при заданных `scheduling_preferences` она использует
предметную модель ресурсных предпочтений аппарата. В структурном режиме
такая физическая оценка не подставляется.

`install_network_weights(problem, provider, version=...)` подключает
функцию `(compiled, state) -> gds.NetworkWeights`. `provider=None`
ничего не добавляет. Функция должна явно обрабатывать промежуточную таблицу
выбора, где на цель может приходиться ноль или несколько активных вариантов.
Такую таблицу нельзя автоматически исполнить как готовый план.

Модель предпочтений определяет единицы, нормировки и используемый прогноз
L3. Общий соединительный модуль не создаёт собственных физических расходов
и не заменяет неизвестные показатели числом. Ошибка внешней функции
прерывает поиск с диагностикой.

## Счётчики: что было действительно рассчитано

`plan` и `repair` сохраняют `diagnostics['gds_counters']`, включая работу
вложенных и отвергнутых вариантов. Результат содержит:

| Поле | Смысл |
| --- | --- |
| `compiled_problems`, `compilation_failures` | Число подготовок задачи и их отказов |
| `native_solver_invocations`, `native_solver_failures` | Вызовы решателя и исключения |
| `network_starts`, `actual_restarts`, `network_steps` | Фактические старты, повторы после первого и шаги сети |
| `min_conflicts_calls`, `repair_steps` | Вызовы и шаги локального исправления |
| `operation_provider_calls`, `transition_provider_calls` | Обращения к функциям операций и переходов |
| `model_calls`, `model_cache_hits` | Реальные обращения к внешней модели длительности и повторное использование её ответа |
| `configured_restart_limits` | Частоты заданных лимитов; не фактические перезапуски |
| `complete`, `unavailable`, `last_native_failure` | Полнота измерения работы и сведения о последнем сбое |

`measure_gds(scope)` объединяет фактические события внутри блока `with`.
`SearchCounters.result()` возвращает накопленный словарь.
`sum_gds(outcomes)` суммирует **неперекрывающиеся** результаты вида
`{'gds': counters}`. Нельзя сложить вложенный отчёт и уже включающий его
внешний отчёт: это будет повторный учёт одной работы.

`count_gds` вызывается в местах реальных событий, `unavailable` отмечает
неизмеренное поле, `measured_search` добавляет сводку к результату метода.
`ProblemAudit.compile/solve` используют публичную диагностику GDS и дельты
повторного использования результатов. После исключения доступная работа
сохраняется, а недоступные числа остаются `None`. Повторный вызов симулятора
ради восстановления счётчиков не выполняется.

Счётчики полезны для сравнения стоимости алгоритмов. Они не измеряют
физическую точность, чувствительность приёмника или качество изображения.

Исходники: [подключение GDS](../../../src/mission_planner/plugins/scheduler/optimization/gds_adapter.py),
[локальное окно](../../../src/mission_planner/plugins/scheduler/window.py),
[сводка работы](../../../src/mission_planner/plugins/scheduler/optimization/statistics.py),
[динамические веса](../../../src/mission_planner/plugins/scheduler/optimization/network_preferences.py).
