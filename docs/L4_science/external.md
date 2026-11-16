# Подключение внешних научных модулей (L4)

## Что нужно написать и зачем

Нужны две содержательные функции, которые могут находиться в одном файле:
generate(execution, context) формирует измерения через context.dataset(...),
а infer(dataset, context) возвращает context.science(metrics=..., units=...,
inference=...). Это позволяет повторять обработку сохранённых измерений
без нового исполнения и новой реализации шума.
Генератор выбирает пригодные исполненные интервалы; обработчик определяет
идентифицируемость параметров и их неопределённость. Неизвестное возвращается
как None. Имена результатов, связь с расписанием и контроль целостности
данных предоставляет ядро.
Для генератора и обработчика объявляются Module с уровнями L4.generate и
L4.infer. data_schema задаёт формат измерений, observation_kinds — виды научных
действий для экспозиции. Эти сведения нельзя угадать автоматически.

Во всех уровнях вычислительная функция принимает **вход и context**.
Вход этой главы — `TwinRunResult / SyntheticDataset`. Класс MSB или новую команду приложения
создавать не требуется. Существующие проверки типов, единиц, принадлежности
результата и неизменности исходных данных остаются на общей границе.

Остальное объявляется одним `Module`. Ниже `generate` — ваша функция,
уже определённая в файле или предыдущей ячейке. Для собственного прибора
укажите его сценарий вместо `antennaarray`.

