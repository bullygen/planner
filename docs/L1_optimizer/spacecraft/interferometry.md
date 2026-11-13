# Выбор параметров сеанса космической РСДБ

Внешний поиск L1 задаёт программу наблюдения: сколько раз наблюдать источник,
как долго удерживать наведение, какой интервал оставить между экспозициями,
какой режим приёмников использовать и в каком порядке пройти источники.
Ответом L1 является новая постановка опыта. Время перенаведения, допустимость
расписания и научный результат определяются следующими слоями.

`DecisionCodec.decode` копирует исходный `ExperimentIntent`; предметные
обработчики согласованно меняют его цели и ограничения. Алгоритмы поиска,
критерии и сохранение оценок описаны в [общем руководстве L1](../optimization/search.md).
Здесь рассматривается физический смысл переменных КРСДБ.

## Пачка наблюдений и её идентификатор

Пачка — упорядоченные научные сканы одного источника с обслуживанием
перед каждым сканом и калибровкой после каждой полной тройки.
Калибровка также имеет собственное обслуживание. Между разными направлениями
L2 добавляет подтверждённые SOAP переходы; фиксированное время поворота
в описание пачки не подставляется.

Все цели связаны полем `batch_anchor_goal_id`: это имя первого **научного**
скана, а не имя обслуживания или источника. Его передают как `goal_id`
переменной пачки. Научные сканы имеют последовательные `scan_index` от нуля.
Число научных сканов, калибровок и общее число целей связаны:

$$
N_{\mathrm{cal}}=\left\lfloor\frac{N}{3}\right\rfloor,
\qquad N_{\mathrm{goals}}=2\left(N+N_{\mathrm{cal}}\right).
$$

Это счёт целей, созданных `scan_batch`; автоматически найденные переходы
и другие действия миссии сюда не включены. Остаток из одного или двух
научных сканов не создаёт дополнительной калибровки полной тройки.
Правило последовательности само по себе не устанавливает точность
фазовой или амплитудной калибровки.

<!-- example: runnable svlbi_batch_inventory -->
```python
from collections import Counter
from mission_planner.scenarios.svlbi import demo_intent

intent = demo_intent(scan_count=6, service_s=1)
counts = Counter(goal.kind for goal in intent.goals.get_items())
anchor = next(goal.name for goal in intent.goals.get_items()
              if goal.kind == 'science_scan')
assert counts == {'science_scan': 6, 'calibration_scan': 2, 'service_scan': 8}
assert all(goal.parameters['batch_anchor_goal_id'] == anchor
           for goal in intent.goals.get_items())
print('Первая научная цель:', anchor)
print(dict(counts))
```

Пример только создаёт входы. `demo_intent` содержит синтетические источники,
станции и ресурсные коэффициенты. У его целей точные учебные окна.
Для поиска длительностей или порядка нужно явно задать подходящие окна,
а также согласовать горизонт с доступностью станций и входами аппарата.

## Виды переменных

| `kind` | Тип и область | Что изменяется |
| --- | --- | --- |
| `svlbi_scan_count` | `int`, внутри исходного пула, минимум 1 | Начальная часть сканов и её служебная цепочка |
| `svlbi_scan_duration` | `float` или `int`, от 10 до 300 с | Общая экспозиция научных сканов |
| `svlbi_gap_duration` | `float` или `int`, неотрицательные секунды | Точный интервал от конца скана до начала следующего |
| `svlbi_receiver_mode` | `int`, индекс в `choices` | Полосы, потоки записи, мощности и обслуживание |
| `svlbi_batch_priority` | `float`, `bounds=[0, 1]` | Положение целой пачки в группе `order_id` |

Каждая запись содержит `goal_id` и `bounds=[lower, upper]` с конечными
границами; нижняя строго меньше верхней. Для количества и режимов
обязательно `type='int'`. Постоянный параметр задаётся в самом сценарии,
без вырожденного диапазона поиска.

