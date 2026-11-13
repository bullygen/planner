# Общий многокритериальный поиск

L1 меняет параметры опыта и сравнивает результаты полной выбранной цепочки
L2–L4. Для одного варианта строится расписание, проверяется исполнение
и при необходимости рассчитываются научные измерения. Сам оптимизатор
не содержит модели антенны, орбиты, батареи или яркости источника.
Физический смысл задают сценарий, выбранные модели и определения критериев.

Результат многокритериального поиска — набор компромиссов. Уменьшение
времени переходов, увеличение полезной экспозиции и снижение ошибки
оценивания могут требовать разных решений. Программа не складывает их
автоматически в один произвольный «научный балл».

## Объявление критериев

Каждая запись `scenario.config['objectives']` содержит уникальный `name`,
источник `source`, имя `metric`, направление `min`/`max` и `unit`.
`objective_units(scenario)` проверяет эти объявления до расчёта.
Единица результата должна быть объявлена вычислившим его модулем и
совместима с запрошенной; отсутствие единицы не восполняется названием поля.

| `source` | Откуда получается число |
| --- | --- |
| `planning` | Показатели размещённых действий, например время и состав программы |
| `execution` | Подтверждённые действия и сводные показатели L3 |
| `telemetry` | Минимум или максимум поля телеметрии; обязателен `reduction='min'` либо `'max'` |
| `science` | Метрика научного оценивателя L4 |
| `robustness` | Показатель оценки неопределённости; для интервала можно явно выбрать `bound='lower'` либо `'upper'` |

Научная цель требует пары `observation`/`science`. Один научный движок без
второго даёт `SCIENCE_PROFILE_INCOMPLETE`; научная цель при выключенном L4
— `SCIENCE_REQUIRED`. Если выбранный источник не выдал метрику, её чтение
даёт `OBJECTIVE_UNAVAILABLE`, а не нулевое значение. Некоторые научные
протоколы раньше возвращают неподтверждённый вариант с явной причиной:
например, когда не достигнут заданный порог информации ПВЗ.

<!-- example: runnable objective_unit_conversion -->
```python
import math
from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import MissionProject
from mission_planner.scenarios.antenna.antennaarray import demo_intent

intent = demo_intent(scan_count=1)
intent.scenario.config['objectives'] = [
    {'name': 'exposure', 'source': 'planning', 'metric': 'scheduled_time_s',
     'direction': 'max', 'unit': 'min'},
    {'name': 'motion', 'source': 'execution', 'metric': 'total_slew_path_deg',
     'direction': 'min', 'unit': 'deg'},
]
project = MissionProject(name='objective-units')
project.add_item(intent)
result = MissionPlanner(project).evaluate(intent)
assert result.feasible
assert math.isclose(result.objectives['exposure'], 25/60)
assert result.objective_units == {'exposure': 'min', 'motion': 'deg'}
print(result.objectives)
```

Критерий в минутах и тот же критерий в секундах описывают одну физическую
величину. Их численные значения преобразуются; единица не становится
скрытым коэффициентом важности относительно другого критерия.

## `DecisionCodec(intent, variables, handlers=None)`

Для целей, подготовленных из общего состава, действует отдельный маршрут
ниже: изменения задаются в исходных наблюдениях и физических входах.
Прямая правка подготовленной цели нарушает её связь с составом и отклоняется.

Для внешнего алгоритма операция `planner.optimize` принимает его собственные
настройки в `parameters`. Они проверяются по схеме выбранного вычислителя;
у встроенного поиска это `generations` и `population`, у другого пакета
могут быть иные имена. Подробный пример отдельного адаптера SciPy находится
в [руководстве внешнего оптимизатора](../external.md).

Кодек создаёт задачу по числовому вектору. `variables` — непустой список
описаний с `kind` и `bounds=[lower, upper]`; границы конечны и нижняя
строго меньше верхней. `type` по умолчанию равен `float`, для дискретного
индекса используется `int`.

