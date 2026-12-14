# ARIADNA: задержки наземных и космических баз

ARIADNA получает координаты станций, направления источников, время, ориентацию Земли и эфемериды планет. Для космической станции задайте орбиту. Выход содержит полиномы станционных задержек и координат u, v, w на коротких интервалах. Разность двух станционных результатов задаёт базу интерферометра.

Планировщик использует полную внешнюю `Interferometer_Delay_Model` через её
Python-модуль `ariadna`. Подготовка CFX, перевод единиц входных ПВЗ и чтение
полиномов находятся в соединительных модулях планировщика. Собственной
замены физической модели задержки в них нет. Без установленной библиотеки
или обязательных данных научный запрос завершается ошибкой; планирование
без научных метрик остаётся отдельным режимом.

Для проверки workflow отдельно доступен `ariadna_nominal`:
[номинальный интерфейс](../L4_science/WORKFLOW.md) передаёт служебные записи,
не вызывает перечисленные ниже физические функции и не требует научных файлов.
Его результат явно помечен как заглушка с недоступными научными показателями.

## Какие модули использовать

| Задача | Точка входа |
| --- | --- |
| Получить задержки из готовых файлов CFX, EOP, JPL и при необходимости SCF | `compute_polynomials(...)` |
| Рассчитать задержки исполненной наземной сети, включая сдвиги ПВЗ | `AriadnaEopProgram(scenario, actions)` |
| Рассчитать космические базы из исполненных сканов и орбиты L3 | `AriadnaSpaceProgram(execution, actions, ...)` |
| Получить станционные результаты для разных орбит нескольких КА | `AriadnaArrayProgram(programs)` или `AriadnaArrayProgram.from_system(...)` |
| Получить измерения с шумом и восстановить ПВЗ | `MissionPlanner.synthesize` и `infer`, [глава ПВЗ](../L4_science/astrometry/eop.md) |

Наиболее короткий путь в блокноте — передать исполнение соответствующему
классу программы. Низкоуровневый файловый вызов полезен для сравнения с
внешним расчётом и для собственных готовых входов.

## Входные файлы и их физический смысл

| Вход | Что он задаёт |
| --- | --- |
| `cfx_path` | Наземные станции, источники и интервалы сканов в формате CFX |
| `ephemeris_path` | Локальный двоичный файл планетных эфемерид JPL |
| `eop_path` | Таблицу ориентации Земли EOP C04 |
| Каталоги рядом с EOP | `VLBI_ocload_40.cat`, `VLBI_atmload4_12.cat`, `antenna-info.cat` |
| `orbit_path` | Орбиту космической станции в SCF; для наземной сети не передаётся |

Путь EOP одновременно определяет каталог сопутствующих таблиц. Нельзя
перенести один файл EOP в другую папку и ожидать, что остальные таблицы
найдутся автоматически. `ariadna_data.catalogue_directory()` возвращает
каталоги, поставляемые с установленной библиотекой. Слово `now` в имени
EOP-файла не означает автоматического обновления через сеть: это локальный
снимок данных с собственной областью покрытия.

При подготовке программ планировщика EOP должен иметь 14 строк заголовка
и 16 числовых колонок в строке данных. Нужны ежедневные опорные строки
от трёх суток перед первым сканом до трёх суток после последнего.
Один объект программы принимает сканы в пределах трёх календарных суток.
Конкретная эпоха эксперимента должна попадать и в область EOP, и в область
планетных эфемерид.

<!-- example: runnable ariadna_local_inputs -->
```python
from pathlib import Path
import ariadna_data
from planner.plugins.science.astrometry.ariadna import file_identity

catalogue = Path(ariadna_data.catalogue_directory())
eop = catalogue / 'EOPC04_14_IAU2000_62-now.cat'
identity = file_identity(eop)
assert identity['size_bytes'] > 0
for name in ('VLBI_ocload_40.cat', 'VLBI_atmload4_12.cat', 'antenna-info.cat'):
    assert (catalogue / name).is_file()
print('Каталог научных входов:', catalogue)
```

