# Подключение внешнего оптимизатора (L1)

## Выбрать алгоритм поиска

Опишите функцию `optimize(intent, context)`. Она передаёт переменные из `context.inputs['variables']` внешнему алгоритму. Для каждой пробы вызовите `context.evaluate(candidate)`. Каждая оценка использует выбранные L2–L4 и общий дисковый кэш. Верните отобранные оценки через `context.front(selected)`. Контекст добавит единицы и счётчики.

Объявите `Module` уровня L1. Выберите его для опыта:

<!-- example: fixture optimizer_settings -->
```python
optimizer_module.use(intent, maxiter=1, popsize=5)
result = planner.optimize(intent, variables=variables)
```

Параметры вызова `optimize` имеют приоритет над настройками опыта. Для научной оценки подключите соответствующий L4. При вызове алгоритма с обратными вызовами используйте `context.call_algorithm`. Эта функция передаёт ошибки оценки и запрос остановки.

[Объявление модуля и установка в worker](../architecture/EXTENSIONS.md)

## Пример: SciPy: дифференциальная эволюция

В этом примере алгоритм поиска находится в библиотеке SciPy, а физические
оценки выполняет планировщик. Связующий Python-модуль переводит числовые
предложения через `DecisionCodec`, вызывает общий `evaluator` и возвращает
сводку реально оценённых вариантов. Он не содержит собственной модели
антенны или научных задержек.

Полный модуль — [07_external_optimizer.py](../../../tutorials/optimization/07_external_optimizer.py).
В нём функция `optimize(intent, context)` содержит только поиск и перевод
переменных. `optimizer_module = Module(...)` объявляет её входы и настройки,
а `application_plugin = plugin(optimizer_module)` публикует модуль.
`ScipyPlanOptimizer()` возвращает готовый общий адаптер для прямого Python API;
собственного класса движка в примере нет.

## Как пример использует общую связку

`DecisionCodec` нужен по содержательной причине: числовой вектор SciPy должен
стать вариантом научной задачи. Реальную оценку получает общий контекст:

<!-- example: fixture decision_codec -->
```python
codec = DecisionCodec(intent, context.inputs['variables'])
evaluation = context.evaluate(codec.decode(vector))
```

В функции стоимости проверяется `evaluation.feasible`, затем берётся
объявленный физический критерий. Непригодному варианту назначается только
внутренняя бесконечная стоимость SciPy; она не записывается как измерение.
Алгоритм вызывается через `context.call_algorithm(...)`, чтобы остановка
или ошибка evaluator сохранила исходный смысл при прохождении callbacks.

После выбора лучшего результата функция оформляет ответ так:

<!-- example: fixture front -->
```python
summary = context.front([best] if best is not None else [],
    engine='scipy.differential_evolution', global_optimum_proven=False)
```

Счётчики, единицы и ссылки на фактические расписания добавляет контекст.
В памяти он удерживает краткие сведения об оценках; полные результаты
хранятся в общем дисковом кэше. `codec.repaired(...)` позволяет отдельно
показать реально выполненные значения переменных после исправлений L2.

## Что оптимизируется

Учебный вход содержит один антенный скан с длительностью от 20 до 25 с.
Критерий — размещённая экспозиция `planning.scheduled_time_s`, которую
нужно увеличить. При оценке каждого предложения строится и проверяется
расписание, затем вызывается антенный исполнитель. Научная генерация
не включается.

SciPy минимизирует переданную функцию, поэтому адаптер учитывает направление
критерия:

$$
f(x)=\begin{cases}
J(x),&\text{для минимизации},\\
-J(x),&\text{для максимизации}.
\end{cases}
$$

`J` имеет объявленные физические единицы; знак меняется только для внутренней
задачи поиска. В опубликованном результате сохраняется исходное значение
и его единица. Эта реализация принимает ровно один критерий. Для нескольких
она выдаёт `1813_OPTIMIZER_OBJECTIVE_UNSUPPORTED`, не складывая их с неявными
весами.

## Публичный интерфейс адаптера

Параметры `maxiter` и `popsize` принимает экземпляр, который создаёт `ScipyPlanOptimizer()`.

<!-- example: fixture direct_optimizer -->
```python
front = ScipyPlanOptimizer().optimize(intent, variables, evaluator, directory,
    mode='pareto', maxiter=1, popsize=5, control=None, progress=None)
```