| `kind` | Дополнительное поле | Что меняется |
| --- | --- | --- |
| `preferred_start` | `goal_id` | Предпочтительное начало цели, с; окончательное время выбирает L2 |
| `duration` | `goal_id` | Длительность цели, с |
| `config` | `path` | Существующее числовое поле `scenario.config` |
| `decision` | `path` | Существующее поле `intent.decisions` |
| `block_start` | `placement_id` | Начало составного блока с учётом его разрешённой области и сетки |
| Предметные виды | Поля их обработчика | Например, источник и состав [антенной сети](../antenna/network.md) или параметры КРСДБ |

`assign_path(container, path, value)` изменяет существующее поле по списку
ключей и индексов. Она не выполняет текст пути как Python-код и не создаёт
произвольную новую ветвь настроек. Допустимость нового физического значения
проверяет соответствующий модуль.

`decode(vector)` проверяет форму и конечность чисел, копирует задачу и
применяет изменения. Целочисленные значения округляются, перемещение блока
согласуется с сеткой и ограничениями. Предметные преобразования после
обычных присваиваний могут совместно согласовать состав целей.
Границы задают область поиска; прямой вызывающий код также должен передавать
вектор своей постановки, а не использовать декодирование как обрезку
произвольных значений.

Разные числовые предложения могут дать одно и то же описание задачи,
например после округления индекса. Такое совпадение не должно заставлять
повторять дорогую физическую оценку только из-за разных технических имён.

### `repaired(vector, evaluation)` — что реально исполнил L2

L2 может сдвинуть предпочтительное начало, подобрать срок или восстановить
допустимое размещение блока. `repaired` возвращает соответствующий
числовой вектор фактического результата. Если он вышел за заявленные
границы L1, возникает `REPAIRED_DECISION_OUTSIDE_BOUNDS`: результат не
обрезается к границе с сохранением чужих физических показателей.
Для недопустимого результата сохраняется исходное предложение.

<!-- example: runnable decoded_and_repaired_start -->
```python
from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import MissionProject
from mission_planner.plugins.outer.optimization.nsga import DecisionCodec
from mission_planner.scenarios.antenna.antennaarray import demo_intent

intent = demo_intent(scan_count=1)
variable = {'kind': 'preferred_start', 'goal_id': 'scan-0', 'bounds': [60, 75]}
codec = DecisionCodec(intent, [variable])
variant = codec.decode([70.1])
project = MissionProject(name='repaired-start')
project.add_item(variant)
evaluation = MissionPlanner(project).evaluate(variant)
assert evaluation.feasible
actual = codec.repaired([70.1], evaluation)
assert actual[0] == evaluation.schedule.actions[0].start_s
assert actual[0] % intent.scenario.time_quantum_s == 0
assert 'preferred_starts_s' not in intent.decisions
print('Запрошено и размещено, с:', 70.1, actual[0])
```

`CandidateIntents(codec, vectors)` даёт последовательность таких задач
для предварительного отбора. Отдельная задача создаётся при обращении
по индексу; весь набор копий физического снимка заранее не накапливается.

## `EvaluationCache` — повторная оценка одинакового входа

```python
EvaluationCache(root, *, versions=None, input_provider=None)
cache.evaluate(intent, evaluator)
```

Возвращается `(PlanEvaluation, key)`. При совпадении задачи, версий и
существенных входов читается сохранённая оценка с проверкой целостности.
При первом обращении вызывается `evaluator(intent)` и результат сохраняется.
Типовой оцениватель — `planner.evaluate`.

По умолчанию используются описание программной среды и объявленные
внешние входы задачи. При собственном оценивателе нужно явно включить
его существенные зависимости в `versions` и `input_provider`.
Если вызываемый объект объявляет метод `evaluation_inputs(intent)`, кэш
использует его вместо `input_provider`. Так поиск по общему составу проверяет
внешние файлы закреплённых физических моделей, хотя сам численный вектор L1
ещё не является готовой программой наблюдений.
Неучтённое внешнее состояние не становится известным этому механизму
автоматически. Во время серии исходные настройки и данные должны
оставаться согласованными.

Входы проверяются до и после вычисления. Их изменение даёт
`EVALUATION_INPUT_CHANGED`; повреждённая сохранённая оценка —
`CACHE_CORRUPTED`. Результат любого оценивателя проверяется также через
`checked_evaluation`: у допустимого варианта должны быть все объявленные
критерии с совместимыми единицами.

