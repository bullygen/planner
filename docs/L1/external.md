# Подключение внешнего оптимизатора (L1)

## Что нужно написать и зачем

Нужна одна функция optimize(intent, context). Она переводит переменные
эксперимента в API алгоритма и выбирает лучшие реально оценённые варианты.
context.inputs['variables'] содержит переменные поиска; context.evaluate(candidate)
вызывает L2–L4 с общим дисковым кэшем, а context.front(selected) оформляет
фронт, счётчики и единицы. context.call_algorithm(function, ...) сохраняет
ошибки планировщика при вызове callbacks внешней библиотекой.
Собственный реестр, класс OuterEngine и учёт кэша писать не требуется.

Во всех уровнях вычислительная функция принимает **вход и context**.
Вход этой главы — `ExperimentIntent`. Класс MSB или новую команду приложения
создавать не требуется. Существующие проверки типов, единиц, принадлежности
результата и неизменности исходных данных остаются на общей границе.

Остальное объявляется одним `Module`. Ниже `optimize` — ваша функция,
уже определённая в файле или предыдущей ячейке. Для собственного прибора
укажите его сценарий вместо `antennaarray`.

```python
from mission_planner.integration import Module, plugin

module = Module(
    name='my_computation',
    level='L1',
    run=optimize,
    scenarios=('antennaarray',),
)
application_plugin = plugin(module)
```

`name` — имя выбора в профиле, `scenarios` — область применения.
`parameters` описывает типы, допустимые значения и значения по умолчанию
для настроек алгоритма. Это нужно одновременно для Python и форм HTTPS.
Зависимости можно объявить в `packages=(...)`: их установленные версии
попадают в происхождение результата. Вычисление запускается внутри функции,
а не при импорте Python-файла.

## Блокнот и Python-скрипт

Для функции предыдущей ячейки не нужны wheel, TOML или поиск файла её исходников.
К подготовленному проекту подключается объявление:

```python
from mission_planner.app.manipulator import MissionPlanner
from mission_planner.integration import notebook_plugins

planner = MissionPlanner(project, plugins=notebook_plugins(module))
intent.scenario.profile.outer = module.name
```

Для L4 также выбирается второй научный модуль: генератору соответствует
`profile.observation`, обработчику — `profile.science`. Далее вызывается
обычная операция уровня: `optimize`, `schedule`, `simulate`,
`synthesize` или `infer`. Полные самостоятельные блоки с созданием входов
приведены в примере ниже.

Настройки сохраняются в
`intent.scenario.config['module_parameters'][module.name]`.
У L1 параметры отдельного вызова `optimize` перекрывают одноимённые
настройки задачи. История, результаты и ошибки проходят через MSB.

Функция ячейки живёт в процессе блокнота. Новый worker не импортирует чужую
память: для очереди нужен установленный Python-файл.

## Новая папка в src и подключение через HTTPS

1. Создайте `src/my_computation/__init__.py`. Поместите туда функцию,
   объявление `Module` и `application_plugin = plugin(module)`.
   Для двух функций L4 используется `plugin(observer_module, science_module)`.
2. В существующий `include` раздела `[tool.setuptools.packages.find]`
   добавьте `"my_computation*"`, сохранив остальные пакеты. Добавьте точку подключения:

```toml
[project.entry-points."mission_planner.plugins"]
my_computation = "my_computation:application_plugin"
```

3. Выполните обычную пересборку/установку пакета и перезапустите сервер и worker.
   Библиотеки нового модуля тоже должны быть установлены в их среду.
   Добавление файла без обновления установленного пакета не меняет работающий сервер.

Отдельный регистратор, HTTP-маршрут, JavaScript или кнопка для модуля не нужны.
В разделе **«Конфигурация» → «Вычислительные модули»** он появляется
в списке своего уровня только для поддерживаемого типа задачи.
Поля настроек строятся из `parameters`; `title`, `description` и `x-unit`
дают им понятные подписи. Выбор и параметры сохраняются общей кнопкой
**«Сохранить новую версию»**.

Доступные действия над объектом определяет каталог операций MSB.
Выбор алгоритма не добавляет новую команду: используются общие операции
уровней. TOML регистрирует доверенный код при сборке; JSON проекта выбирает
его имя и не импортирует Python по произвольному пути.

[Сборка и установка в контейнере](../deployment/CONTAINER.md).
Ниже также показан вариант отдельного устанавливаемого пакета.

## Пример: SciPy: дифференциальная эволюция

В этом примере алгоритм поиска находится в библиотеке SciPy, а физические
оценки выполняет планировщик. Связующий Python-модуль переводит числовые
предложения через `DecisionCodec`, вызывает общий `evaluator` и возвращает
сводку реально оценённых вариантов. Он не содержит собственной модели
антенны или научных задержек.

