# GDS: публичный Python API поиска расписания

GDS выбирает для каждого действия одно допустимое размещение: время,
ресурс и режим. Библиотека ищет согласованный набор размещений и проверяет
его ограничения. Физическую длительность перенаведения, ресурсный прогноз
или пригодность наблюдения ей передаёт соответствующая модель прибора.
В планировщике это подключение выполняет
[GdsScheduler](../L2_scheduler/optimization/gds.md).

Python-модуль `gds` предоставляется внешним пакетом `asc-gds==0.3.0` и вызывает
его C++ вычислитель. Приложение использует обычный публичный API. Ниже
описаны основные вызовы, нужные для подключения модели и работы в блокноте.
Для научного сценария с каталогами и физическим исполнением обычно удобнее
[общий API планировщика](../architecture/API.md).

## Возможности установленной библиотеки

`gds.API_VERSION` задаёт версию публичного API, `gds.__version__` — версию
пакета. `gds.capabilities()` возвращает независимый словарь возможностей.
Отсутствие ключа означает отсутствие функции, а не разрешение заменить её
приближением. Приложению нужен API 2 и объявленные возможности работы
с длительностями, диагностикой, ограничениями и динамическими весами.

<!-- example: runnable gds_capabilities -->
```python
import gds

assert gds.API_VERSION == 2
capabilities = gds.capabilities()
assert capabilities['duration_context'] >= 1
assert capabilities['schedule_validator'] >= 1
assert capabilities['network_weights'] >= 2
print('Версия:', gds.__version__)
```

## `Problem(horizon, slot_seconds=1)` — время и ресурсы

`horizon` — число слотов, `slot_seconds` — длительность слота в секундах.
Это конечная временная сетка. Внешние модели получают физическое время,
а размещения в области поиска имеют целочисленные номера слотов.

| Объект | Основные поля |
| --- | --- |
| `Resource` | `name`, вместимость `capacity`, последовательность `sequence`, начальные состояние и направление |
| `Action` | `name`, список `modes`, окна `windows`, пригодность `suitability`, `priority`, признак `optional`, группа `group` |
| `Mode` | Основной `resource`, `duration` в секундах, дополнительные потребности `demands` и изменения запасов `flows` |
| `Window(begin, end)` | Полуоткрытый интервал в слотах; действие должно поместиться целиком |
| `Demand(resource, amount=1)` | Дополнительная занятость ресурса на всём интервале |
| `Flow(resource, rate=0, at_end=0)` | Скорость изменения запаса и скачок в конце действия |

`problem.add_resource(resource)` и `add_action(action)` копируют переданные
структуры и возвращают их индексы. После добавления изменение исходного
Python-объекта не меняет постановку. Списки свойств также читаются как копии:
используйте `action.modes = [mode]`, а не изменение временного списка
через `action.modes.append(mode)`.

Для последовательного ресурса `sequence=True` требуется `capacity=1`.
Тогда переходы проверяются между фактическими соседними действиями этой
линии. Основной ресурс занят единичной потребностью, дополнительные
`Demand` прибавляются к ней. Проверяется полная загрузка:

$$
\sum_{i:\,t\in[s_i,e_i)}q_{ir}\leq C_r.
$$

Пустой список окон означает **весь горизонт**. Он не означает отсутствие
доступного времени. Необязательному действию доступно специальное значение
пропуска; обязательное действие должно получить реальное размещение.

### Длительность и квантование

Функция `duration_slots(seconds, slot_seconds)` резервирует целое число
слотов с округлением вверх:

$$
n_d=\left\lceil\frac{d}{\Delta t}\right\rceil.
$$

Физическая длительность сохраняется отдельно. Например, операция 2,1 с
на сетке 0,5 с занимает пять слотов и резервирует 2,5 с. Округлённое время
не следует выдавать за измеренную длительность физического процесса.

<!-- example: runnable gds_time_units -->
```python
import gds

assert gds.duration_slots(2.1, 0.5) == 5
problem = gds.Problem(10, 0.5)
resource = gds.Resource()
resource.name = 'Одна измерительная линия'
resource_id = problem.add_resource(resource)
mode = gds.Mode()
mode.resource, mode.duration = resource_id, 2.1
operation = gds.Action()
operation.name, operation.modes = 'Измерение', [mode]
operation.windows = [gds.Window(0, 5)]
problem.add_action(operation)
compiled = problem.compile()
placement = compiled.domains[0][0]
assert placement.start == 0 and placement.end == 5
assert placement.duration == 2.1
```

## Связи действий и пригодность