<!-- example: runnable reuse_identical_evaluation -->
```python
from tempfile import TemporaryDirectory
from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import MissionProject
from mission_planner.plugins.outer.optimization.nsga import EvaluationCache
from mission_planner.scenarios.antenna.antennaarray import demo_intent

intent = demo_intent(scan_count=1)
project = MissionProject(name='repeated-input')
project.add_item(intent)
planner = MissionPlanner(project)
calls = []
def evaluate(candidate):
    calls.append(candidate.name)
    return planner.evaluate(candidate)

with TemporaryDirectory() as directory:
    cache = EvaluationCache(directory)
    first, first_key = cache.evaluate(intent, evaluate)
    repeated, repeated_key = cache.evaluate(intent, evaluate)
    assert first.feasible and repeated.feasible
    assert first_key == repeated_key
    assert len(calls) == 1
    assert first.objectives == repeated.objectives
```

Смена случайного зерна является сменой входа, если она меняет эксперимент.
Повторно используемая оценка не является новой независимой реализацией шума.
Ключи и служебные отпечатки сравнивает программа; вручную читать их не нужно.

## `OuterOptimizer.optimize(...)`

```python
OuterOptimizer(version_provider=None, decision_handlers=None).optimize(
    intent, variables, evaluator, directory, *,
    generations=10, population=24, mode='pareto', objective_names=None,
    control=None, progress=None, candidate_selector=None, selector_contract=None,
    offspring_multiplier=1, candidate_selector_archive=False,
)
```

Класс подключён в приложении как `outer='nsga'`. `validate_budgets` требует
целые `generations >= 1` и `population >= 4` до выделения поисковых массивов.
При одном критерии используется генетический алгоритм GA, при двух или трёх
— NSGA-II, при большем числе — NSGA-III с опорными направлениями.
Все они вызывают переданный оцениватель; физические модели не заменяются
внутренней формулой оптимизатора.

`mode='pareto'` ищет компромиссный фронт. `mode='extrema'` запускает отдельный
поиск для каждого критерия; эти отдельные экстремумы не обязаны относиться
к одному совместно лучшему расписанию. Низкоуровневый режим `single`
используется для отдельной цели. В общем API
`MissionPlanner.optimize` возвращается `OptimizationResult`.

Для сравнения все координаты переводятся к минимизации:

$$
f_j(x)=\begin{cases}
J_j(x),&\text{если критерий минимизируется},\\
-J_j(x),&\text{если критерий максимизируется}.
\end{cases}
$$

Доминирование означает

$$
f_j(x)\leq f_j(y)\quad\text{для всех }j,
\qquad f_k(x)<f_k(y)\quad\text{хотя бы для одного }k.
$$

В итоговом `objectives` остаются исходные физические значения и единицы.
Изменение знака используется только в координатах сравнения.
Недопустимые варианты отделяются ограничением алгоритма; их служебные
нулевые координаты в истории не являются нулевыми научными ошибками.
В публикуемый фронт входят только допустимые оценённые варианты.

## Состояние поиска и продолжение

В `directory` сохраняются `checkpoint.json`, отдельные оценки в `evaluations`
и `result.json`. Состояние содержит предложенные и фактически реализованные
векторы, значения критериев, признаки допустимости и ссылки на оценки.
Python-объекты из файла `pickle` для восстановления не загружаются.

При повторном вызове с теми же входами воспроизводятся уже завершённые
дешёвые шаги поиска, а результаты физических расчётов читаются из сохранённых
оценок. Число поколений можно увеличить; уменьшение ниже уже выполненного
числа отклоняется. Смена задачи, критериев, вариантов, размера популяции
или существенных версий даёт `CHECKPOINT_MISMATCH`.
Если генетическая последовательность не воспроизводится, возникает
`REPLAY_DIVERGED`; старые оценки не приписываются другим предложениям.