`file_identity(path)` проверяет наличие непустого файла и возвращает его
абсолютный путь, размер в байтах и служебный отпечаток содержимого. Отпечаток
нужен сохранённому расчёту для проверки неизменности входов. Его не требуется
сравнивать вручную. `runtime_manifest()` возвращает описание установленного
пакета и его файлов либо `None`, если пакет отсутствует; загрузку C++ при
этом не выполняет. Наличие такого описания ещё не проверяет пригодность
ваших научных входов.

## `compute_polynomials(...)` — расчёт по файлам

<!-- example: signature planner.plugins.science.astrometry.ariadna:compute_polynomials -->
```python
compute_polynomials(
    *, cfx_path, ephemeris_path, eop_path, orbit_path=None,
    block_s=60.0, degree=5, sample_s=6.0, tropo=True,
)
```

Все аргументы передаются по имени. Пути могут быть строками или `Path`.

| Аргумент | Значение и ограничение |
| --- | --- |
| `block_s` | Длительность блока полинома, с; положительная, меньше суток |
| `degree` | Неотрицательная целая степень полинома |
| `sample_s` | Положительный шаг отсчётов полной модели для построения полинома, с |
| `tropo` | Явный `bool`, передаваемый внешней модели для включения тропосферы |
| `orbit_path` | Обязателен, если CFX содержит космическую станцию `RASTRON` или `orb_file` |

Частые отсчёты и высокая степень сами по себе не являются гарантией
точности интерполяции. Эти настройки определяют представление результата
внешней модели; требуемая точность проверяется для выбранного опыта.

Функция загружает установленное двоичное расширение, проверяет обязательные
файлы, инициализирует JPL и вызывает публичный API библиотеки:
`ariadna.init_ephemeris(path)` и
`ariadna.compute_task_polys(cfx, orbit, eop=..., block=..., degree=..., sample=..., tropo=...)`.
В одном процессе вызовы защищены от одновременной смены общего файла JPL.
Вызов учитывается в бюджете внешних расчётов. Изменение входного файла во
время вычисления вызывает `0273_DELAY_MODEL_INPUT_CHANGED`.

Результат — `PolynomialResult(stations, provenance)`. `stations` содержит
коэффициенты, `provenance` — настройки, использованные файлы, единицы и
соглашение о знаке. Для записи в JSON подходит `dataclasses.asdict(result)`.
У результата нет метода `to_dict()`.

## `PolynomialResult.sample` — значение внутри блока

<!-- example: signature planner.plugins.science.astrometry.ariadna:PolynomialResult.sample,PolynomialResult.baseline -->
```python
result.sample(station, source, *, mjd, utc)
result.baseline(station_a, station_b, source, *, mjd, utc)
```

`station` и `source` здесь — **имена внешнего CFX**, а не обязательно
идентификаторы планировщика. `mjd` — целое число суток, `utc` — доля суток
UTC от нуля включительно до единицы исключительно. Их нельзя заменить
десятичным MJD в одном аргументе или секундами в `utc`.

Каждый блок в `result.stations[station]` содержит `source`, `mjd`,
`utc_start`, `utc_stop` и четыре списка коэффициентов:
`delay_s`, `u_s`, `v_s`, `w_s`. Для каждого из них

$$
f(t)=c_0+c_1\Delta t+\ldots+c_d\Delta t^d,\qquad
 \Delta t=86400\big[(\mathrm{MJD}-\mathrm{MJD}_0)
                         +(\mathrm{UTC}-\mathrm{UTC}_0)\big].
$$

Δt измеряется в секундах; коэффициент `c_k` имеет размерность

$$
\mathrm{s}^{1-k}.
$$

Метод `sample` возвращает словарь с четырьмя значениями в
**секундах**, включая u, v, w. На общей границе двух блоков выбирается
следующий подходящий блок. Вне покрытия выдаётся `0272_DELAY_MODEL_COVERAGE`;
экстраполяции нет.

Для базы используется одно соглашение:

$$
(\tau,u,v,w)_{ab}=(\tau,u,v,w)_b-(\tau,u,v,w)_a.
$$

При перестановке станций меняется знак всех четырёх величин. Для частоты
ν в герцах координаты в длинах волн равны