Одна величина пачки имеет одного владельца: нельзя одновременно задавать
общую `svlbi_scan_duration` и отдельную `duration` того же научного скана.
Режим приёмников несовместим с независимым изменением длительности
его обслуживания.

## Число сканов: `SvlbiBatchCount`

Выбор числа сохраняет начало исходной последовательности. Он не выбирает
произвольное подмножество и не создаёт сканов сверх объявленного пула.
При сокращении с шести до четырёх остаются первая калибровка и её
обслуживание; вторая удаляется вместе с ненужными обслуживаниями.
Четвёртый скан больше не ссылается на удалённую калибровку.

Удаляются только распознанные автоматически созданные ограничения этой
цепочки. Пользовательская ссылка на потенциально удаляемую цель вызывает
`DECISION_REFERENCED_GOAL`, а конфликт с другой переменной — `DECISION_INVALID`.
Критическую цель удалять нельзя. Все цели изменяемой пачки должны быть
обязательными: её состав задаётся количеством, а не независимыми `optional`.

После декодирования `decisions['svlbi_batch_counts'][anchor]` содержит
`count`, размер исходного пула `pool_size`, число калибровок, списки
оставленных и удалённых целей. Окна сеанса и предпочтительные начала
очищаются от удалённых ссылок. Имеющееся начальное расписание теряет
подтверждение и должно снова пройти L2.

<!-- example: runnable svlbi_count_and_timing -->
```python
from mission_planner.domain import TimeWindow
from mission_planner.plugins.outer.optimization.nsga import DecisionCodec
from mission_planner.scenarios.svlbi import demo_intent

intent = demo_intent(scan_count=6)
for goal in intent.goals.get_items():
    goal.windows = [TimeWindow(name='free', start_s=0,
                              end_s=intent.scenario.horizon_s)]
anchor = next(g.name for g in intent.goals.get_items() if g.kind == 'science_scan')
variables = [
    {'kind': 'svlbi_scan_count', 'goal_id': anchor, 'type': 'int', 'bounds': [1, 6]},
    {'kind': 'svlbi_scan_duration', 'goal_id': anchor, 'bounds': [10, 20]},
    {'kind': 'svlbi_gap_duration', 'goal_id': anchor, 'bounds': [2, 30]},
]
variant = DecisionCodec(intent, variables).decode([4, 12, 16])
scans = [g for g in variant.goals.get_items() if g.kind == 'science_scan']
calibrations = [g for g in variant.goals.get_items() if g.kind == 'calibration_scan']
assert len(scans) == 4 and len(calibrations) == 1
assert all(g.duration_s == 12 for g in scans)
assert calibrations[0].duration_s == 10  # экспозиция калибратора отдельная
assert 'calibration_goal_id' not in scans[-1].parameters
assert len(intent.goals.get_items()) == 16  # исходная задача не изменена
print(variant.decisions['svlbi_batch_counts'][anchor])
```

Здесь проверена структура новой задачи. Даже когда сумма длительностей
помещается в горизонт, переходы, запись и энергетика требуют расчёта.

## Экспозиция и пауза: `SvlbiBatchTiming`

Общая экспозиция меняет только научные сканы, не калибратор или обслуживание.
Для последовательных научных сканов действует:

$$
t_{i+1}^{\mathrm{start}}-t_i^{\mathrm{end}}=T_{\mathrm{off}},
\qquad t_i^{\mathrm{end}}=t_i^{\mathrm{start}}+T_{\mathrm{on}}.
$$

`svlbi_gap_duration` создаёт жёсткое условие с одинаковыми `min_gap_s`
и `max_gap_s`. Это не ожидание, добавляемое к служебным действиям.
Внутри интервала должны поместиться обслуживание следующего скана,
а на границе тройки — калибровка, её обслуживание и нужные повороты.
Недостаточная пауза делает вариант недопустимым.

Интервал от начала первого до конца последнего научного скана:

$$
T_{\mathrm{span}}=N T_{\mathrm{on}}+(N-1)T_{\mathrm{off}}.
$$

Сюда не входят обслуживание до первого скана и завершающая калибровка
после последней полной тройки. Поэтому это не полное время занятия аппарата.
Увеличение экспозиции само по себе не доказывает улучшение изображения:
необходимы выполненные измерения и оценивание L4.

При совместном выборе количества и паузы вариант с одним сканом сохраняет
паузу как `INACTIVE`, с объяснением в `l1_variable_activity`.
У одного скана нет измеримого межсканового интервала. При объявлении паузы
исходная пачка должна содержать хотя бы два научных скана.

<!-- example: runnable svlbi_inactive_gap -->
```python
from mission_planner.plugins.outer.optimization.nsga import DecisionCodec
from mission_planner.scenarios.svlbi import demo_intent

intent = demo_intent(scan_count=3)
anchor = next(g.name for g in intent.goals.get_items() if g.kind == 'science_scan')
codec = DecisionCodec(intent, [
    {'kind': 'svlbi_scan_count', 'goal_id': anchor, 'type': 'int', 'bounds': [1, 3]},
    {'kind': 'svlbi_gap_duration', 'goal_id': anchor, 'bounds': [2, 20]},
])
variant = codec.decode([1, 12])
state = variant.decisions['l1_variable_activity'][1]
assert state['status'] == 'INACTIVE' and state['reason']
assert not any(rule.get('generated_svlbi_gap')
               for rule in variant.scenario.config['constraints'])
print(state['reason'])
```

У ограничения паузы есть `approval_state`: `draft`, `reviewed` или
`released`. В сценарии с `sandbox=False` требуется `released`.
Это согласование входного условия, не результат проверки SOAP.

## Режим приёмников: `SvlbiReceiverMode`

Режим из `scenario.config['receiver_modes']` — явный набор физических
входов. Выбор индекса одновременно меняет научные сканы, калибровки
и обслуживания выбранной пачки.

| Поле режима | Смысл |
| --- | --- |
| `bands` | Имена включённых групп из `receiver_bands` |
| `recording_streams` | Цифровые потоки с полосой `band` и маршрутом по накопителям |
| `additional_power_w` | Дополнительная мощность сканов, Вт |
| `service_power_w` | Дополнительная мощность обслуживания, Вт |
| `service_duration_s` | Длительность обслуживания, не менее 1 с |
| `provenance` | Непустое описание происхождения параметров |
| `label` | Необязательное понятное название |

Для потока с вещественными отсчётами скорость записи в байтах в секунду:

$$
R=\frac{f_s\,b\,n}{8}.
$$

Частота отсчётов задана в Гц, разрядность — в битах на отсчёт,
число потоков — безразмерное целое. `group_fractions` распределяет
поток между накопителями. Радиочастота наблюдения и ширина полосы сами
по себе не задают скорость записи. Другие представления отсчётов описаны
в [контракте цифровых потоков](../../L3_simulator/spacecraft/storage.md).

Режим проверяется относительно схемы накопителей и модели мощности
форматера. Дополнительная мощность не подменяет базовую нагрузку аппарата
или отдельно рассчитанную мощность форматера. При подключённой общей шине
записи пересчитывается её потребность. Пустой список потоков освобождает
потребность записи; научный режим `visibility` требует непустой записи.

Следующий блок выполняется из корня репозитория. Учебный файл создаёт два
полных режима и не запускает поиск при импорте.

<!-- example: runnable svlbi_receiver_selection -->
```python
from runpy import run_path
from mission_planner.plugins.outer.optimization.nsga import DecisionCodec
from mission_planner.plugins.twin.spacecraft.spacecraft_resources import recording_rates

helper = run_path('tutorials/scenarios/07_svlbi_receiver_modes.py')
intent, search = helper['inputs']()
variant = DecisionCodec(intent, search['variables']).decode([1])
scan = next(g for g in variant.goals.get_items() if g.kind == 'science_scan')
rates = recording_rates(scan.parameters['recording_streams'], 7)
assert scan.parameters['receiver_mode'] == 'high'
assert scan.parameters['bands'] == ['GP4']
assert sum(rates) == 4e9  # байт/с, не радиочастота
assert all(not g.parameters.get('recording_streams')
           for g in variant.goals.get_items() if g.kind == 'service_scan')
print('Скорости по накопителям, байт/с:', rates)
```