<!-- example: runnable resume_completed_search_without_new_evaluation -->
```python
from tempfile import TemporaryDirectory
from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import MissionProject
from mission_planner.plugins.outer.optimization.nsga import OuterOptimizer
from mission_planner.scenarios.antenna.antennaarray import demo_intent

intent = demo_intent(scan_count=1)
project = MissionProject(name='search-resume')
project.add_item(intent)
planner = MissionPlanner(project)
variables = [{'kind': 'preferred_start', 'goal_id': 'scan-0', 'bounds': [60, 75]}]
calls = []
def evaluate(candidate):
    calls.append(candidate.name)
    return planner.evaluate(candidate)

with TemporaryDirectory() as directory:
    optimizer = OuterOptimizer()
    first = optimizer.optimize(intent, variables, evaluate, directory,
        generations=1, population=4)
    count = len(calls)
    resumed = optimizer.optimize(intent, variables, evaluate, directory,
        generations=1, population=4)
    assert first['feasible_count'] > 0
    assert len(calls) == count
    assert resumed['front'] == first['front']
    assert resumed['generations'] == 1
```

Пример показывает продолжение уже завершённого короткого бюджета, а не
качество оптимума. Для реального исследования каталог расчёта сохраняют.
`control()` проверяет остановку между шагами и оценками;
`progress({...})` получает сведения о завершённых поколениях.

## Как читать результат поиска

Низкоуровневый `OuterOptimizer` возвращает словарь; общий API помещает его
в `OptimizationResult.results`.

| Поле | Содержимое |
| --- | --- |
| `front` | Недоминируемые допустимые варианты среди реально оценённых |
| `feasible_count` | Число разных допустимых сохранённых оценок |
| `evaluation_count` | Число разных оценённых входов, включая недопустимые |
| `objective_units` | Единицы объявленных критериев |
| `generations` | Число завершённых поколений |
| `engine` | Фактически использованный алгоритм |
| `candidate_selector`, `selector_fallback` | Подключённый предварительный отбор и причина отказа от него, если была |

Элемент `front` содержит `objectives`, `objective_units`, имя расписания
и ссылку на сохранённую оценку. `evaluation_count` не равно автоматически
числу вызовов SOAP: одинаковые входы могут повторно использовать результат,
а один новый вариант может требовать нескольких физических проб.

`history_front(history, initial=())` выделяет фронт из записанной истории
поиска. Учитываются только строки с допустимыми `G`. Предсказания модели
предварительного отбора в эту функцию не подмешиваются как измеренные
критерии.

<!-- example: runnable feasible_history_front -->
```python
from mission_planner.plugins.outer.optimization.nsga import history_front

history = [{'F': [[1, 3], [2, 2], [3, 1], [0, 0]],
            'G': [[0], [0], [0], [1]]}]
front = history_front(history)
assert {tuple(row) for row in front} == {(1, 3), (2, 2), (3, 1)}
```

Последняя строка здесь недопустима и не выигрывает из-за служебных нулей.
Результат поиска относится к исследованному набору; большой фронт сам
по себе не доказывает полноты пространства решений.

## `sensitivity(intent, configurations, evaluator, directory)`

Метод оценивает явно заданные изменения конфигурации. Каждая запись
`configurations` содержит `changes` — список `{'path': [...], 'value': ...}` —
и `regressors`, числовые координаты для последующего описания результатов.
Объявления критериев между вариантами должны оставаться одинаковыми.

Для допустимых результатов строится обычная линейная регрессия
со свободным членом:

$$
J_i\approx\beta_0+\sum_j\beta_j z_{ij},\qquad
\widehat\beta=\mathop{\arg\min}_{\beta}\|X\beta-J\|_2^2.
$$

В `regressions[metric]` сохраняются коэффициенты, ранг, сингулярные числа,
невязки и признак определимости этой регрессии. Доверительные интервалы
коэффициентов здесь не рассчитываются. Единицы коэффициента зависят
от единицы критерия и выбранного регрессора; автоматического физического
закона из набора чисел не возникает.

При `evaluator=planner.evaluate` для каждого варианта заново строится расписание.
Поэтому такая регрессия описывает также реакцию алгоритма расписания
на изменение входа. Она не является частной производной физической
метрики при неизменном расписании и не доказывает причинную связь.