```python
from mission_planner.integration import Module, plugin

module = Module(
    name='my_computation',
    level='L4.generate',
    run=generate,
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
intent.scenario.profile.observation = module.name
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

## Пример: SciPy: измерение и восстановление спектра

Научный модуль отвечает на другой вопрос, чем планировщик и цифровой двойник.
Расписание говорит, когда наблюдать источник. Двойник подтверждает, что
антенны выполнили эти наблюдения. Генератор L4 определяет, какие измерения
получились при заданном приборе и шуме; обработчик восстанавливает физические
параметры по этим измерениям. Выполненная команда сама по себе не является
измерением потока или оценкой его точности.

[Учебный внешний пакет](../../tutorials/antenna/16_external_spectrum.py)
подключает обе части L4 через обычный Python API. SciPy генерирует гауссов шум
и решает нелинейную обратную задачу. В ядро не добавляется отдельный тип
сценария или команда для спектра. Выбор сохраняется в `EngineProfile`,
данные — в `SyntheticDataset`, обработка — в `ScienceEvaluation`.

## Что моделируется

Одна выбранная наземная станция измеряет постоянный радиоисточник в нескольких
диапазонах. Её участие подтверждает выполненный сетевой скан L3. Остальные
станции остаются участниками механической задачи, но их сигналы здесь не
складываются. Это модель полной мощности одного идеального калиброванного
приёмника, а не интерферометрические видности.

В ограниченном диапазоне частот спектр описывается степенным законом:

$$
S(\nu)=S_0\left(\frac{\nu}{\nu_0}\right)^{\alpha}.
$$

Опорная частота задаётся в Hz, плотность потока на ней — в Jy, спектральный
индекс безразмерен. Отрицательный индекс означает убывание потока с частотой.
Источник считается постоянным во времени всей программы. Поглощение,
изменение усиления, структура источника, собственные шумы яркого источника,
ошибки калибровки и длительность смены приёмника в этом примере не моделируются.

RMS шума берётся из публичной функции
[`radiometer_sigma`](../../src/mission_planner/physics/instrumentation/radiometry.py):

$$
\sigma_i=\frac{\mathrm{SEFD}}
{\eta\sqrt{n_{\mathrm{pol}}\,\Delta\nu\,t_i}},\qquad
y_i=S(\nu_i)+\epsilon_i,\qquad
\epsilon_i\sim\mathcal{N}(0,\sigma_i^2).
$$

SEFD характеризует шум приёмной системы в единицах потока. Полоса задаётся
в Hz, а экспозиция — фактической длительностью исполненного действия в
секундах. Поляризации независимы и одинаково чувствительны; эффективность
находится между нулём и единицей. Нулевая линия считается известной и вычтенной.
Отдельное опорное наблюдение «вне источника» не рассчитывается.

Выборка создаётся через
[`scipy.stats.norm`](https://docs.scipy.org/doc/scipy/reference/generated/scipy.stats.norm.html).
Случайное состояние зависит от общего `seed` и ID наблюдения. Поэтому
исключение другого скана не перенумеровывает шум оставшихся измерений.
Повторяемость относится к тем же входам и версиям библиотек; версии входят
в происхождение результата.

В учебной конфигурации источник имеет поток 2 Jy на 2 GHz и индекс −0.7.
Три наблюдения выполняются на 1, 2 и 4 GHz, по 25 секунд. SEFD равна 500 Jy,
полоса — 1 MHz, используются две поляризации и эффективность 0.9. Это
синтетические характеристики для знакомства с API, не паспорт реальной станции.
SEFD, полоса и эффективность в этом примере одинаковы для всех трёх частот.

## Обратная задача и смысл ковариации

Обработчик получает измеренные потоки, частоты и известные RMS ошибок.
Истинные параметры, использованные при генерации, ему для оценки не нужны.
Положительность потока обеспечивается параметром логарифма амплитуды:

$$
a=\ln\!\left(\frac{S_0}{1\,\mathrm{Jy}}\right),\qquad
x_i=\ln\!\left(\frac{\nu_i}{\nu_0}\right),\qquad
m_i=(1\,\mathrm{Jy})\exp(a+\alpha x_i).
$$

Минимизируется сумма квадратов нормированных невязок. Поиск выполняет
[`scipy.optimize.least_squares`](https://docs.scipy.org/doc/scipy/reference/generated/scipy.optimize.least_squares.html)
с `loss='linear'` и явно переданным якобианом:

$$
r_i=\frac{m_i-y_i}{\sigma_i},\qquad
\chi^2=\sum_i r_i^2,\qquad
J_{i,:}=\frac{m_i}{\sigma_i}\begin{pmatrix}1&x_i\end{pmatrix}.
$$

Известные дисперсии здесь не переоцениваются по невязкам. При полном ранге,
сходимости и решении внутри области поиска локальная ковариация получается
из сингулярного разложения якобиана:

$$
C_{a,\alpha}=(J^{\mathsf T}J)^{-1},\qquad
C_{S_0,\alpha}=T\,C_{a,\alpha}\,T^{\mathsf T},\qquad
T=\begin{pmatrix}S_0&0\\0&1\end{pmatrix}.
$$

`flux_sigma_jy` и `index_sigma` — квадратные корни диагонали последней
матрицы. Это локальные формальные неопределённости данной модели. Они не
являются эмпирической ошибкой по серии опытов, доверительными интервалами
произвольной формы или подтверждением реального прибора. Проверка ранга
использует относительный порог `1e-10`; скрытый prior или добавка к диагонали
для исправления вырожденной задачи не вводятся.

Численный пример ограничивает логарифм амплитуды интервалом от −20 до 20,
индекс — от −10 до 10. Если SciPy сообщает активную границу или не успевает
сойтись, оценка и ковариация остаются `None`. Поиск локальный; его сходимость
не доказывает глобальный минимум. Частоты допускаются от 0.1 до 10 опорной,
число измерений — до 64, число вычислений невязок — до 100.

## Как пример использует общую связку

В функции `generate` остаются выбор исполненных интервалов, радиометрическая
формула и вызов `norm.rvs`. Результат оформляется одной строкой:

```python
return context.dataset(records=rows, arrays=arrays, fidelity='synthetic_radiometer',
                       provenance={'demonstration': True, 'hardware_certified': False})