$$
(u_\lambda,v_\lambda,w_\lambda)=\nu(u_s,v_s,w_s).
$$

Умножение на скорость света вместо частоты даёт координаты в метрах.
Смешивать эти два представления в операторе видности нельзя.

## `AriadnaEopProgram` — наземные станции и поправки ПВЗ

<!-- example: fragment eop -->
```python
program = AriadnaEopProgram(scenario, actions)
result = program.calculate(offsets=(0.0, 0.0, 0.0))
delay_s = program.delay(result, source, station_a, station_b, time_s)
```

`actions` содержит выбранные исполненные научные сканы. Координаты станций
берутся из `scenario.config['stations'][...]['ecef_m']`, источники — из
`sources`. В `science.delay_model` обязательны:

| Поле | Содержимое |
| --- | --- |
| `engine` | Строка `'ariadna'` |
| `ephemeris_path`, `eop_path` | Пути к локальным данным |
| `stations` | Словарь дополнительных параметров по `station_id` |
| `derivative_steps` | Положительные `xp_rad`, `yp_rad`, `ut1_s` |

Допускаются также `block_s`, `degree`, `sample_s`. В наземной программе
тропосфера включена. Каждая запись `delay_model.stations[station_id]`
содержит ровно следующие поля:

| Поле | Смысл |
| --- | --- |
| `name` | Уникальное имя станции из внешних каталогов; до 16 латинских букв, цифр, `_` или `-` |
| `velocity_m_per_year` | Три компонента скорости изменения координат, м/год |
| `coordinate_epoch_mjd` | Эпоха координат в MJD, больше 1 |
| `axis_offset_m` | Смещение осей, м |
| `mount` | Тип монтировки: `AZEL`, `EQUA`, `XYEW` или `XYNS` |

`calculate(offsets)` принимает три конечных постоянных смещения
в радианах, радианах и секундах соответственно:

$$
(\delta x_p,\delta y_p,\delta UT1)
$$

Метод создаёт временную копию нужного участка EOP, переводит углы в угловые секунды и вызывает полную
модель. Исходные каталоги пользователя не редактируются. `program.provenance`
накапливает описание вызовов и их смещений.

В `delay` используются идентификаторы станций и источника **планировщика**,
а `time_s` отсчитывается от эпохи сценария. Класс сам сопоставляет их
именам CFX и возвращает задержку второй станции минус первой.

Самостоятельный пример с одним выполненным сканом:

<!-- example: runnable ariadna_earth_baseline -->
```python
from runpy import run_path
from planner import MissionPlanner
from planner.domain import MissionProject
from planner.plugins.science.astrometry.antennaarray import EopObservationEngine
from planner.plugins.science.astrometry.ariadna_eop import AriadnaEopProgram

intent = run_path('tutorials/astrometry/02_eop_example.py')['make_intent'](
    'build/aps/projects/model-inputs/models/ariadna/linux_p1550p2650.440t')
project = MissionProject(name='ariadna-earth-baseline')
project.add_item(intent)
planner = MissionPlanner(project)
execution = planner.simulate(planner.check(planner.schedule(intent)), seed=42)
assert execution.success
exposures = set(EopObservationEngine().exposure_actions(execution.schedule))
actions = [a for a in execution.executed_actions if a.name in exposures]
program = AriadnaEopProgram(execution.schedule.scenario, actions)
result = program.calculate()
scan = actions[0]
a, b = scan.resources[:2]
t = scan.start_s + scan.duration_s / 2
forward = program.delay(result, scan.target_id, a, b, t)
reverse = program.delay(result, scan.target_id, b, a, t)
assert forward == -reverse
print('Задержка базы, с:', forward)
```

## Файловый вызов и сохранение коэффициентов

Этот пример тоже самодостаточен. Он использует тот же учебный ввод,
формирует CFX, вызывает `compute_polynomials` и читает результат после
преобразования в обычные словари JSON. Временный CFX удаляется при выходе
из блока; массив коэффициентов остаётся в памяти.