<!-- example: runnable antenna_speed_sensitivity -->
```python
from tempfile import TemporaryDirectory
from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import MissionProject
from mission_planner.plugins.outer.optimization.nsga import OuterOptimizer
from mission_planner.scenarios.antenna.antennaarray import demo_intent

intent = demo_intent(scan_count=1)
intent.scenario.config['objectives'] = [{
    'name': 'slowest_transition', 'source': 'execution',
    'metric': 'max_network_slew_time_s', 'direction': 'min', 'unit': 's',
}]
project = MissionProject(name='speed-sensitivity')
project.add_item(intent)
planner = MissionPlanner(project)
configurations = [{'changes': [{'path': ['stations', 0, 'max_az_speed_deg_s'], 'value': speed}],
                   'regressors': [speed]} for speed in (2.0, 5.0, 10.0)]
with TemporaryDirectory() as directory:
    result = OuterOptimizer().sensitivity(intent, configurations, planner.evaluate, directory)
    assert all(record['feasible'] for record in result['records'])
    fit = result['regressions']['slowest_transition']
    assert fit['rank'] == 2 and fit['identifiable']
    print('Переходы сети, с:', [r['objectives']['slowest_transition'] for r in result['records']])
    print('Коэффициенты локального описания:', fit['coefficients'])
```

Время всей сети определяется самым медленным участником. Изменение скорости
одной антенны может перестать влиять на максимум, когда ограничивающей
становится другая станция. Поэтому линейное описание имеет локальную,
а не универсальную физическую интерпретацию.

## Предварительный отбор обученной моделью

`LearnedOuterOptimizer` использует прогноз только для выбора кандидатов,
которым затем будет выполнена настоящая дорогая оценка L2–L4.
Фронт, фактически исправленные решения и итоговые критерии остаются
результатами обычного `OuterOptimizer`.

В текущем подключении поддержаны `preferred_start` и `duration` в режиме
`pareto`. Для неподдерживаемого вида переменной или режима используется
обычный поиск с причиной в `learned_fallback`. Отсутствие обученной
регрессионной части, неподходящая область входов или недоступные значения
не создают искусственных научных оценок.

Настройки `learned_outer` включают сохранённую модель `model_entry`,
`offspring_multiplier`, `exploration_fraction`, необязательные
`ood_range_tolerance`, `use_pareto_archive`, `objective_preferences`.
`validate_learned_configuration` проверяет множитель от 1 до 32,
долю исследования от 0 до 1 и неотрицательный допуск области входов.
Для сравнения именно обученного отбора требуется множитель не меньше двух
и доля исследования меньше единицы.

`outer_search_contract(configuration, variables, arguments)` описывает
конкретную постановку поиска для проверки допуска модели. Готовность
модели к рабочему применению не переносится автоматически с другой
роли или другого набора параметров поиска.

### `preference_vector` и `rank_predictions`

`preference_vector(preferences, objective_specs)` получает словарь
неотрицательных весов по известным именам критериев; хотя бы один вес
должен быть положительным. Отсутствующие имена получают нулевой вес.
`None` сохраняет обычный отбор по разнообразию внутри фронта.

`rank_predictions(scores, eligible, archive=(), preferences=None)`
принимает список конечных векторов, уже направленных на минимизацию;
`eligible` содержит соответствующие индексы исходных кандидатов. Сначала
выделяются фронты, затем внутри каждого применяется оценка разнообразия
либо явная сумма

$$
s_i=\sum_j w_j f_{ij}.
$$

Веса для такой суммы относятся к обратным единицам критериев. При смене
единиц их нужно изменить согласованно; универсальных физических весов
оптимизатор не назначает. Архив влияет на фронты и разнообразие, но его
старые элементы не выдаются как новые предложения.

<!-- example: runnable prediction_ranking_with_explicit_weights -->
```python
from mission_planner.plugins.outer.optimization.learned_selection import preference_vector, rank_predictions

specs = [{'name': 'time'}, {'name': 'error'}]
weights = preference_vector({'time': 1.0, 'error': 2.0}, specs)
ranked = rank_predictions([[1, 3], [2, 2], [3, 1], [4, 4]],
    eligible=[0, 1, 2, 3], preferences=weights)
assert ranked == [2, 1, 0, 3]
```

Это проверка упорядочивания заданных чисел без загрузки весов модели
или запуска обучения. `screen_candidates` дополнительно проверяет
область входов, размер представления, структурную допустимость и наличие
прогнозов нужных величин. Часть кандидатов выбирается для исследования,
а не по прогнозу. Отказ предварительного отбора сохраняет явную причину
и продолжает обычный поиск без повторения уже оценённых поколений.