```

Ядро добавляет исходный snapshot, идентичность расписания, seed, описание
модуля и контрольную сумму измерений. `context.exposure_actions()` использует
однократное объявление `observation_kinds=('science_scan',)`.

Функция `infer` вызывает содержательную обратную задачу:

```python
result = fit_spectrum(dataset.records, dataset.arrays['reference_hz'],
    control=context.check, max_nfev=context.parameters['max_nfev'])
return context.science(metrics=metrics, units=units, inference=result,
                       fidelity='synthetic_radiometer')
```

Формирование `metrics` и `units` относится к физическому смыслу результата;
собственный `ScienceEvaluation` с техническими полями писать не нужно.
`observer_module` и `science_module` имеют одну `DATA_SCHEMA`; каждый
публикуется через общий `plugin(...)`. Фабрики `SpectrumObservation()` и
`SpectrumScience()` возвращают эти адаптеры для прямого Python API.
Предел вычислений невязок задаётся общей схемой `parameters` и доступен
как поле HTTPS без отдельного обработчика интерфейса.

## Два подключаемых исполнителя и общий контракт

```python
observer.generate(execution, seed=42)  # TwinRunResult -> SyntheticDataset
science.infer(dataset)                # SyntheticDataset -> ScienceEvaluation
observer.exposure_actions(schedule)   # ID научных действий для экспозиции
```

| Исполнитель | Регистрация | Выбор в snapshot |
| --- | --- | --- |
| `SpectrumObservation` | `kind='observation'`, ID `example-spectrum-observation` | `profile.observation` |
| `SpectrumScience` | `kind='science'`, ID `example-spectrum-fit` | `profile.science` |

Оба имеют `spec: EngineSpec`. `data_schema` в `spec.capabilities` описывает
сериализованный `SyntheticDataset`: у генератора это выход, у обработчика —
вход. Формат проверяется общей границей до сохранения данных и до запуска
обратной задачи. Существующие предметные форматы без такой декларации
продолжают выполнять собственные проверки внутри движка.

Реестр проверяет методы и сигнатуры L4. Общий `run_science` передаёт копию,
отклоняет изменение входа, неверный тип результата, данные другого расписания
или физического snapshot и неконечные числа. Числовые метрики, в том числе
вложенные числовые сводки, требуют явных единиц, распознаваемых Astropy.
`None` и строковый статус неизвестности не превращаются в число. Если модель
вообще не определяет размерность неизвестной величины, единица не выдумывается;
такой результат нельзя использовать как численный критерий L1.

Эта проверка применяется в публичных операциях, сериях расчётов, сохранённых
учебных исполнениях и анализе нескольких научных каналов. В `provenance.l4_call`
сохраняются выбранный движок, метод, идентичность входа и `seed` генерации.
Формат и происхождение помогают проверить соответствие данных; они не
доказывают научную корректность произвольной внешней библиотеки.

Для остановки оба исполнителя принимают `bind_run_control(control)`.
Управление предоставляется объектом с методом `check()`. Генератор проверяет
его между сканами, обработчик — при вычислении невязок. При отдельном вызове
без worker используется общий порт бюджета. После прерывания сохранённый
вход можно рассчитать заново с тем же seed; внутреннее состояние SciPy
этот пример не сохраняет.

## Физические входы и формат измерений

Входы находятся в `scenario.config['external_spectrum']`:

| Поле | Значение |
| --- | --- |
| `station_id`, `target_id` | Одна участвующая станция и один наблюдаемый источник |
| `reference_hz` | Положительная опорная частота в Hz |
| `true_flux_jy`, `true_index` | Истинные параметры синтетического источника; `None` означает неизвестный вход |
| `sefd_jy`, `bandwidth_hz`, `efficiency` | SEFD в Jy, полоса в Hz, безразмерная эффективность; неизвестные допускают `None` |
| `polarizations` | Одна или две независимые поляризации; `None`, если число неизвестно |

Каждая цель содержит `parameters['frequency_hz']`. Генератор сверяет
исполненное действие с исходным: ID, цель, вид, параметры и ресурсы должны
совпасть, фактический интервал должен лежать внутри запланированного.
Укороченное подтверждённое исполнение использует свою длительность.
Неисполненные сканы попадают в `arrays.excluded`, а не в измерения.
Даже при `execution.success=False` доступные подтверждённые действия
могут дать частичный набор данных.

| Поле записи | Смысл |
| --- | --- |
| `observation_id`, `goal_id` | Связь измерения с действием и исходной целью |
| `station_id`, `target_id` | Приёмник и источник; смешивать их в одной оценке нельзя |
| `start_s`, `exposure_s` | Начало и подтверждённая длительность, секунды исходной эпохи |
| `frequency_hz` | Центральная частота, Hz |
| `flux_jy`, `sigma_jy` | Измеренный поток и известный RMS, Jy |

`arrays` содержит `schema_version`, единицы полей, `reference_hz` и причины
исключений. Истинный спектр не входит в функцию `fit_spectrum`: она принимает
только записи и опорную частоту. `measurement_hash` связывает измерения,
единицы и эту частоту. Изменение сохранённой записи требует самостоятельного
нового набора данных, а не молчаливого использования старого происхождения.

Неизвестный источник или приёмник не даёт искусственного нулевого потока:
генератор исключает такие измерения с причиной `unknown_source_or_receiver`.
Если измерений нет, `observations=0` — известное число записей, а физические
параметры и их неопределённости остаются `None`. Одна частота не определяет
оба параметра совместно: статус будет `RANK_DEFICIENT`. Отрицательный
шумовой отсчёт потока допустим и не обрезается до нуля.

## Отдельный Python-пакет

Скопируйте учебный файл в `src/scipy_spectrum_example/__init__.py`
отдельного пакета и создайте рядом с `src` файл `pyproject.toml`:

```toml
[build-system]
requires = ["setuptools>=68"]
build-backend = "setuptools.build_meta"