<!-- example: runnable ariadna_polynomial_roundtrip -->
```python
from dataclasses import asdict
from pathlib import Path
from runpy import run_path
from tempfile import TemporaryDirectory
import json
from planner import MissionPlanner
from planner.domain import MissionProject
from planner.plugins.science.astrometry.ariadna import (
    PolynomialResult, compute_polynomials,
)
from planner.plugins.science.astrometry.ariadna_cfx import CfxProgram, instant
from planner.plugins.science.astrometry.antennaarray import EopObservationEngine

intent = run_path('tutorials/astrometry/02_eop_example.py')['make_intent'](
    'build/aps/projects/model-inputs/models/ariadna/linux_p1550p2650.440t')
project = MissionProject(name='ariadna-file-api')
project.add_item(intent)
planner = MissionPlanner(project)
execution = planner.simulate(planner.check(planner.schedule(intent)), seed=42)
exposures = set(EopObservationEngine().exposure_actions(execution.schedule))
actions = [a for a in execution.executed_actions if a.name in exposures]
configuration = intent.scenario.config['science']['delay_model']
program = CfxProgram(intent.scenario, actions, configuration)
with TemporaryDirectory() as temporary:
    cfx = Path(temporary) / 'execution.cfx'
    cfx.write_text(program.cfx)
    result = compute_polynomials(cfx_path=cfx,
        ephemeris_path=configuration['ephemeris_path'],
        eop_path=configuration['eop_path'], block_s=30, sample_s=6, degree=5)
    restored = PolynomialResult(**json.loads(json.dumps(asdict(result))))

scan = actions[0]
mjd, utc, _, _ = instant(program.epoch, scan.start_s + scan.duration_s / 2)
a, b = [program.station_names[s] for s in scan.resources[:2]]
source = program.source_names[scan.target_id]
value = restored.baseline(a, b, source, mjd=mjd, utc=utc)
assert value == result.baseline(a, b, source, mjd=mjd, utc=utc)
frequency_hz = 8.4e9
print('Задержка, с:', value['delay_s'])
print('u, v в длинах волн:', frequency_hz * value['u_s'], frequency_hz * value['v_s'])
```

## `AriadnaSpaceProgram` — орбита из физического исполнения

<!-- example: fragment spacecraft -->
```python
program = AriadnaSpaceProgram(execution, actions, station_members=None, sources=None,
                             configuration=None)
result = program.calculate()
values = program.baseline(result, source_id, station_id, time_s)
```

[Сценарий КРСДБ](../L4_science/spacecraft/interferometry.md) собирает полный вход. Передайте научные настройки в `configuration`, чтобы сохранить исходный физический сценарий L3. При `None` используются `scenario.config['science']['delay_model']`. В `execution` нужна орбитальная телеметрия L3, в `actions` — выбранные исполненные сканы. В `station_members` ключ `action.name` связывает скан со списком `[station_id, ...]`. По умолчанию каждый скан использует все станции сценария. В `sources` можно передать источники по ID.

В `science.delay_model` нужны `engine`, `ephemeris_path`, `eop_path`,
`stations`, `orbit_frame='GCRS'` и положительный `orbit_max_gap_s`.
Дополнительные поля: `block_s`, `degree`, `sample_s`, `tropo`.
Параметры наземных станций совпадают с описанными выше.

Орбита берётся только из строк `execution.telemetry` с `table='ephemeris'`.
Каждая строка содержит `time_s`, `coord_x/y/z` и `vel_x/y/z`.
`execution.telemetry_units` должен явно объявлять соответственно `s`, `km`
и `km/s`. Требуются минимум три конечных состояния со строго возрастающим
временем и промежутками не больше `orbit_max_gap_s`.

### Почему орбита нужна за пределами скана

Внешняя модель строит полином по опорным отсчётам вокруг интервала. Для
шага h (`sample_s`) и блока B (`block_s`) требуется запас

$$
P=\max(\lceil B/h\rceil,10)h.
$$

Для скана с началом `t_0` и длительностью T покрытие должно включать

$$
[t_0-P,\ t_0+\lceil T/h\rceil h+P].
$$

При проверке близких целых отношений
реализация учитывает погрешность вычислений с плавающей точкой.