Для каталожного калибратора нужен собственный
`contracts[source_id]['receiver_modes'][mode]`: полосы, потоки,
дополнительная мощность и происхождение. Можно переопределить длительность,
окна, крен и допуск относительно общего контракта калибратора.
Данные научного источника не используются как запасной контракт.

Если включён L4, выбранные полосы должны иметь научную конфигурацию.
Без научной генерации можно оптимизировать расписание, запас батареи
и другие инженерные показатели. Настройка приёмника сама не включает
ARIADNA или построение изображения.

## Порядок целых пачек: `SvlbiBatchOrder`

Для каждой пачки группы задаётся переменная `svlbi_batch_priority` с одним
`order_id`. В группе нужны хотя бы две разные пачки. Меньшее значение
ставит пачку раньше; при совпадении порядок определяется именем первой
научной цели. Это ключ перестановки, не научная ценность источника.

После выбора количества сканов создаётся условие: последнее действие
предыдущей пачки завершается до первого обслуживания следующей.
Источник движется вместе со своей калибровкой и обслуживанием.
Физические параметры, окна и координаты сохраняются. Несовместимые окна
могут запретить предложенный порядок.

Числовые ключи заменяются нормированными местами в последовательности:

$$
r_j=\frac{j}{M-1},\qquad j=0,\ldots,M-1.
$$

Одинаковые перестановки имеют одинаковое представление независимо от
первоначальных дробных ключей. Имена пачек записываются в
`scenario.config['svlbi_batch_order'][order_id]['anchors']`, состав —
в `goal_ids`, источники — в `decisions['svlbi_target_sequence'][order_id]`.

<!-- example: runnable svlbi_batch_permutation -->
```python
from mission_planner.domain import TimeWindow
from mission_planner.plugins.outer.optimization.nsga import DecisionCodec
from mission_planner.scenarios.svlbi import demo_intent, scan_batch

intent = demo_intent(scan_count=1)
first = next(g for g in intent.goals.get_items() if g.kind == 'science_scan')
second, rules = scan_batch(first.target_id, 'synthetic-calibrator',
    scan_count=1, scan_duration_s=10, service_s=2, calibration_duration_s=10,
    window_start_s=0, window_end_s=intent.scenario.horizon_s, bands=['GP3'],
    routine_parameters=first.parameters, calibration_parameters=first.parameters,
    service_parameters={'additional_power_w': 20}, batch_id='second-batch')
for goal in second.get_items():
    intent.goals.add(goal)
intent.scenario.config['constraints'].extend(rules)
for goal in intent.goals.get_items():
    goal.windows = [TimeWindow(name='free', start_s=0,
                              end_s=intent.scenario.horizon_s)]
anchors = [first.name, 'second-batch:science-0']
variables = [{'kind': 'svlbi_batch_priority', 'order_id': 'program',
              'goal_id': anchor, 'type': 'float', 'bounds': [0, 1]}
             for anchor in anchors]
variant = DecisionCodec(intent, variables).decode([0.8, 0.2])
selected = variant.scenario.config['svlbi_batch_order']['program']['anchors']
assert selected == list(reversed(anchors))
assert variant.decisions['svlbi_batch_priorities']['program'] == {
    anchors[1]: 0, anchors[0]: 1}
print('Порядок пачек:', selected)
```

Здесь две пачки одного учебного направления показывают только перестановку.
Горизонт не расширен под удвоенную программу; пример не утверждает её
выполнимость и не измеряет выигрыш от смены источников.