Описание модели, её обучающих данных и применения находится в
[разделе обучения](../../L5_training/README.md). Прогноз качества не заменяет
независимое научное сравнение алгоритмов на новых условиях.

## Поиск по общему составу эксперимента

Предположим, сеть должна наблюдать источник, а длительность интегрирования
ещё выбирается. Более длинная запись увеличивает время наблюдений и занятость
антенн. Можно также исследовать разные параметры привода, если задача состоит
в выборе аппаратуры. При этом изменение времени успокоения означает другой
физический вариант привода; оно не превращает установленную антенну в более
быструю. Границы такого исследования задаёт автор опыта.

Состав хранит наблюдения, участников и привязки к физическим входам.
`optimize_experiment_system` изменяет именно эти исходные данные. Для каждой
точки он заново проверяет связи, создаёт цели, строит расписание и вызывает
выбранные модели. Научная обработка используется только при её явном
подключении во входах. В каждой точке сохраняются как изменённая постановка,
так и вычисленный результат; исходный проект не заполняется всеми промежуточными
состояниями двойников.

### Как объявить изменяемые величины

Операция принимает состав `experiment-system-1.0` либо его закреплённые
привязки `experiment-bindings-1.0`. Состав закрепляется в начале поиска;
одноимённые записи проекта не подменяют уже сохранённые входы.

| Поле переменной | Назначение |
| --- | --- |
| `name` | Уникальное имя величины в результате |
| `kind='parameter'` | Изменение существующего численного или логического поля; это вид по умолчанию |
| `targets` | Список полей, которым присваивается одно выбранное значение |
| `targets[].path` | Путь: имена полей словаря и целые индексы списков, начиная с нуля |
| `targets[].input_ref` | Имя закреплённого физического входа; без него путь начинается от состава |
| `bounds` | Нижняя и верхняя границы в единицах исходного поля |
| `step` | Необязательный шаг допустимых значений от нижней границы |
| `kind='participant'` | Включение уже объявленного прибора в выбранные наблюдения |
| `component_id`, `observation_ids` | Прибор и список наблюдений; без списка используются все наблюдения с этим прибором |

Численный путь может указывать на длительность, окно, срок передачи,
положение прибора или параметр физической модели. Настройки сравнения,
критерии, профиль вычислителей и настройки GDS через эти переменные не меняются.
Параметры внешних вычислителей в `module_parameters` разрешены только для
выбранных L3 и L4. Целые поля сохраняют целый тип; логические и участие
прибора имеют два состояния. Новые объекты и строки по пути не создаются.

`targets` позволяет связать одно изменение с несколькими полями. Например,
общий горизонт и горизонты входов нескольких моделей должны совпадать:
если менять их, надо перечислить все соответствующие поля одной переменной.
Связанные поля должны иметь одинаковый численный тип. Если автор блокнота
использовал один Python-список в двух местах, это само по себе не объявляет
связь параметров: изменение действует только по перечисленным путям.

Выбор участников не удаляет аппаратуру и не обнуляет её состояние. Прибор
исключается из указанных наблюдений, остальные записи состава остаются.
Сохраняются требования минимального числа станций, совместного наблюдения
и передачи данных. Поэтому не всякая комбинация нулей и единиц допустима.
Такой отказ — результат проверки варианта, а не нулевая научная ценность.

### Небольшой опыт в блокноте

Следующий блок выполняется из корня репозитория. Он берёт подготовку
учебной сети из [полного примера](../../../tutorials/optimization/06_system_design.py);
функцию `make_experiment` можно перенести в ячейку и заменить синтетические
станции своими входами. В ней физический вход имеет пустой список целей,
а наблюдение задаётся только в общем составе.