Например, для блока 60 с и шага 6 с запас составляет 60 с с каждой стороны
с учётом округления правой границы. Состояния лишь между началом и концом
скана недостаточны. Класс не дописывает искусственные состояния и
не экстраполирует орбиту. Границы требуемого и фактического покрытия
появляются в `program.coverage` и происхождении результата.

`calculate()` записывает состояния в временный SCF с системой GCRS и
геоцентрическим началом. В текущем внешнем вычислителе скорость и ускорение
для задержек получаются производными сплайна положений. Переданные скорости
сохраняются во входе SCF; их наличие не означает, что внешняя интерполяция
непосредственно использует именно эти значения.

Начало космического скана должно попадать на целую секунду UTC.
Орбитальный фрагмент и скан не могут пересекать дополнительную секунду UTC
в неподдерживаемом представлении. Нарушение вызывает
`0284_DELAY_MODEL_TIME_UNSUPPORTED`, а не скрытый сдвиг времени.

В CFX имя космической станции фиксировано внешним API как `RASTRON`.
Это имя не выбирает реальный аппарат и не подставляет его орбиту.
`program.baseline(...)` возвращает **космос минус наземная станция** для
задержки и всех трёх координат, в секундах. Следует сохранять этот знак
при построении комплексных видностей.

## `AriadnaArrayProgram` — разные орбиты в общей программе

Публичный нативный вызов принимает один файл орбиты. Для нескольких бортов
`AriadnaArrayProgram` делает последовательные полные вызовы с одинаковым CFX
и разными SCF. CFX здесь задаёт одинаковые источник и интервалы, а имя
`RASTRON` в каждом вызове обозначает именно переданный борт. Коэффициенты
станционных полиномов копируются без изменения; собственной модели задержки
в соединительном классе нет.

<!-- example: fragment array -->
```python
from planner.plugins.science.astrometry.ariadna_array import AriadnaArrayProgram
from planner.plugins.science.spacecraft.ariadna_orbit import AriadnaSpaceProgram

# execution_a/b и actions_a/b — подготовленные входы L3 и выбранные сканы.
array = AriadnaArrayProgram({
    'space-a': AriadnaSpaceProgram(execution_a, actions_a),
    'space-b': AriadnaSpaceProgram(execution_b, actions_b),
})
polynomials = array.calculate()
values = array.baseline(polynomials, source_id, 'space-a', 'space-b', time_s)
```

Обе программы должны описывать одинаковые эпоху, источники, сканы, наземные
станции, научные файлы и настройки полиномов. Разными остаются орбиты и пределы
шага их исходной телеметрии. Конструктор делает независимые копии подготовленных
программ. Несогласованность CFX или настроек отклоняется до нативного расчёта.

В `polynomials.stations` борта получают имена ключей словаря, например
`space-a` и `space-b`. Наземные участники получают `station_id` из входов
планировщика. Их коэффициенты должны совпасть во всех вызовах и сохраняются
один раз. Можно передать программы без наземных станций; фиктивный наземный
телескоп для космос–космос не нужен.

Метод `baseline(result, source_id, station_a, station_b, time_s)` принимает
логическое имя источника и секунды от общей эпохи. Он возвращает вторую
станцию минус первую для задержки и всех координат, в s. Для прямого чтения
`PolynomialResult.sample` остаются внешнее имя источника, MJD и UTC; перевод
имён хранится в `array.source_names`. Результат другого массива не принимается.

Общие входы, двоичный модуль, настройки и станционные соглашения сравниваются
также после каждого расчёта. Изменение общих файлов между вызовами вызывает
ошибку; частичный набор коэффициентов не выдаётся как завершённый общий результат.
В происхождении результата сохраняются `native_calls` для всех бортов,
их отдельные орбиты и подтверждённые интервалы покрытия.

Внешняя модель обнуляет накопленный релятивистский ход бортовых часов в начале
каждого скана. Одинаковое начало CFX поэтому является существенным требованием,
а не только удобством нумерации блоков. Реальные смещения часов и качество
калибровки приёмников из этого соглашения не следуют.

### Из одного общего исполнения планировщика