Полный модуль — [external_optimizer.py](../../tutorials/optimization/external_optimizer.py).
В нём функция `optimize(intent, context)` содержит только поиск и перевод
переменных. `optimizer_module = Module(...)` объявляет её входы и настройки,
а `application_plugin = plugin(optimizer_module)` публикует модуль.
`ScipyPlanOptimizer()` возвращает готовый общий адаптер для прямого Python API;
собственного класса движка в примере нет.

## Как пример использует общую связку

`DecisionCodec` нужен по содержательной причине: числовой вектор SciPy должен
стать вариантом научной задачи. Реальную оценку получает общий контекст:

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
она выдаёт `OPTIMIZER_OBJECTIVE_UNSUPPORTED`, не складывая их с неявными
весами.

## Публичный интерфейс адаптера

```python
ScipyPlanOptimizer.optimize(intent, variables, evaluator, directory,
    *, mode='pareto', maxiter=1, popsize=5, control=None, progress=None)
```

| Аргумент | Смысл |
| --- | --- |
| `intent` | Исходная задача с критериями и физическими условиями |
| `variables` | Границы и виды изменяемых величин для `DecisionCodec` |
| `evaluator` | Функция приложения, возвращающая настоящий `PlanEvaluation` |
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

Алгоритм выбирается именем `example-scipy-de` в `scenario.profile.outer`.
Его собственные параметры передаются одним словарём:

```python
result = planner.optimize(intent, variables=variables,
                          parameters={'maxiter': 1, 'popsize': 5})
```

Здесь `planner` должен уже иметь зарегистрированное расширение. Для полного
запуска из исходного дерева есть команда:

```bash
python tutorials/optimization/external_optimizer.py --output data/scenarios/external-l1
```

Она сохраняет JSON результата и каталог повторно используемых оценок.
Без `--output` используется временный каталог. Сам импорт файла расчёт
не запускает.

Прежние параметры встроенного NSGA можно по-прежнему передавать как
`generations=...`, `population=...` либо внутри `parameters`. Они
не становятся обязательными аргументами внешнего алгоритма SciPy.
Если параметр присутствует в обеих формах с разными значениями, возникает
`OPTIMIZER_PARAMETERS_CONFLICT`.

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
dependencies = ["asc-mission-planner", "scipy==1.16.2"]

[project.entry-points."mission_planner.plugins"]
scipy_plan_optimizer = "scipy_plan_optimizer:application_plugin"

[tool.setuptools.packages.find]
where = ["src"]
```

После установки пакета новый процесс приложения обнаруживает его через
обычный `mission_planner.plugins`. В реестр добавляется отдельный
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

Второй запускает настоящий малый поиск и повторяет его с теми же входами.
Количество операций `evaluate` берётся из журнала затрат приложения:

<!-- example: runnable external_l1_real_search_and_cache -->
```python
from tempfile import TemporaryDirectory
from pathlib import Path
from scipy_plan_optimizer import example_intent
from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import MissionProject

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
from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import MissionProject

intent, variables = example_intent()
project = MissionProject(name='rejected-scipy-parameter')
project.add_item(intent)
with TemporaryDirectory() as directory:
    planner = MissionPlanner(project, run_directory=Path(directory))
    response = planner.optimize(intent, variables=variables,
        parameters={'temperature': 300}, raise_on_error=False)
    assert not response.ok and response.error_type == 'PlannerError'
    assert response.error.startswith('OPTIMIZER_PARAMETERS_INVALID:')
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
| `OPTIMIZER_CONTRACT_INVALID` | Нет метода, схема режима неверна или Python-сигнатура не принимает объявленные аргументы |
| `OPTIMIZER_MODE_UNAVAILABLE` | Этот режим не объявлен внешним модулем |
| `OPTIMIZER_PARAMETERS_INVALID` | Неизвестные, неконечные или недопустимые параметры |
| `OPTIMIZER_PARAMETERS_CONFLICT` | Два разных значения одного параметра |
| `OPTIMIZER_INPUT_INVALID` | Нет непустого списка входов нужного режима либо передан список другого режима |
| `OPTIMIZER_RESULT_INVALID` | Ответ не удовлетворяет общему формату, счётчикам или единицам |
| `OPTIMIZER_OBJECTIVE_UNSUPPORTED` | Пример SciPy получил несколько критериев вместо одного |

Через `MissionPlanner` ответ с ошибкой удобно читать с
`raise_on_error=False`: проверяются `response.ok`, `response.error_type`
и `response.error`. Это позволяет сохранить программную причину отдельно
от результата физического оценивания.