`add_precedence(Precedence(before, after, min_gap=0, max_gap=-1))`
задаёт разрыв между окончанием первого и началом второго в слотах.
Отрицательный `max_gap` снимает верхнее ограничение. Если второе действие
выполнено, первое тоже должно быть выполнено.

`add_quota(Quota(group, minimum=1))` задаёт минимальное число назначенных
действий группы. `add_contiguous_group(group)` не позволяет вклинить другие
группы внутрь блока последовательной линии; свободное время между его
действиями допускается.

Пригодность размещения задаётся положительными множителями.
Нулевой множитель исключает размещение, отрицательный или неконечный
считается ошибкой. Используются профиль `Action.suitability` по слотам и
`add_placement_suitability(action_index, function)`, где функция принимает
`Placement`. Средняя логарифмическая пригодность складывается так:

$$
\ell_{iv}=\frac{1}{e-s}\sum_{k=s}^{e-1}\log S_i(k)
                  +\sum_j\log F_{ij}(v).
$$

`add_pair_suitability(first, second, function)` задаёт пригодность пары
размещений. Эти функции вычисляются при подготовке областей. Они не
являются научными метриками качества изображения или точности ПВЗ.

## `compile`, `solve_gds`, `evaluate`

`problem.compile(diagnostics=None)` создаёт самостоятельный
`CompiledProblem`. В `compiled.domains[i]` находятся размещения действия i.
Индекс размещения относится только к этой конкретной подготовленной задаче.
Изменённые входы требуют новой подготовки.

`solve_gds(compiled, options=..., initial=[])` ищет допустимый набор.
`compiled.evaluate(assignment, exact=True, diagnostics=None)` независимо
проверяет выбранные индексы. `assignment` содержит по одному индексу на
действие. Значение −1 означает **неназначенное** действие и создаёт нарушение;
это не индекс разрешённого пропуска optional-действия.

<!-- example: runnable gds_parallel_schedule -->
```python
import gds

problem = gds.make_parallel_jobs(2, 8, [2, 3, 2])
compiled = problem.compile()
options = gds.SolverOptions()
options.seed, options.iterations, options.restarts = 42, 100, 2
options.repair_steps = 30
schedule = gds.solve_gds(compiled, options)
assert schedule.feasible, schedule.stop_reason
assert compiled.evaluate(schedule.assignment).feasible
for placement in schedule.placements:
    if not placement.omitted:
        print('Действие, ресурс, начало и конец в слотах:',
              placement.action, placement.resource, placement.start, placement.end)
```

Здесь два условных ресурса обслуживают три заданные работы. Физическая
модель прибора не задана, поэтому допустимость относится к этой явной
временной и ресурсной постановке.

### Что содержит `Schedule`

| Поле | Смысл |
| --- | --- |
| `assignment` | Индексы размещений в подготовленных областях |
| `placements` | Выбранные размещения, включая значения пропуска |
| `feasible`, `exact` | Допустимость по выполненной проверке и использование точного режима |
| `violations` | Причины нарушения с исходными индексами действий |
| `segments` | Действия, переходы и свободные интервалы |
| `traces` | Встроенные ряды загрузки и запасов ресурса |
| `stop_reason`, `search_statistics` | Причина остановки и фактическая работа поиска |

Границы `Placement.start/end` заданы в **слотах**, а
`Segment.begin/end` — в **секундах**. `Segment.kind` равен `action`,
`transition` или `idle`. В `metadata` перехода сохраняются физическая
длительность, описание модели и другие сведения внешнего расчёта.

`Violation` содержит `kind`, `message`, `actions`, границы `begin/end`
в слотах и положительную величину `magnitude`. Границы `(-1, -1)`
означают отсутствие временной локализации. Разные виды физических нарушений
не следует смешивать в одну величину без согласованных единиц.

### Пустая область и исчерпанный поиск

Корректное обязательное действие без единого размещения вызывает
`gds.EmptyDomainError`, подкласс `ValueError`. Поля `action_indices`
и `action_ids` указывают обнаруженное действие. Это вывод о подготовленной
конечной постановке с её сеткой и окнами.

<!-- example: runnable gds_empty_domain -->
```python
import gds

problem = gds.Problem(2)
resource = gds.Resource()
resource.name = 'Измерительная линия'
problem.add_resource(resource)
mode = gds.Mode()
mode.duration = 3
operation = gds.Action()
operation.name, operation.modes = 'Не помещается в горизонт', [mode]
problem.add_action(operation)
try:
    problem.compile()
except gds.EmptyDomainError as error:
    assert error.code == 'empty_required_domain'
    assert list(error.action_indices) == [0]
else:
    raise AssertionError('Обязательное действие не помещается')
```