| Аргумент | Смысл |
| --- | --- |
| `intent` | Исходная задача с критериями и физическими условиями |
| `variables` | Границы и виды изменяемых величин для `DecisionCodec` |
| `evaluator` | Функция приложения, возвращающая `PlanEvaluation` |
| `directory` | Каталог сохранённых оценок |
| `maxiter` | Максимальное число поколений после начальной популяции, от 0 до 10 |
| `popsize` | Множитель размера популяции SciPy, от 5 до 50 |
| `control` | Необязательная функция проверки остановки и бюджета |
| `progress` | Необязательная функция приёма сообщений о ходе поиска |

Схема параметров объявлена в
`spec.capabilities['optimizer_modes']['pareto']`. Режимы `extrema` и
`sensitivity` этим адаптером не объявлены. При их запросе общая операция
отказывает до выполнения алгоритма.

Внешняя функция вызывается через обычный `scipy.optimize.differential_evolution`.
Используются один процесс, `polish=False` и явный `rng=intent.seed`.
Целочисленность переменных передаётся также аргументом `integrality`;
правила предметных переменных всё равно проверяет `DecisionCodec`.
Исходники SciPy не изменяются.

Для варианта с недопустимым исполнением внутренняя стоимость SciPy равна
положительной бесконечности. Она служит меткой исключения и не сохраняется
как измеренная физическая величина. В итоговый фронт входят только допустимые
оценки. Если их нет, фронт пуст, а научные показатели не заполняются нулями.

## Вызов общей операции

Выберите алгоритм вызовом `optimizer_module.use(intent)`.
Его собственные параметры передаются одним словарём:

<!-- example: fixture optimizer_parameters -->
```python
result = planner.optimize(intent, variables=variables,
                          parameters={'maxiter': 1, 'popsize': 5})
```

Здесь `planner` должен уже иметь зарегистрированное расширение. Для полного
запуска из исходного дерева есть команда:

```bash
python tutorials/optimization/07_external_optimizer.py --output data/scenarios/external-l1
```

Она сохраняет JSON результата и каталог повторно используемых оценок.
Без `--output` используется временный каталог. Сам импорт файла расчёт
не запускает.

Прежние параметры встроенного NSGA можно по-прежнему передавать как
`generations=...`, `population=...` либо внутри `parameters`. Они
не становятся обязательными аргументами внешнего алгоритма SciPy.
Если параметр присутствует в обеих формах с разными значениями, возникает
`0808_OPTIMIZER_PARAMETERS_CONFLICT`.

## Установка как самостоятельного модуля

Файл адаптера можно разместить как `src/scipy_plan_optimizer/__init__.py`
в отдельном Python-проекте со следующим `pyproject.toml`:

```toml
[build-system]
requires = ["setuptools"]
build-backend = "setuptools.build_meta"

[project]
name = "example-scipy-plan-optimizer"
version = "0.1.0"
dependencies = ["asc-mission-planner>=0.1.1,<0.2", "scipy==1.16.2"]

[project.entry-points."planner.plugins"]
scipy_plan_optimizer = "scipy_plan_optimizer:application_plugin"

[tool.setuptools.packages.find]
where = ["src"]
```

После установки пакета новый процесс приложения обнаруживает его через
обычный `planner.plugins`. В реестр добавляется отдельный
`outer` с именем `example-scipy-de`; штатный `nsga` сохраняется.
Адаптер использует публичный `OuterEngine`; нужна поставка планировщика,
содержащая этот контракт. Версия SciPy в учебном пакете закреплена явно.
Пакет должен быть доступен тому интерпретатору, которым выполняется worker.
Регистрация объекта в одном блокноте не устанавливает код для другого процесса.

Из установленного пакета можно получить входы через
`scipy_plan_optimizer.example_intent()`, добавить задачу в `MissionProject`
и создать обычный `MissionPlanner(project, run_directory=...)`.
Общие правила поставки расширений описаны в
[руководстве подключения](../architecture/EXTENSIONS.md).

Следующие самостоятельные блоки требуют установленного пакета из предыдущего
раздела. Первый читает его объявление, не запускает поиск:

<!-- example: runnable external_l1_declared_parameters -->
```python
from scipy_plan_optimizer import ScipyPlanOptimizer

engine = ScipyPlanOptimizer()
modes = engine.spec.capabilities['optimizer_modes']
assert set(modes) == {'pareto'}
assert set(modes['pareto']['properties']) == {'maxiter', 'popsize'}
assert engine.spec.kind == 'outer'
print(engine.spec.plugin_id)
```

Второй пример дважды запускает оптимизацию на одних входах.
Количество операций `evaluate` берётся из журнала затрат приложения:

<!-- example: runnable external_l1_real_search_and_cache -->
```python
from tempfile import TemporaryDirectory
from pathlib import Path
from scipy_plan_optimizer import example_intent
from planner import MissionPlanner
from planner.domain import MissionProject

intent, variables = example_intent()
project = MissionProject(name='installed-scipy-example')
project.add_item(intent)
with TemporaryDirectory() as directory:
    planner = MissionPlanner(project, run_directory=Path(directory))
    result = planner.optimize(intent, variables=variables,
                              parameters={'maxiter': 1, 'popsize': 5})
    assert result.results['front']
    best = result.results['front'][0]
    assert 20 <= best['objectives']['exposure'] <= 25
    assert best['objective_units'] == {'exposure': 's'}
    before = planner.metrics.snapshot()['evaluate']['calls']
    repeated = planner.optimize(intent, variables=variables,
                                parameters={'maxiter': 1, 'popsize': 5})
    assert repeated.to_dict() == result.to_dict()
    assert planner.metrics.snapshot()['evaluate']['calls'] == before
    print(best['objectives'], 'Новых физических оценок при повторе: 0')
```

Неверный параметр отклоняется до запуска алгоритма и создания его оценок:

<!-- example: runnable external_l1_rejected_configuration -->
```python
from tempfile import TemporaryDirectory
from pathlib import Path
from scipy_plan_optimizer import example_intent
from planner import MissionPlanner
from planner.domain import MissionProject

intent, variables = example_intent()
project = MissionProject(name='rejected-scipy-parameter')
project.add_item(intent)
with TemporaryDirectory() as directory:
    planner = MissionPlanner(project, run_directory=Path(directory))
    response = planner.optimize(intent, variables=variables,
        parameters={'temperature': 300}, raise_on_error=False)
    assert not response.ok and response.error_type == 'PlannerError'
    assert response.error.startswith('0809_OPTIMIZER_PARAMETERS_INVALID:')
    assert len(project.get_items()) == 1
    assert 'evaluate' not in planner.metrics.snapshot()
    print(response.error)
```

## Формат ответа внешнего L1

Для режима `pareto` общая операция проверяет следующие поля словаря:

| Поле | Содержание |
| --- | --- |
| `front` | Список выбранных допустимых вариантов |
| `evaluation_count` | Неотрицательное целое число учтённых оценок |
| `feasible_count` | Число допустимых вариантов, не больше числа оценок и не меньше длины фронта |
| `objective_units` | Единицы всех критериев исходной задачи |

Каждая точка `front` содержит непустое имя `schedule`, все `objectives`
и соответствующие `objective_units`. Значения должны быть конечными числами;
`None`, логический признак или `NaN` не являются числовым критерием.
Единицы уже должны совпадать с объявлением задачи. Их согласование выполняют
общие оцениватель и кэш, а не сравнение произвольных чисел после поиска.

Адаптер SciPy дополнительно сохраняет `requested_vector` и
`decision_vector`: предложение алгоритма и фактические значения после L2.
Также возвращаются число вызовов функции SciPy, признак численной сходимости
`optimizer_converged`, причина остановки `termination` и
`global_optimum_proven=False`.

Сходимость алгоритма, наличие допустимого фронта и доказательство глобального
оптимума — разные утверждения. Достижение `maxiter` может оставить полезный
допустимый вариант без доказательства сходимости. Выбор производится среди
реально оценённых вариантов; предсказанные показатели не выдаются за измеренные.

Для `extrema` другой адаптер возвращает отдельную сводку описанного вида
для каждого критерия. Для `sensitivity` нужны `records`, `regressions`
и `objective_units`; каждая запись явно указывает допустимость.
Дополнительные диагностические поля алгоритма должны быть конечными
JSON-данными. Проверка формы ответа не является независимой научной
проверкой его физической модели.

## Остановка и повторное использование оценок

`control()` вызывается перед физической оценкой и между поколениями.
Исключение остановки не преобразуется в недопустимый физический вариант.
`progress` получает число учтённых оценок. Общая очередь использует тот
же механизм управления, что и другие вычислительные операции.

`EvaluationCache` сохраняет полные оценки с проверкой исходных данных
и программной среды. При одинаковых входах, seed и реализации повторный
запуск снова выполняет шаги SciPy, но использует сохранённые физические
оценки. Это повтор алгоритма с кэшем, а не восстановление внутренней
популяции SciPy из файла.

Число обращений SciPy к функции может отличаться от числа различных входов
и от числа новых вызовов физического исполнителя. Адаптер не называет их
одним показателем ускорения. При смене входов или реализации прежняя оценка
не должна становиться подтверждением нового варианта.