<!-- example: runnable optimize_system_composition -->
```python
from pathlib import Path
from runpy import run_path
from tempfile import TemporaryDirectory
from mission_planner.plugins.experiment.system_search_tasks import design_candidate

example = run_path('tutorials/optimization/06_system_design.py')
with TemporaryDirectory() as directory:
    planner, system = example['make_experiment'](Path(directory))
    variables = [
        {'name': 'integration_s', 'bounds': [20., 30.], 'step': 5.,
         'targets': [{'path': ['observations', 0, 'duration_s']}]},
    ]
    result = planner.run_task(
        system, task='optimize_experiment_system', variables=variables,
        parameters={'generations': 1, 'population': 4}, repair_limit=0,
    )
    saved = design_candidate(planner, result, index=0)
    print(saved['values'], saved['evaluation']['objectives'])
    selected = planner.run_task(result, task='select_experiment_design', index=0)
    repeated = planner.run_task(selected, task='evaluate_experiment_system', repair_limit=0)
    assert repeated.feasible
    assert repeated.objectives == saved['evaluation']['objectives']
```

Это маленькая выборка допустимых длительностей с действующими GDS и антенной
моделью. Она показывает путь вычисления, но не доказывает глобального оптимума.
Научная генерация здесь выключена: время наблюдений и занятость станций
являются показателями расписания. В полном примере дополнительно меняется
`settle_s` первой антенны через `input_ref='network-input'`.

Временный каталог удаляется после блока. Для сохранения поиска передайте
постоянный каталог в `make_experiment` или `MissionPlanner(run_directory=...)`.
В проекте с `ProjectStore` точки фронта публикуются как данные проекта:
их можно открыть из нового процесса без исходного экземпляра оценивателя.
Без `ProjectStore` функция чтения использует исходный `run_directory`.

### Что возвращается и как выбрать вариант

Возвращается обычный `OptimizationResult`. В режиме `pareto` список
`result.results['front']` содержит проверенные точки: `values`, `objectives`,
`objective_units` и ссылку на расписание. Поддерживается также `mode='extrema'`:
отдельный поиск по каждому объявленному критерию. Тогда при чтении и выборе
передайте `objective='имя_критерия'`. Режим чувствительности у этой операции
не поддерживается.

`design_candidate(planner, result, index=0, objective=None)` возвращает
`system`, `inputs`, `bindings`, `values`, `project`, `evaluation`.
`evaluation` — сохранённая физическая оценка. `project` содержит в том числе
результаты отдельных двойников составного опыта, на которые ссылается общий
ответ. Это данные одного варианта; обращение к ним не запускает физику повторно.
Целостность данных и соответствие выбранной точке проверяются при чтении.

`select_experiment_design` создаёт отдельные версии физических входов и состава.
Прежние версии сохраняются. Даже два одинаково настроенных, но независимо
объявленных аппарата не сливаются в один объект. Полученный состав можно
открыть обычной формой, изменить или передать в `evaluate_experiment_system`.
Повторный расчёт является новой проверкой; сохранённый результат прежней точки
остаётся доступен отдельно.

Неправильное сочетание окон или несовместимые часы дают отклонённый вариант
без научных метрик. Ограничения модели продолжают проверяться обычными L2/L3.
Ошибка установки библиотеки, потерянные внешние данные или неподдерживаемая
возможность прерывают поиск с исходной причиной. Они не записываются как
обычные физически неудачные точки.

### Внешний L1 и HTTP

Для внешнего L1 используется прежний `Module(..., level='L1', ...)`;
в `scenarios` нужно объявить `system-design`. `context.inputs['variables']`
содержит готовые описания для `DecisionCodec`. Алгоритм выбирает вектор,
вызывает `context.evaluate(codec.decode(vector))`, затем оформляет
`context.front(...)`. Самостоятельно связывать модели и создавать цели
внешнему оптимизатору не требуется. Поиск нельзя направлять на произвольную
правку целей или критериев в служебном входе L1.

HTTP использует `POST /api/projects/{project_id}/operations/run_task`:
`object_name` указывает сохранённый состав, а `attributes` содержит
`task='optimize_experiment_system'`, `variables`, `parameters`, необязательные
`engine`, `mode`, `repair_limit` и бюджет очереди. После окончания задания
его `result_name` передаётся той же операции с
`task='select_experiment_design'` и `index`. Для `extrema` добавляется
`objective`. Действуют обычные правила авторизации и версии проекта,
описанные в [HTTP API](../../architecture/API.md).
Настройки можно сохранить в `system.data['optimization']`. Тогда для запуска
достаточно имени задачи; повторно передавать переменные и параметры не нужно.
Явные атрибуты вызова переопределяют одноимённые сохранённые настройки.

### Настроить поиск полями формы