<!-- example: fragment system -->
```python
array = AriadnaArrayProgram.from_system(
    planner, execution,
    input_refs=['spacecraft-a-input', 'spacecraft-b-input'],
    observation_ids=['joint-scan'], configuration=delay_configuration,
)
```

В `input_refs` передайте имена физических входов сохранённого исполнения L3.
Если имя участника отличается от имени входа, задайте словарь, например
`input_refs={'КА-1': 'first_copy', 'КА-2': 'second'}`. В этом случае для
`baseline` используйте имена «КА-1» и «КА-2». Так можно заменить физическую
модель и сохранить порядок участников базы.

В `observation_ids` выберите общие наблюдения. Без этого аргумента метод
берёт все полностью исполненные общие наблюдения. Каждый выбранный борт
должен участвовать в каждом из них. Метод сопоставляет локальные имена
источников с объектами мира.

В `configuration` укажите систему GCRS, допустимый промежуток между
отсчётами орбиты и файлы ARIADNA. Для пары аппаратов задайте `stations={}`.
Для наземного наблюдателя передайте также `ground_participants` с полями
`input_ref` и `station_id` у каждого участника. Его имя должно совпадать
с ключом в `stations`. Координаты берутся из исполнения станции.

Метод использует `iter_system_executions` для проверки сохранённых результатов.
Он не запускает L3 повторно и не расширяет орбитальный ряд за его покрытие.
Полный пример создания двух аппаратов и расчёта —
[космос–космос](../experiment/scenarios/space_space_vlbi.md).
Здесь считаются задержки и координаты баз. Доступность доставленных записей,
шум, калибровки и совместные видности остаются отдельной обработкой;
в происхождении `record_availability_checked` имеет значение `False`.

## Ошибки, которые нужно различать

| Код | Что проверять |
| --- | --- |
| `0280_DELAY_MODEL_REQUIRED` | Выбран ли научный режим и задана ли конфигурация ARIADNA |
| `0285_DELAY_MODEL_UNAVAILABLE` | Установлены ли полный двоичный модуль и пакет каталогов |
| `0271_DELAY_MODEL_CONFIG_INVALID` | Полноту параметров станции, шаги, степень и допустимые поля |
| `0274_DELAY_MODEL_INPUT_INVALID` | Доступность и формат файлов, сопутствующие каталоги; длину путей EOP/каталогов в пределах внешнего API |
| `0272_DELAY_MODEL_COVERAGE` | Область EOP и полиномов для указанного источника, станции и времени |
| `0278_DELAY_MODEL_ORBIT_UNITS`, `ORBIT_INVALID`, `ORBIT_GAP`, `ORBIT_COVERAGE` с префиксом `DELAY_MODEL_` | Единицы, полноту, шаг и протяжённость телеметрии L3 |
| `0273_DELAY_MODEL_INPUT_CHANGED` | Не изменился ли научный вход в ходе расчёта |
| `0266_DELAY_MODEL_ARRAY_CONTEXT` | Совпадают ли эпоха, источники, сканы и общие настройки разных бортов |
| `0267_DELAY_MODEL_ARRAY_INPUT_CHANGED`, `0269_DELAY_MODEL_ARRAY_REFERENCE` | Не изменились ли общие данные между вызовами, совпадают ли станционные соглашения и наземные результаты |
| `1451_SYSTEM_SCIENCE_EXECUTION_MISSING`, `1449_SYSTEM_SCIENCE_EXECUTION_CHANGED` | Сохранены ли нужные L3 и совпадает ли их содержимое с подтверждением общего исполнения |

Описания функций соответствуют [общему коннектору](../../../src/planner/plugins/science/astrometry/ariadna.py),
[наземной программе](../../../src/planner/plugins/science/astrometry/ariadna_eop.py),
[формату CFX](../../../src/planner/plugins/science/astrometry/ariadna_cfx.py)
и [космической программе](../../../src/planner/plugins/science/spacecraft/ariadna_orbit.py).
Несколько орбит связывает [AriadnaArrayProgram](../../../src/planner/plugins/science/astrometry/ariadna_array.py).