Пачка может принадлежать только одной группе порядка. При повторном поиске
состав существующей группы сохраняется. Для `sandbox=False` все её
переменные требуют одинакового `approval_state='released'`.

## Получение фактического результата

`decode` не вызывает L2–L4. Полную выбранную цепочку выполняет
`MissionPlanner.evaluate(intent)`. При выключенной науке результат содержит
инженерные критерии; отсутствие модели не превращается в нулевую ошибку
задержки или идеальное изображение.

<!-- example: runnable svlbi_actual_count -->
```python
from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import MissionProject
from mission_planner.plugins.outer.optimization.nsga import DecisionCodec
from mission_planner.scenarios.svlbi import demo_intent

intent = demo_intent(scan_count=2)
anchor = next(g.name for g in intent.goals.get_items() if g.kind == 'science_scan')
codec = DecisionCodec(intent, [{'kind': 'svlbi_scan_count', 'goal_id': anchor,
                               'type': 'int', 'bounds': [1, 2]}])
variant = codec.decode([1])
project = MissionProject(name='one-svlbi-scan')
project.add_item(variant)
evaluation = MissionPlanner(project).evaluate(variant)
assert evaluation.feasible
assert codec.repaired([1], evaluation).tolist() == [1]
assert evaluation.objectives['scheduled_time'] == 10
print(evaluation.objectives, evaluation.objective_units)
```

Пример требует установленной SOAP и выполняет настоящий расчёт короткого
синтетического сеанса. При недоступной модели следует прочитать ошибку
установки, а не заменять её фиктивным исполнением.

`repaired` проверяет фактический результат: вся выбранная пачка должна
сохраниться, длительности и паузы должны быть едиными, физический режим
должен совпадать с именем, порядок — с выбранной перестановкой.
Нарушения дают `REPAIRED_DECISION_MISSING` или предметную ошибку порядка.
Для одного скана неактивная пауза остаётся запрошенным числом
с отдельным признаком неприменимости.

## Защищённые действия и основные ошибки

Обработчики запрещают изменение пачки, затрагивающее `locked_actions`,
цели составного блока, закреплённые действия начального расписания или
прошлое до `past_until_s`. `LOCKED_PLAN` означает запрет изменения истории,
а не физическую невозможность нового наблюдения.

| Код | Что проверить |
| --- | --- |
| `DECISION_INVALID` | Первую научную цель, тип, границы и отсутствие конкурирующих переменных |
| `DECISION_BATCH_INVALID` | Взаимные ссылки обслуживания, полные тройки, отсутствие лишних целей |
| `DECISION_REFERENCED_GOAL` | Пользовательские ссылки на потенциально удаляемые цели |
| `RECEIVER_MODE_INVALID` | Физические поля, накопители, полосы и контракт калибратора |
| `CONSTRAINT_UNRELEASED` | Согласование жёстких условий вне sandbox |
| `REPAIRED_DECISION_MISSING` | Полноту и согласованность фактической цепочки L2 |

`batch_members(context, spec, allow_single_gap=False)` возвращает цели пачки
и отдельно научные сканы по индексам. `require_unprotected(intent, members)`
проверяет запреты редактирования. `groups(variables)` собирает переменные
порядка по `order_id`. Для обычного использования достаточно `DecisionCodec`:
отдельный вызов `apply` не выполняет заключительные согласования состава.

Исходники: [длительности и паузы](../../../src/mission_planner/plugins/outer/svlbi_decisions.py),
[количество](../../../src/mission_planner/plugins/outer/svlbi_structure.py),
[режимы](../../../src/mission_planner/plugins/outer/svlbi_receivers.py),
[порядок](../../../src/mission_planner/plugins/outer/svlbi_order.py).
Далее: [цепочка L2](../../L2_scheduler/spacecraft/observations.md),
[видности и изображение](../../L4_science/spacecraft/interferometry.md),
[примеры Python](../../TUTORIALS.md).