[project]
name = "example-scipy-spectrum"
version = "0.1.0"
dependencies = ["asc-mission-planner", "scipy>=1.16,<2", "numpy"]

[project.entry-points."mission_planner.plugins"]
scipy_spectrum = "scipy_spectrum_example:application_plugin"

[tool.setuptools.packages.find]
where = ["src"]
```

Установите пакет в среду приложения и worker. Entry point добавляет оба
исполнителя. Программу операций задаёт пользователь. Сам код SciPy не изменяется. Ручная
регистрация в `example_planner` пригодна для блокнота; дочерний процесс
обнаруживает установленное расширение самостоятельно.

## Полный расчёт с явно включённой наукой

<!-- example: runnable external_spectrum_evaluate -->
```python
from scipy_spectrum_example import example_planner

planner, intent = example_planner(science=True)
result = planner.evaluate(intent)
assert result.feasible and result.twin.success
assert result.science.inference['identifiable']
assert result.science.metrics['observations'] == 3
assert result.science.metric_units['reference_flux_jy'] == 'Jy'
print(result.science.metrics)
```

В этом варианте L1 получает формальную неопределённость спектрального индекса
как критерий с единицей `1`. Если она недоступна, `evaluation_status`
возвращает `SCIENCE_OBJECTIVE_UNAVAILABLE`: неизвестная точность не становится нулём.
Вызовы `example_planner()` и `example_intent()` без `science=True` оставляют
науку выключенной и оценивают только расписание. Аналогично командная строка
учебного файла требует явного `--science`.

## Раздельная генерация и обработка

<!-- example: runnable external_spectrum_separate -->
```python
from scipy_spectrum_example import example_planner

