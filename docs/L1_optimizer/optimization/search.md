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

Исходники: [общий поиск](../../../src/mission_planner/plugins/outer/optimization/nsga.py),
[контракт критериев](../../../src/mission_planner/domain/objectives.py),
[обученный отбор](../../../src/mission_planner/plugins/outer/optimization/learned.py),
[ранжирование кандидатов](../../../src/mission_planner/plugins/outer/optimization/learned_selection.py).