Откройте состав эксперимента на вкладке «Конфигурация» и включите группу
«Подбор вариантов опыта». Алгоритм и режим результата выбираются из списка.
Поля настроек алгоритма берутся из его установленного описания: внешний
оптимизатор может иметь собственные параметры, не похожие на число поколений.

В группе «Что изменять» дайте величине понятное имя. Для обычного численного
параметра укажите, где он находится: в программе опыта или в одном из
привязанных физических входов. Затем выберите существующее поле. Меню
показывает его положение и значение; рядом видны текущее значение и единица,
если она объявлена описателем формы. Необъявленная единица остаётся явно
неизвестной — программа не определяет её по суффиксу имени.

Задайте нижнюю и верхнюю границы, при необходимости шаг. Для логического
поля задаются границы 0 и 1. Если одна величина должна менять несколько полей,
добавьте их в той же строке через «Добавить: связанные поля». Один диапазон
относится ко всем полям этой величины; это не несколько независимых переменных.
Для выбора участия переключите вид на «Участие прибора в наблюдении»:
останутся прибор и необязательный список наблюдений, численные поля исчезнут.

Сохраните состав под новым именем версии и нажмите «Подобрать варианты опыта»
в группе действий. В очередь уходит сохранённая постановка. Ввод атрибутов
задачи в расширенном JSON не нужен. Сохранение проверяет объявление алгоритма,
его параметры и существование выбранных полей; физическую допустимость
каждой точки устанавливают вычислительные модели при поиске.

После завершения задания откройте результат. Таблица сопоставляет выбранные
значения с критериями, их единицами и направлением улучшения. Для `extrema`
выберите отдельный критерий. «Выбрать вариант» создаёт отдельный состав;
откройте результат этого задания, чтобы продолжить работу обычной формой.
Прежний опыт сохраняется. Отсутствующая оценка показывается знаком «—»,
а не нулём. На узком экране каждый вариант представлен вертикальной группой.

### Та же сохранённая постановка в Python

Следующий пример сохраняет настройки в объекте проекта и запускает его
одним вызовом, как кнопка формы. Подготовка учебной сети та же, что выше.
В `compose_experiment` словарь можно передать сразу аргументом `optimization`.

<!-- example: runnable saved_composition_search -->
```python
from copy import deepcopy
from runpy import run_path
from tempfile import TemporaryDirectory
from mission_planner.plugins.experiment.experiment_system import system_product

example = run_path('tutorials/optimization/06_system_design.py')
with TemporaryDirectory() as directory:
    planner, original = example['make_experiment'](directory)
    definition = deepcopy(original.data)
    definition['optimization'] = {
        'engine': 'nsga', 'mode': 'pareto', 'repair_limit': 0,
        'variables': [
            {'name': 'Длительность', 'bounds': [20., 30.], 'step': 5.,
             'targets': [{'path': ['observations', 0, 'duration_s']}]},
        ],
        'parameters': {'generations': 1, 'population': 4},
    }
    saved = planner.configure(
        planner.project, entity=system_product('study-with-search', definition).to_dict(),
    )
    result = planner.run_task(saved, task='optimize_experiment_system')
    assert result.results['front']
    selected = planner.run_task(result, task='select_experiment_design', index=0)
    assert 'optimization' not in selected.data
```

Выбранный состав содержит уже конкретные значения. Настройки прежнего поиска
в него автоматически не переносятся: для нового исследования включите группу
снова и задайте нужные диапазоны. Описание исходного поиска остаётся в прежней
версии и в его результате.

Исходники этого маршрута:
[объявления переменных](../../../src/mission_planner/plugins/experiment/system_design.py),
[подготовка и оценивание варианта](../../../src/mission_planner/plugins/experiment/system_search.py),
[операции поиска и выбора](../../../src/mission_planner/plugins/experiment/system_search_tasks.py).

Исходники: [общий поиск](../../../src/mission_planner/plugins/outer/optimization/nsga.py),
[контракт критериев](../../../src/mission_planner/domain/objectives.py),
[обученный отбор](../../../src/mission_planner/plugins/outer/optimization/learned.py),
[ранжирование кандидатов](../../../src/mission_planner/plugins/outer/optimization/learned_selection.py).