planner, intent = example_planner(science=True)
schedule = planner.schedule(intent)
execution = planner.simulate(schedule)
data = planner.synthesize(execution, seed=7)
repeated = planner.synthesize(execution, seed=7)
assert data.records == repeated.records
science = planner.infer(data)
assert science.inference['rank'] == 2
assert science.inference['dof'] == 1
assert science.metrics['index_sigma'] > 0
print(data.records[0], science.inference['covariance'])
```

Так можно сохранить измерения и сравнить несколько обработчиков. Другой
обработчик должен принимать тот же формат и единицы. Выбор его ID делается
в профиле производного набора данных или через механизм
[научных каналов](README.md); исходное исполнение повторять не требуется.

## Отсутствие данных и недостаток частот

Следующий блок проверяет только обратную задачу на явно заданных записях.
Он не имитирует отчёт цифрового двойника и не подтверждает исполнение антенны.

<!-- example: runnable external_spectrum_rank -->
```python
from scipy_spectrum_example import fit_spectrum

empty = fit_spectrum([], reference_hz=2e9)
assert empty['status'] == 'NO_DATA' and empty['estimate'] is None
rows = [{'frequency_hz': 2e9, 'flux_jy': value, 'sigma_jy': 0.1}
        for value in (1.9, 2.0, 2.1)]
unresolved = fit_spectrum(rows, reference_hz=2e9)
assert unresolved['status'] == 'RANK_DEFICIENT'
assert unresolved['estimate'] is None and unresolved['covariance'] is None
```

У `fit_spectrum(records, reference_hz, *, control=None, max_nfev=100)`
аргумент `control` — необязательная функция проверки остановки. Это отличается
от объекта, передаваемого исполнителю через `bind_run_control`: метод
исполнителя передаёт в численную функцию свой вызов `check_control`.

## Запуск установленного пакета отдельным worker

<!-- example: runnable external_spectrum_worker -->
```python
from tempfile import TemporaryDirectory
from scipy_spectrum_example import WORKFLOW, example_intent
from mission_planner.app.scenario_runner import run
from mission_planner.storage.local_project_store import ProjectStore

with TemporaryDirectory() as directory:
    receipt = run(WORKFLOW, data_root=directory, project_id='spectrum-example',
        source=example_intent(science=True), attributes={'compute_budget': {
            'cpu_count': 1, 'rss_bytes': 1024**3, 'wall_time_s': 30.0,
            'cpu_time_s': 30.0, 'simulator_calls': 20}})
    assert receipt['status'] == 'COMPLETE'
    project = ProjectStore(directory).open('spectrum-example')
    result = project.get_item(receipt['results']['result']['output']['name'])
    assert result.feasible and result.science.metrics['observations'] == 3
    print(result.objectives)
```

## Отказы и точки входа API

| Код или статус | Значение |
| --- | --- |
| `SCIENCE_CONTRACT_INVALID` | Не объявлен нужный метод или неверна схема данных |
| `SCIENCE_DATA_INVALID` | Формат не соответствует выбранному обработчику |
| `OBSERVATION_RESULT_MISMATCH` | Генератор вернул данные другого физического контекста или расписания |
| `SCIENCE_INPUT_CHANGED` | Внешний модуль изменил переданную копию входа; проект не сохраняет такой результат |
| `SCIENCE_UNIT_MISSING` | Числовая метрика не объявила единицу |
| `SCIENCE_DATA_CHANGED` | Изменились измерения, их единицы или опорная частота |
| `NO_DATA`, `RANK_DEFICIENT` | Нет данных или два параметра нельзя определить совместно |
| `NOT_CONVERGED`, `BOUNDARY` | Нет допустимого внутреннего решения в области численного примера |

Общие определения:
[методы и проверка вызова](../../src/mission_planner/app/science.py),
[контроль результатов](../../src/mission_planner/domain/science.py),
[типы L4](../../src/mission_planner/ports/engines.py).
Предметные функции `generate`, `infer`, `fit_spectrum`, `example_intent`
и `example_planner` находятся во внешнем учебном пакете.

[Все уровни внешних модулей](../architecture/EXTENSIONS.md) ·
[Примеры Python](../TUTORIALS.md).
