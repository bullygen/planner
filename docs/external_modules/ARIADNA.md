# ARIADNA: задержки наземных и космических баз

ARIADNA получает координаты станций, направления радиоисточников, время,
ориентацию Земли и планетные эфемериды. Для космической станции дополнительно
нужна её орбита. Результат — станционные задержки и координаты u, v, w,
представленные полиномами на коротких интервалах времени. Разность двух
станционных результатов задаёт базу интерферометра.

Планировщик использует полную внешнюю `Interferometer_Delay_Model` через её
Python-модуль `ariadna`. Подготовка CFX, перевод единиц входных ПВЗ и чтение
полиномов находятся в соединительных модулях планировщика. Собственной
замены физической модели задержки в них нет. Без установленной библиотеки
или обязательных данных научный запрос завершается ошибкой; планирование
без научных метрик остаётся отдельным режимом.

## Какие модули использовать

| Задача | Точка входа |
| --- | --- |
| Получить задержки из готовых файлов CFX, EOP, JPL и при необходимости SCF | `compute_polynomials(...)` |
| Рассчитать задержки исполненной наземной сети, включая сдвиги ПВЗ | `AriadnaEopProgram(scenario, actions)` |
| Рассчитать космические базы из исполненных сканов и орбиты L3 | `AriadnaSpaceProgram(execution, actions, ...)` |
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
from mission_planner.plugins.science.astrometry.ariadna import file_identity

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
время вычисления вызывает `DELAY_MODEL_INPUT_CHANGED`.

Результат — `PolynomialResult(stations, provenance)`. `stations` содержит
коэффициенты, `provenance` — настройки, использованные файлы, единицы и
соглашение о знаке. Для записи в JSON подходит `dataclasses.asdict(result)`.
У результата нет метода `to_dict()`.

## `PolynomialResult.sample` — значение внутри блока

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
следующий подходящий блок. Вне покрытия выдаётся `DELAY_MODEL_COVERAGE`;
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
from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import MissionProject
from mission_planner.plugins.science.astrometry.antennaarray import EopObservationEngine
from mission_planner.plugins.science.astrometry.ariadna_eop import AriadnaEopProgram

intent = run_path('tutorials/astrometry/eop_example.py')['make_intent'](
    'data/system/science/ariadna/linux_p1550p2650.440t')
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
from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import MissionProject
from mission_planner.plugins.science.astrometry.ariadna import (
    PolynomialResult, compute_polynomials,
)
from mission_planner.plugins.science.astrometry.ariadna_cfx import CfxProgram, instant
from mission_planner.plugins.science.astrometry.antennaarray import EopObservationEngine

intent = run_path('tutorials/astrometry/eop_example.py')['make_intent'](
    'data/system/science/ariadna/linux_p1550p2650.440t')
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

```python
program = AriadnaSpaceProgram(execution, actions, station_members=None, sources=None)
result = program.calculate()
values = program.baseline(result, source_id, station_id, time_s)
```

Это описание сигнатур; полный вход создаёт
[сценарий КРСДБ](../L4_science/spacecraft/interferometry.md).
`execution` должен содержать орбитальную телеметрию L3. `actions` — выбранные
исполненные сканы. `station_members` при необходимости задаёт словарь
`action.name -> [station_id, ...]`; без него каждый скан использует все
станции сценария. `sources` позволяет передать словарь источников по ID.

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
`DELAY_MODEL_TIME_UNSUPPORTED`, а не скрытый сдвиг времени.

В CFX имя космической станции фиксировано внешним API как `RASTRON`.
Это имя не выбирает реальный аппарат и не подставляет его орбиту.
`program.baseline(...)` возвращает **космос минус наземная станция** для
задержки и всех трёх координат, в секундах. Следует сохранять этот знак
при построении комплексных видностей.

## Ошибки, которые нужно различать

| Код | Что проверять |
| --- | --- |
| `DELAY_MODEL_REQUIRED` | Выбран ли научный режим и задана ли конфигурация ARIADNA |
| `DELAY_MODEL_UNAVAILABLE` | Установлены ли полный двоичный модуль и пакет каталогов |
| `DELAY_MODEL_CONFIG_INVALID` | Полноту параметров станции, шаги, степень и допустимые поля |
| `DELAY_MODEL_INPUT_INVALID` | Доступность и формат файлов, сопутствующие каталоги; длину путей EOP/каталогов в пределах внешнего API |
| `DELAY_MODEL_COVERAGE` | Область EOP и полиномов для указанного источника, станции и времени |
| `DELAY_MODEL_ORBIT_UNITS`, `ORBIT_INVALID`, `ORBIT_GAP`, `ORBIT_COVERAGE` с префиксом `DELAY_MODEL_` | Единицы, полноту, шаг и протяжённость телеметрии L3 |
| `DELAY_MODEL_INPUT_CHANGED` | Не изменился ли научный вход в ходе расчёта |

Описания функций соответствуют [общему коннектору](../../src/mission_planner/plugins/science/astrometry/ariadna.py),
[наземной программе](../../src/mission_planner/plugins/science/astrometry/ariadna_eop.py),
[формату CFX](../../src/mission_planner/plugins/science/astrometry/ariadna_cfx.py)
и [космической программе](../../src/mission_planner/plugins/science/spacecraft/ariadna_orbit.py).