Если области непусты, но поиск не нашёл согласованное назначение в своём
бюджете, это другой исход. Он не доказывает отсутствия решения даже на
той же сетке. `solve_gds` — эвристический поиск допустимости; он завершает
работу при первом независимо допустимом плане, не доказывая его оптимальность.

## Как просматривать большие области и не создавать лишние массивы

`compiled.domains` создаёт Python-представление всех вариантов. Для вопроса
«сколько вариантов у каждого действия?» достаточно `compiled.domain_sizes`.
Один вариант читается через `compiled.placement(action, value)`. Если нужны
начала всех вариантов одного действия, `compiled.domain_columns(action)`
возвращает числовые столбцы; `memoryview(columns['start'])` позволяет прочитать
их без списка отдельных Python-чисел. Столбцы — снимки, доступные только для чтения.

`compiled.evaluate_summary(assignment, exact=True)` проверяет те же ограничения
и вычисляет те же критерии, что `evaluate`, но обычно не разворачивает плотные
временные ряды ресурсов. У результата можно позднее вызвать
`materialize_traces()`: ряды восстанавливаются из сохранённых событий без нового
запуска физических функций. Пользовательская функция критериев, которой нужны
полные ряды, получает их и при компактном вызове.

<!-- example: runnable gds_compact_result -->
```python
import gds

problem = gds.Problem(20, 1.0)
resource = gds.Resource()
resource.name = 'Измерительная линия'
resource_id = problem.add_resource(resource)
mode = gds.Mode()
mode.resource, mode.duration = resource_id, 3.0
action = gds.Action()
action.name, action.modes = 'Измерение', [mode]
action.windows = [gds.Window(2, 8)]
problem.add_action(action)
compiled = problem.compile()
starts = memoryview(compiled.domain_columns(0)['start'])
assert starts.readonly and compiled.domain_sizes == [4]
result = compiled.evaluate_summary([0])
assert result.feasible and not result.traces
assert compiled.placement(0, 0).start == starts[0] == 2
result.materialize_traces()
load = memoryview(result.traces[0].load_buffer())
assert load.readonly and load[2] == 1.0
print(compiled.cache_memory())
```

`compiled.set_cache_limit_bytes(n)` ограничивает учтённый объём сохранённых
ответов внешних моделей; по умолчанию это 128 МиБ. Ноль отключает сохранение.
`cache_memory()` возвращает предел, оценку занятого объёма, число записей и
вытеснений. Это память кэша, а не всего Python-процесса. `compiled.fork()`
разделяет неизменную постановку, но имеет отдельный пустой кэш с тем же пределом.
Плотные ряды, матрицы научной обработки и память SOAP учитываются отдельно.

## Физические длительности и переходы

Внешние функции регистрируются на `Problem` до подготовки:

```python
problem.set_duration_provider(operation, version='operation-model')
problem.set_transition_provider(transition, version='transition-model', initial=True)
problem.set_exact_transition_provider(exact_transition, version='exact-model')
problem.set_duration_context_provider(context, version='model-context')
```

Версия — непустая метка используемой модели. Она участвует в повторном
использовании результатов расчёта. Её нельзя сохранять прежней, если
изменились физические входы или смысл вычисления.

### `DurationRequest` и `DurationResult`

| Поле запроса | Значение |
| --- | --- |
| `transition` | Рассчитывается ли переход между действиями |
| `before`, `after` | Индексы соседних действий; `before=-1` для начального перехода |
| `resource`, `mode` | Выбранный ресурс и режим |
| `start_seconds`, `slot_seconds`, `nominal_seconds` | Время начала, шаг сетки и номинальная длительность, с |
| `from_pointing`, `to_pointing` | Заданные направления соседних действий |
| `state` | Вектор текущего состояния внешней модели |
| `context`, `context_version` | Дополнительные зависимости от полного размещения и их версия |
| `model_version` | Версия вызванной модели |

Ответ `DurationResult` содержит `status`, `seconds`, `end_state`,
`cost`, `risk`, `certificate` и `diagnostic`. Только
`DurationStatus.FEASIBLE` подтверждает успешный расчёт. Другие исходы —
`INFEASIBLE`, `UNKNOWN`, `TIMEOUT`, `STALE` — не разрешают считать
физический переход выполненным.