## Ошибки подключения

| Код | Причина |
| --- | --- |
| `0805_OPTIMIZER_CONTRACT_INVALID` | Нет метода, схема режима неверна или Python-сигнатура не принимает объявленные аргументы |
| `0807_OPTIMIZER_MODE_UNAVAILABLE` | Этот режим не объявлен внешним модулем |
| `0809_OPTIMIZER_PARAMETERS_INVALID` | Неизвестные, неконечные или недопустимые параметры |
| `0808_OPTIMIZER_PARAMETERS_CONFLICT` | Два разных значения одного параметра |
| `0806_OPTIMIZER_INPUT_INVALID` | Нет непустого списка входов нужного режима либо передан список другого режима |
| `0810_OPTIMIZER_RESULT_INVALID` | Ответ не удовлетворяет общему формату, счётчикам или единицам |
| `1813_OPTIMIZER_OBJECTIVE_UNSUPPORTED` | Пример SciPy получил несколько критериев вместо одного |

Через `MissionPlanner` ответ с ошибкой удобно читать с
`raise_on_error=False`: проверяются `response.ok`, `response.error_type`
и `response.error`. Это позволяет сохранить программную причину отдельно
от результата физического оценивания.

## Популяции в очереди APS

Внешний оптимизатор может работать в блокноте, отдельном скрипте Python или [браузерной IDE](../../app/guide/code.md#запустить-поколения-l1-из-ide). В последнем случае координатором служит открытая страница. В Python передайте уже авторизованный `RemotePlanner`, имя ветви, её ревизию и имя принятого графа. Для скрипта нужны права чтения, создания ветви, редактирования и запуска. Токен остаётся у клиента. Вложенное ожидание очереди из серверного задания запрещено.

Для запуска из IDE поместите `L1_SEARCH` и `next_population` в `variants.py` и примените вычисления. Самостоятельная серия без этих объявлений остаётся личным скриптом. Пример для [S06](../../../tutorials/scenarios/S06/main.py) подбирает бюджет обучения по неопределённости UT1. Путь переменной начинается с ID операции и идёт по её аргументам. Путь метрики начинается с ID операции и идёт по сохранённому результату. В списках укажите индекс с нуля. Значения должны быть конечными числами. Первый вариант ниже запускает 32 шага, второй 48. Когда обе оценки готовы, функция предлагает ещё один бюджет.

<!-- example: definition queued_l1_study -->
```python
L1_SEARCH = {
    'variables': {'steps': 'train/configuration/max_training_steps'},
    'metrics': {'sigma_s': 'estimate/metrics/sigma_ut1_s'},
    'initial': [{'steps': 32}, {'steps': 48}], 'generations': 2, 'execution_kind': 'trainer',
}


def next_population(rows):
    best = min(rows, key=lambda row: row['metrics']['sigma_s'])
    return [{'steps': best['values']['steps'] + 8}]


async def study(remote, branch, revision, graph):
    search = remote.population(branch, revision, graph, **L1_SEARCH)
    async for row in search.run(next_population):
        print(row['job_id'], row['values'], row['metrics'], row['status'])
```

В блокноте вызовите `await study(remote, branch, revision, graph)`. В обычной программе примените `asyncio.run`. Вместо `next_population` можно передать свою функцию, в том числе асинхронную. Для поштучной передачи результатов в алгоритм используйте `async for row in search.evaluate(points)`. Вы сами выбираете, когда вызвать `evaluate` с новой группой проб. Сервер выполняет обычный граф MSB на закреплённых ревизиях отдельной ветви `search.branch`. Дескрипторы уже принятых заданий находятся в `search.jobs`. Состояние, журнал и отмена доступны у каждого задания. Прекращение чтения результатов не отменяет задания. В автоматическом режиме `run` остановится после поколения с отказом или приостановкой. Для неполученных измерений оставляется пустой словарь метрик.

Параметры встроенного алгоритма передаются в `planner.run_task` с `task="optimize_experiment_system"`. В [S08](../../../tutorials/scenarios/S08/variants.py) ключ `--search-dir` включает подбор положения секции экрана алгоритмом NSGA. Параметр `--population 4 8` позволяет сравнить два размера популяции. В [скрипте S08](../../../tutorials/scenarios/S08/variants.py) отдельная серия проверяет изменение невязок при разных реализациях шума радиометра и неизменном экране. [S07](../../../tutorials/scenarios/S07/variants.py) изменяет скорость дообучения при тех же базовых весах. Эти краткие сравнения демонстрируют протокол и не доказывают оптимальность.