Для успешного ответа время, стоимость и риск конечны и неотрицательны,
конечное состояние состоит из конечных чисел. Пустое `end_state` сохраняет
прежнее состояние. Строка `certificate` хранит описание происхождения;
её наличие само по себе не подтверждает реальный прибор.

При `compile` длительность действия проверяется с начальным состоянием
ресурса; полного размещения ещё нет. При `evaluate` последовательная линия
прослеживается в порядке действий: начальный переход, действие, следующий
переход. Возвращённое состояние передаётся дальше. Переход должен поместиться
в разрыв, а фактическая длительность действия — в его резерв.
`exact=True` использует точную функцию перехода, если она зарегистрирована.

### Пример с физической моделью одной оси

Здесь GDS получает время перенаведения из
[существующей модели привода](../physics/antenna/motion.md). Ось начинает
и заканчивает движение в покое. Предел скорости — 2 градуса/с,
ускорения — 1 градус/с². Это модель одной оси, без видимости источника
и остальных ограничений реального телескопа.

<!-- example: runnable gds_axis_transition -->
```python
import math
import gds
from planner.physics.antenna.antenna_motion import axis_motion

problem = gds.Problem(12, 1.0)
resource = gds.Resource()
resource.name, resource.sequence, resource.initial_state = 'Ось антенны', True, [0.0]
problem.add_resource(resource)
angles = [0.0, 10.0]
for index, window in enumerate(((0, 2), (9, 12))):
    mode = gds.Mode()
    mode.resource, mode.duration = 0, 2.0
    action = gds.Action()
    action.name, action.modes = f'Измерение {index}', [mode]
    action.windows = [gds.Window(*window)]
    problem.add_action(action)
problem.add_precedence(gds.Precedence(0, 1))

def transition(request):
    target = angles[request.after]
    motion = axis_motion(request.state[0], 0.0, target, 0.0, 2.0, 1.0)
    answer = gds.DurationResult()
    answer.status = gds.DurationStatus.FEASIBLE
    answer.seconds = motion.duration_s
    answer.end_state = [target]
    answer.certificate = 'axis_motion-rest-to-rest'
    return answer

problem.set_transition_provider(transition, version='axis-motion-example', initial=True)
compiled = problem.compile()
options = gds.SolverOptions()
options.iterations, options.restarts, options.repair_steps = 50, 1, 30
schedule = gds.solve_gds(compiled, options)
assert schedule.feasible, schedule.stop_reason
assert compiled.evaluate(schedule.assignment, exact=True).feasible
transitions = [segment for segment in schedule.segments if segment.kind == 'transition']
assert any(math.isclose(segment.metadata.seconds, 7.0) for segment in transitions)
print([(segment.kind, segment.begin, segment.end) for segment in schedule.segments])
```

Начальный переход включён явно через `initial=True`. В приложении
для аппарата длительности и состояния предоставляет SOAP через адаптер;
в этом учебном примере используется другой предметный модуль — привод.

### `estimate_duration` и повторное использование расчётов

`estimate_duration(request, predicate, max_slots, monotone)` ищет
минимальную допустимую **сеточную** длительность по предикату внешней модели.
`predicate(request, duration_seconds)` возвращает `DurationStatus`.
Двоичный поиск применяется только при явно известной монотонности;
иначе используется перебор. Неизвестный результат не считается успехом.

Ключ повторного использования включает точные значения запроса, состояния,
контекста и версии, без округления. Кэшируются `FEASIBLE` и `INFEASIBLE`;
остальные статусы пересчитываются при новом обращении.
`compiled.cache_statistics()` возвращает `(model_calls, cache_hits)`.
`clear_cache()` очищает результаты, но не перестраивает области размещений.
При смене длительностей нужна новая `compile()`.

`set_duration_context_provider` передаёт внешней модели зависимости от
соседних ресурсов: функция получает назначенные размещения и возвращает
список конечных чисел. При подготовке областей контекста нет; при оценке
полного или частичного назначения он уже доступен. Не включённая в контекст
зависимость не восстанавливается библиотекой автоматически.

Переход резервирует время своей последовательной линии. Дополнительные
общие ресурсы внутри него автоматически не резервируются. Их использование
нужно представить явным действием или проверить функцией полного расписания.

## Проверка полного расписания и динамические предпочтения

`set_schedule_validator(function, version)` получает назначенные размещения
и возвращает список `gds.Violation`. Функция вызывается при оценке, в том
числе для частичного или недопустимого варианта. Поле `actions` нарушения
указывает действия, которые должен рассматривать локальный ремонт.
Исключение сохраняет исходный тип и прекращает вычисление.

`set_network_weight_provider(function, version)` принимает функцию
`(compiled, state) -> NetworkWeights`. Она задаёт безразмерные добавки
к предпочтениям текущего поиска. `biases` идут в плоском порядке строк
`domains`, `pairs` содержат `WeightedPair` с индексами двух размещений
и величиной связи. На каждом обновлении добавки заменяются:

$$
b^{(k)}=b_{\mathrm{base}}+\Delta b(D,y^{(k)}),\qquad
W^{(k)}=W_{\mathrm{base}}+\Delta W(D,y^{(k)}).
$$

Промежуточная строка `state[i]` может не иметь выбранного значения или
содержать несколько. Такую таблицу нельзя считать готовым физическим
расписанием. Для условного варианта функция может вызвать
`compiled.evaluate(assignment)`. Ссылку на переданный `compiled` нельзя
сохранять для последующего использования вне вызова.

Мягкие веса не отменяют жёсткие запреты. `solve_gds` обновляет их до первого
шага каждого старта и после изменения выбора. Самостоятельные `evaluate`
и `min_conflicts` эту функцию не вызывают. Для ручной работы с сетью
используется явный `compiled.refresh_network_weights(net)`.

## Параметры поиска и другие решатели

| Поле `SolverOptions` | Смысл |
| --- | --- |
| `seed` | Воспроизводимое случайное зерно |
| `iterations` | Предел шагов сети за один старт |
| `restarts` | Максимальное число стартов, **включая первый** |
| `repair_steps` | Предел шагов локального исправления |
| `population`, `generations` | Размер и число поколений популяционных методов |
| `mutation`, `differential_weight`, `crossover` | Настройки соответствующих вариантов популяционного поиска |
| `diagnostics` | Необязательный `RunDiagnostics` для сохранения хода вызова |

Начальное назначение `initial` у `solve_gds` используется на первом
старте; последующие начинаются заново. `min_conflicts(compiled, initial,
options)` пытается исправить назначение, меняя участников нарушений.
`greedy(compiled, options)` последовательно выбирает размещения.

Библиотека также имеет `genetic` и `gde3`, возвращающие `PopulationResult`
с популяцией и приближённым фронтом Парето. Наличие элемента на этом фронте
не заменяет проверку его `feasible`: популяция может содержать недопустимые
кандидаты. Внешний многоцелевой поиск планировщика имеет собственный
[L1](../L1_optimizer/README.md), который сравнивает результаты физических и научных
стадий, а не автоматически запускает эти методы библиотеки.

`set_objective_provider(provider, descriptions, version)` задаёт собственные
критерии GDS. Каждое `ObjectiveDescription` содержит ID, направление `min`
или `max` и единицу. Функция возвращает конечные значения по этим описаниям.
`objective_values` сохраняет исходные числа, а в координатах сравнения
максимизируемые величины меняют знак. Критерии не отменяют ограничения.

## Диагностика работы

`Schedule.search_statistics` содержит фактические `network_starts`,
`network_restarts`, `network_steps`, `min_conflicts_calls`, `repair_steps`
и другие счётчики конкретного вызова. Число разрешённых перезапусков
не равно числу реально выполненных. Самостоятельный `min_conflicts`
возвращает свои счётчики; пустой словарь `evaluate` не означает,
что все возможные виды работы были измерены как нулевые.

`RunDiagnostics()` можно передать в `compile`, `evaluate` или
`options.diagnostics`. После исключения он остаётся у вызывающего кода.
`status='partial'` означает прерванный вызов, `failed_operation` указывает
место ошибки. `status='complete'` означает нормальное завершение вызова,
в том числе без найденного допустимого плана. Это не признак научной
или физической приёмки.

Для учёта всех вложенных вызовов приложения, включая отвергнутые варианты,
служит [сводка GdsScheduler](../L2_scheduler/optimization/gds.md). Она отделяет
неизмеренные величины от нуля и не запускает поиск повторно ради счётчиков.

Исходный код закреплён в манифесте зависимостей APS. В документации этой версии описаны типы размещений, алгоритм поиска и контракт внешнего расчёта длительностей. [Python API GDS](https://github.com/bullygen/GDS/blob/f130bcba42/docs/api.md), [алгоритмы](https://github.com/bullygen/GDS/blob/f130bcba42/docs/algorithms.md), [внешние длительности](https://github.com/bullygen/GDS/blob/f130bcba42/docs/external_durations.md), [адаптер APS](../../../src/planner/plugins/scheduler/optimization/gds_adapter.py).
