# SoapAdapter: расчёт орбиты и ориентации аппарата

`soap_adapter` передаёт физический JSON аппарата и команды в C++ SOAP из `soap_development`, проверяет выходы и возвращает результат. SOAP рассчитывает динамику. [L3 планировщика](../L3_simulator/spacecraft/simulator.md) проверяет батарею, накопители, тепловой баланс и пригодность действий.

Основная точка входа — `from soap_adapter import SoapAdapter`.
Для команд используется `SoapAction`, для явного сериализуемого запроса —
`SimulatorRequest`. Библиотекой можно пользоваться и без установки самого
планировщика, если её зависимости и SOAP runtime уже подготовлены.

## Запросы и ответы в сохраняемом проекте

Планировщик хранит границу вызова в общих MSB-объектах
`SimulatorRequestEnvelope` и `SimulatorResultEnvelope` из
`planner.domain`. Их `format_id` содержит версию формата.
Они восстанавливаются без запуска симулятора; физический `payload` остаётся
JSON выбранной библиотеки. Его собственные поля `type` и `content_fields`
не превращаются во вложенные объекты или ссылки MSB.

Полный `payload` с пояснениями полей задаётся в
[самостоятельном примере](../../../tutorials/spacecraft/soap/03_run_propagation.py).
После задания своих параметров его можно сохранить и восстановить:

<!-- example: fixture request -->
```python
import json
from planner.domain import SimulatorRequestEnvelope
from planner.ports.simulator import SimulatorRequest

request = SimulatorRequest(simulator='soap', operation='propagate', payload=payload)
envelope = request.to_envelope()
restored = SimulatorRequestEnvelope.from_dict(json.loads(json.dumps(envelope.to_dict())))
assert restored.fingerprint() == envelope.fingerprint()
assert restored.native_dict() == request.to_dict()
```

Этот блок только готовит и восстанавливает данные. Самостоятельному
`soap_adapter.SoapAdapter.run` можно передать `restored.native_dict()`.
Связующий адаптер planner принимает `soap_adapter.SimulatorRequest`,
`planner.ports.simulator.SimulatorRequest`, запрос MSB и его словарь.
На границе с симулятором можно передать и нативный словарь из шести
полей. Для записи такого запроса в проект преобразуйте его явно вызовом
`SimulatorRequestEnvelope.from_native(fields)`. Для объекта запроса
planner используйте `request.to_envelope()`, как в примере выше.

Ответ из словаря библиотеки преобразуйте явно вызовом
`SimulatorResultEnvelope.from_native(fields, simulator='soap')`. Для результата
связующего адаптера planner используйте `result.to_envelope(simulator='soap')`.
Сохраняйте в проекте полученный объект MSB или его представление `to_dict()`.
Функция `native_result_view(execution.provenance['soap_result'])` из
`planner.domain.simulation` возвращает служебные данные этого вызова.
При чтении сохранённых объектов словарь без типа MSB отклоняется с кодом
`1206_SIMULATOR_REQUEST_INVALID` для запроса или
`1207_SIMULATOR_RESULT_INVALID` для ответа. Для полного вынесенного
состояния сначала вызовите `planner.materialize`. Передача невосстановленного
запроса библиотеке даёт `1205_SIMULATOR_PAYLOAD_NOT_MATERIALIZED`.

Для нового расписания L3 передаёт вход и команды в `propagate`. Проверку
команд выполняет библиотека SOAP. В автономном скрипте задайте `data_root`
явно. Укажите каталог, который содержит `Files` и историю запусков. В APS
[выбор таблиц](../deployment/DEPENDENCIES.md) зависит от проекта.

В объекте MSB `native_artifacts` содержит диагностические пути исходного
процесса, а `artifact_refs` — проверенные переносимые копии. Связующий
`SoapAdapter.capture_result(result, store=store, project_id=...)` копирует
только существующие файлы внутри каталога native-запуска. Их можно разрешить
через `ProjectStore.artifact_path`, который проверяет размер и SHA-256 без
загрузки всего файла в память. При обычном L3 исходная история SOAP остаётся
на месте; телеметрия и научные данные выносятся общим механизмом CAS.

Отсутствующее время вызова остаётся `None`, явно записанный ноль сохраняется.
Общий формат допускает `UNKNOWN`. При этом
конкретный SOAP backend должен соблюдать набор статусов своей установленной
библиотеки. Неподдержанный статус не заменяется `INFEASIBLE`.

## Точность длительностей в отчёте

Текстовый `OutputInfo` хранит длительности с шестью значащими цифрами.
SOAP получает интервалы вычитанием календарных моментов в двойной точности.
Поэтому запрошенные 10 s могут быть записаны как 9.99999 s.
`soap_adapter.output_info.duration_roundoff_s(start_time_utc, seconds)`
возвращает границу округления в секундах для сопоставления такого отчёта
с командой. Она учитывает представление календарных моментов и печать числа.

<!-- example: runnable roundoff -->
```python
from soap_adapter.output_info import duration_roundoff_s

reported = 9.99999
roundoff = duration_roundoff_s('2014-08-23T08:29:43Z', reported)
assert abs(reported - 10.0) <= roundoff
```

Это точность формата, а не разрешение нарушать время или наведение.
Исходные значения `DURATION` и `ACTUAL_DURATION` сохраняются. Подтверждение
исполнения по телеметрии и ограничения физического плана проверяются отдельно.
Неконечная или отрицательная длительность даёт `ValueError`.

## Установка кода и данные расчёта

<!-- example: signature soap_adapter.adapter:SoapAdapter -->
```python
SoapAdapter(simulator=None, *, root=None, data_root=None)
```

В обычном вызове достаточно `root` и `data_root`. Одновременно передавать
готовый внутренний исполнитель `simulator` и пути нельзя: это
`1204_SIMULATOR_OPTIONS_INVALID`.

| Путь | Назначение в репозитории |
| --- | --- |
| `external/spacecraft/soap` | Исходный C++ SOAP |
| `external/spacecraft/soap_adapter` | Самостоятельная Python-библиотека |
| `external/spacecraft/soap_runtime` | Подготовленные исходники установки, библиотеки и исполняемый файл |
| `build/aps/projects/model-inputs/models/soap/Files` | Научные входные файлы |
| `projects/<id>/runs/<job>/soap/execution-*/history` | Входы и результаты отдельных запусков |

`root` указывает на каталог установки. По умолчанию адаптер берёт его из
`MISSION_PLANNER_SOAP_ROOT` или использует `external/spacecraft/soap_runtime`.
Установку храните вне каталога данных `data_root`, который содержит `Files` и `history`.

Без `data_root` автономный адаптер использует `system/simulators/soap` внутри
`MISSION_PLANNER_DATA` или `build/aps`. Для отдельного каталога таблиц и истории
передайте его путь в `SoapAdapter(data_root=...)`. APS берёт общие таблицы из
`projects/model-inputs/models/soap/Files` внутри корня данных. Запрос статуса и чтение истории не создают каталогов.
Первую запись создаёт проверка входа или расчёт.

Пакет Python и установленный C++ runtime — разные части поставки.
Установка Python-пакета не выполняет автоматически сборку физического
вычислителя и не скачивает научные данные. Обычный расчёт требует уже
готовой установки.

## `status()` и `capabilities()` — проверить доступность

`status()` возвращает состояние установки, сведения об активной и
предыдущей версиях и `runtime` с результатом проверки исполняемого файла
и доступности его библиотек. Физическое моделирование при этом не запускается.

`capabilities()` возвращает поддерживаемые операции и команды.
`operations` содержит `validate`, `propagate`; `commands` — `stop`,
`scan`, `slew`, `dump`. Отдельно объявлены история, повтор и отмена.
Сведения `installation` нужно читать вместе с возможностями API:
наличие команды в интерфейсе не означает готовность конкретной установки.

В примерах ниже используется
[вспомогательный контекст](../../../tutorials/spacecraft/soap/06_short_example.py).
Он подключает установленный runtime и при необходимости местные `Files`,
но сохраняет историю во временной папке. При выходе из `with` папка удаляется;
пути результатов действительны только внутри блока. Для сохранения расчётов
передавайте постоянный `data_root` обычному `SoapAdapter`.

<!-- example: runnable soap_installation_status -->
```python
from runpy import run_path

helper = run_path('tutorials/spacecraft/soap/06_short_example.py')
with helper['temporary_adapter']() as adapter:
    state = adapter.status()
    capabilities = adapter.capabilities()
    assert 'propagate' in capabilities['operations']
    assert capabilities['prefix_replay']
    assert not capabilities['checkpoint_restore']
    print('Состояние:', state['state'])
    print('Библиотеки доступны:', state['runtime']['ok'])
```

`ensure_ready(force_check=False)` проверяет готовую установку. Без неё
возникает `SoapUnavailableError`. `force_check=True` — уже операция
обслуживания: она может обратиться к источнику версий и подготовить
обновление. Для обычной проверки местной установки этот флаг не требуется.

## Физический `payload`

Публичные методы адаптера принимают **словарь JSON**, а не путь к нему.
Чтобы прочитать файл, используйте `json.loads(Path(...).read_text())`.
В словаре должны быть конечные JSON-совместимые значения; `NaN` и
бесконечность отклоняются до запуска вычислителя.

Ключевые поля описывают начальное состояние и численную задачу:

| Поле | Физический смысл и единица |
| --- | --- |
| `simulation.start_time` | Эпоха начала; используйте время UTC |
| `simulation.interval` | Длительность расчёта, с |
| `simulation.step` | Положительный шаг интегрирования, с |
| `simulation.output_step` | Положительный шаг выходных отсчётов, с |
| `spacecraft.state_vector` | Три компоненты положения в км и три скорости в км/с |
| `spacecraft.quaternion` | Единичный кватернион в порядке `[w, x, y, z]` |
| `spacecraft.angular_velocity` | Угловая скорость аппарата, рад/с |
| `spacecraft.inertia_tensor` | Три главных момента инерции, кг·м² |
| `spacecraft.mass` | Положительная масса, кг |
| `geometry` | Геометрия поверхностей и солнечных панелей выбранной модели |
| `control_systems` | Состав и параметры органов управления |
| `forces` | Явные логические признаки включённых сил и моментов |
| `attitude_modes` | Режимы ориентации, если они уже описаны в JSON |
| `filenames` | Ссылки на научные входы; выходные пути формирует адаптер |

Кватернион проверяется по условию единичной нормы:

$$
w^2+x^2+y^2+z^2=1.
$$

Допуск нормы кватерниона равен одной миллионной. Перед вызовом SOAP адаптер нормирует принятые начальный и целевые кватернионы с сохранением ориентации. За пределами допуска проверка отклоняет вход. Исходный словарь сохраняется. Фактический вход записан в `artifacts['input']`. [Соглашение об осях и вращении](../physics/spacecraft/orientation.md). Различайте параметры корпуса и органов управления. Укажите полную массу расчётного тела, а массу платформы из другой конфигурации используйте только по её назначению.

Группы оборудования имеют `count` и `parameters`; число записей зависит
от типа группы. Для маховиков число роторов кратно четырём, запись описывает
четвёрку. Их параметры включают инерцию, начальные скорости, пределы и
положительные `acc_speed` и `dump_speed`. У импульсных двигателей явно
задаются положение, `effective_exhaust_velocity_body_m_s`,
`propellant_mass_kg` и `max_thrust_n`. Неизвестные характеристики не
восстанавливаются из учебного файла.

В самостоятельных примерах `soap_configuration()` задаёт все параметры
аппарата словарём прямо в файле с комментариями о единицах. Локальная
`sample_payload()` выбирает интервал 3 s, шаг 0.5 s и шаг вывода 1 s.
JSON конфигурации из пакета не загружается. Научные таблицы SOAP остаются
отдельными явно указанными файлами; учебные числа не являются паспортом.

## `validate(payload, native=True, ...)` — два уровня проверки

<!-- example: signature soap_adapter.adapter:SoapAdapter.validate -->
```python
adapter.validate(payload, *, native=True, request_id=None, cancelled=None)
```

При `native=False` проверяются структура, конечность чисел, обязательные
поля, нормы кватернионов и согласованность команд. Физический расчёт
не запускается. Проверка тоже получает отдельный `run_id` и запись истории.

При `native=True` после предварительной проверки вход передаётся SOAP
в режиме проверки с нулевой длительностью. Нужны готовая установка и
научные файлы. Такой успех подтверждает приемлемость входа для этой
операции, но не исполнение ненулевого интервала наблюдений.

Результат обоих вариантов имеет тип `SimulationResult`. Если сама форма
запроса неправильна, вместо результата может возникнуть `SoapAdapterError`.
Например, неизвестная операция не запускает вычислитель.

## `SimulatorRequest` и `run(request)`

Запрос содержит `simulator='soap'`, `operation`, `payload`, `options`,
`contract_version='1.0'` и `request_id`. Конструктор может создать ID
автоматически. `to_dict()` возвращает сериализуемую копию;
`from_dict()` требует все шесть полей, без неизвестных добавлений.

`adapter.run(request, cancelled=None)` принимает объект запроса либо его
полный словарь. Для `validate` допустима настройка `native`, для `propagate`
— `timeout_seconds` и `actions`. ID запроса возвращается в результате;
отдельный `run_id` идентифицирует запись истории исполнения.

<!-- example: runnable soap_request_and_structural_validation -->
```python
import json
from runpy import run_path
from soap_adapter import SimulatorRequest, SimulationStatus

helper = run_path('tutorials/spacecraft/soap/06_short_example.py')
payload = helper['sample_payload']()
request = SimulatorRequest(simulator='soap', operation='validate', payload=payload,
    options={'native': False}, request_id='documentation-validation')
restored = SimulatorRequest.from_dict(json.loads(json.dumps(request.to_dict())))
with helper['temporary_adapter']() as adapter:
    valid = adapter.run(restored)
    assert valid.ok and valid.status == SimulationStatus.SUCCESS
    assert valid.request_id == request.request_id
    invalid_payload = helper['sample_payload']()
    invalid_payload['spacecraft']['mass'] = 0
    invalid = adapter.validate(invalid_payload, native=False)
    assert not invalid.ok and invalid.status == SimulationStatus.INPUT_INVALID
    print([(issue.code, issue.message) for issue in invalid.issues])
```

Этот пример проверяет ввод без запуска динамики. Отрицательный результат
не теряет исходные данные: его сообщения и вход сохраняются в истории
наравне с успешной проверкой.

## `SoapAction` — команды ориентации

Время команды отсчитывается в секундах от `simulation.start_time`.
Начало неотрицательно, длительность положительна; `end_s` возвращает
сумму начала и длительности.

| Фабрика | Содержание |
| --- | --- |
| `SoapAction.stop(start_s, duration_s)` | Режим остановки/удержания; отдельная целевая ориентация этой командой не передаётся |
| `SoapAction.scan(start_s, duration_s, velocity)` | Поддержание заданной трёхкомпонентной угловой скорости в осях аппарата, рад/с |
| `SoapAction.slew(start_s, duration_s, quaternion)` | Перенаведение к заданному единичному кватерниону `[w, x, y, z]` |
| `SoapAction.dump(start_s, duration_s)` | Разгрузка маховиков с заданным составом органов управления |

Конструктор проверяет числа и параметры команды. Он не доказывает, что
аппарат успеет перенавестись за предложенное время или располагает нужным
запасом топлива. Это выясняется при исполнении и последующей проверке L3.
`stop` и `dump` не принимают дополнительных параметров.
Сохранение уже имеющейся ориентации задаётся через `stop`. Проба наведения
L3 выбирает этот режим по подтверждённой начальной ориентации и всё равно
проверяет конечное состояние настоящим расчётом SOAP.

Для постоянной угловой скорости смысл заданного сканирования можно записать
через приращение ориентации:

$$
q(t)=q(t_0)\otimes\exp_q\left(\frac{t-t_0}{2}\,\boldsymbol\omega_{\mathrm{body}}\right).
$$

В экспоненте угловой вектор понимается как чисто мнимый кватернион.
Это определение целевой кинематики при постоянной скорости. Фактическую
траекторию и достижение команд рассчитывает SOAP с выбранным управлением;
адаптер не подставляет такую формулу вместо динамики.

<!-- example: runnable soap_action_constructors -->
```python
from soap_adapter import SoapAction

commands = [
    SoapAction.stop(0, 1),
    SoapAction.scan(2, 2, velocity=[0, 0, 0.001]),
    SoapAction.slew(5, 2, quaternion=[1, 0, 0, 0]),
    SoapAction.dump(8, 3),
]
assert commands[1].end_s == 4
assert commands[2].parameters['quaternion'] == (1.0, 0.0, 0.0, 0.0)
print([(command.kind, command.start_s, command.end_s) for command in commands])
```

Здесь только созданы описания команд. При составлении последовательности
пересечения запрещены. Проверка также отклоняет непосредственное касание
`stop` и `scan`, а также двух `scan`: между такими режимами нужен свободный
промежуток. Временные метки команд записываются с миллисекундной точностью;
выбранные времена должны быть согласованы с шагом интегрирования модели.

## `propagate(payload, actions=None, ...)` — выполнить расчёт

<!-- example: signature soap_adapter.adapter:SoapAdapter.propagate -->
```python
adapter.propagate(
    payload, *, actions=None, timeout_seconds=300.0,
    request_id=None, cancelled=None,
)
```

`actions=None` использует режимы, уже записанные в `payload['attitude_modes']`.
Переданный список команд **заменяет** эти режимы, а не добавляется к ним.
Пустой список очищает их. Команды можно передавать объектами `SoapAction`
либо словарями с `kind`, `start_s`, `duration_s`, `parameters`.

Если команда заканчивается позже исходного горизонта, подготовка расширяет
`simulation.interval` до её конца. Более короткий список команд не сокращает
прежний длинный горизонт. Для короткой пробы задавайте нужный интервал
явно: команда на три секунды внутри годового входа не означает
трёхсекундного расчёта.

`timeout_seconds` — положительный предел реального времени ожидания
одного запуска, а не длительность моделируемой орбиты. Функция `cancelled`,
если передана, вызывается без аргументов и должна возвращать признак отмены.
Достижение тайм-аута или отмена отражаются в `SimulationResult`.
Внешние ограничения вычислительной среды остаются самостоятельными пределами.

Выходные имена файлов выбирает адаптер внутри каталога запуска. Пользовательские
пути вывода из `payload` заменяются. Научные входы разрешаются по явно заданным
путям и каталогу `Files`; орбитальный файл нужно указывать содержательно,
а не рассчитывать на подстановку произвольного одноимённого файла.

<!-- example: runnable soap_native_propagation_and_tables -->
```python
import json
from pathlib import Path
from runpy import run_path
from soap_adapter import SoapAction, SimulationStatus
from soap_adapter.outputs import parse_table, iter_table_rows

helper = run_path('tutorials/spacecraft/soap/06_short_example.py')
with helper['temporary_adapter'](with_inputs=True) as adapter:
    payload = helper['sample_payload']()
    validation = adapter.validate(payload, native=True)
    assert validation.ok, [issue.to_dict() for issue in validation.issues]
    result = adapter.propagate(payload,
        actions=[SoapAction.stop(0, 3)], timeout_seconds=15)
    assert result.ok and result.status == SimulationStatus.SUCCESS
    table = parse_table(result.artifacts['ephemeris'])
    assert (table.timestamps[-1] - table.timestamps[0]).total_seconds() == 3
    assert len(table.column('coord_x')) == len(table.rows)
    row_count = sum(1 for _ in iter_table_rows(result.artifacts['ephemeris']))
    assert row_count == len(table.rows)
    outcomes = json.loads(Path(result.artifacts['action_outcomes']).read_text())
    assert all(row['isObserved'] for row in outcomes['records'])
    print('Отсчётов орбиты:', row_count)
    print('Последнее положение, км:', result.final_state['position_km'])
```

SOAP проверяет входные файлы и интегрирует движение аппарата на учебных начальных условиях. Пример выводит число отсчётов орбиты и конечное положение.
Проверка входа и расчёт имеют разные `run_id`.

## `SimulationResult` — как читать результат

| Поле | Смысл |
| --- | --- |
| `ok` | Успех именно запрошенной операции с учётом сообщений и полноты выходов |
| `status` | Элемент `SimulationStatus` |
| `run_id` | Имя отдельного запуска в истории |
| `request_id` | Связь с переданным запросом адаптера, если она задана |
| `final_state` | Последнее доступное состояние, даже если полный расчёт не подтверждён |
| `artifacts` | Именованные пути входа, выходов и сведений об исполнении |
| `issues` | Сообщения с `severity`, `code`, `message`, `description` |
| `duration_seconds` | Реальная длительность выполнения, не время моделируемой миссии |
| `exit_code` | Код завершения процесса; не заменяет `ok` и проверку выходов |
| `parent_run_id` | Исходный запуск при повторе |
| `release`, `commit` | Машинные сведения о версии установки |

В самостоятельной библиотеке `issue.code` хранит код SOAP. Для числовых
сообщений вычислителя связующий адаптер planner указывает
`1219_SOAP_ERROR` при ошибке и `1233_SOAP_WARNING` при предупреждении.
Исходный код сохраняется в `source_code`. Смотрите также `message` и
`description`, чтобы установить причину конкретного сообщения.

Статусы: `SUCCESS`, `INPUT_INVALID`, `INFEASIBLE`, `FAILED`, `TIMEOUT`,
`CANCELLED`. Неуспешный расчёт может сохранить часть телеметрии и последнее
состояние. Их наличие не превращает `ok=False` в успешное исполнение.

`run_directory` — свойство, возвращающее `Path` каталога запуска или `None`.
`to_dict()` переводит результат в обычные данные; `status` становится
строкой. Прямого конструктора `SimulationResult.from_dict` API не предоставляет.
Для работы с сохранённой историей используются функции самого адаптера.

В `final_state` адаптера находятся `time`, `position_km`, `velocity_km_s`
и `quaternion_wxyz`. Моменты маховиков и угловая скорость читаются из
телеметрии; дополненный итоговый объект планировщика формирует `SoapTwin`.

Типичные ключи `artifacts`:

| Ключ | Содержимое |
| --- | --- |
| `input` | Фактически подготовленный JSON |
| `ephemeris` | Положение, скорость и ориентация во времени |
| `telemetry` | Динамические величины, в том числе маховики и угловая скорость |
| `output_info`, `action_outcomes` | Выходы команд и нормализованные признаки их исполнения |
| `stdout`, `stderr` | Вывод процесса |
| `provenance` | Научные входы и установка до и после вызова |
| `result` | Сохранённый итог запуска |

Наличие конкретного файла зависит от операции и исхода. Например,
структурная проверка не создаёт орбитальную телеметрию. Признак неисполненной
команды в `action_outcomes` учитывается адаптером; наличие файла орбиты
не подтверждает весь список действий.

## Чтение таблиц: `parse_table` и `iter_table_rows`

`parse_table(path)` возвращает `ParsedTable` с полями `path`, `columns`,
`timestamps`, `rows`. Первый столбец заголовка — `timestamp`;
`timestamps` содержит UTC-времена, а числовые `rows` не дублируют этот столбец.
Метод `column(name)` возвращает кортеж чисел выбранного столбца.

Для больших таблиц используйте `iter_table_rows(path)`. Он выдаёт тройки
`(columns, timestamp, values)`, проверяет конечность чисел, число столбцов
и строгое возрастание времени. Полная проверка файла требует исчерпать
итератор; чтение первой строки не проверяет последующие.

`parse_timestamp(value)` разбирает временные метки выходного файла и
возвращает `datetime` в UTC. Имена числовых столбцов определяются заголовком.
У орбитальных координат единицы км и км/с, кватернион безразмерен.
В телеметрии `omega_x/y/z` — рад/с, моменты маховиков `rw_1`, `rw_2` и далее
— Н·м·с. Для расчётов планировщика полный словарь единиц доступен
в `TwinRunResult.telemetry_units`.

## `history()` и `replay(run_id)`

`history()` возвращает записи сохранённых запусков в обратном порядке
имён каталога. В них есть режим выполнения: проверка структуры,
проверка SOAP или физический расчёт. Нечитаемая запись отмечается
`HISTORY_INVALID`. Она не становится успешным расчётом.

`replay(run_id, cancelled=None)` создаёт новый дочерний запуск по сохранённому
подготовленному входу. Исходная запись остаётся прежней, новый результат
получает `parent_run_id`. Проверяется, что вход исходного запуска не изменён.

Повтор выполняется текущей активной установкой и с доступными научными
файлами. Он не переключает автоматически версию вычислителя к исторической.
Для воспроизводимости нужно сохранять требуемые входы и установку;
происхождение нового выполнения записывается отдельно.

<!-- example: runnable soap_history_and_replay -->
```python
from runpy import run_path
from soap_adapter import SoapAction

helper = run_path('tutorials/spacecraft/soap/06_short_example.py')
with helper['temporary_adapter'](with_inputs=True) as adapter:
    original = adapter.propagate(helper['sample_payload'](),
        actions=[SoapAction.stop(0, 3)], timeout_seconds=15)
    assert original.ok
    repeated = adapter.replay(original.run_id)
    assert repeated.ok
    assert repeated.run_id != original.run_id
    assert repeated.parent_run_id == original.run_id
    history = adapter.history()
    assert {entry['run_id'] for entry in history} == {original.run_id, repeated.run_id}
    print('Режимы сохранённых запусков:', [entry['execution_mode'] for entry in history])
```

SOAP здесь выполняет пакетную задачу от начального состояния. Возможности
адаптера явно содержат `stateful=False`, `checkpoint_restore=False`,
`prefix_replay=True`. Это означает, что для проверки более позднего
перехода может повторяться вся предшествующая последовательность.
`final_state` не является внутренним снимком интегратора для произвольного
продолжения.

## Обслуживание установки

Эти операции изменяют установку и отделены от расчётного примера.
Они не выполняются при импорте модуля или обычном `propagate`.

### `SoapAdapter.install(...)`

<!-- example: signature soap_adapter.adapter:SoapAdapter.install -->
```python
SoapAdapter.install(
    *, source, runtime, data_root, configuration, source_lock, assets_lock,
    rebuild=False, prepare_only=False,
)
```

| Аргумент | Содержимое |
| --- | --- |
| `source` | Местная исходная копия SOAP |
| `runtime` | Отдельный каталог установки исполняемого кода |
| `data_root` | Каталог `Files` и истории |
| `configuration` | Запись SOAP из машинного описания внешних зависимостей |
| `source_lock`, `assets_lock` | `Path` к описаниям закреплённого источника и библиотек |
| `rebuild` | Явное требование пересобрать подготовленную установку |
| `prepare_only` | Подготовить сборку без её активации как проверенной установки |

В репозитории используются
[описание источников](../../../external/dependency_manifests/sources.lock.json)
и [описание библиотек SOAP](../../../external/dependency_manifests/soap-assets.lock.json).
Передача этих файлов избавляет вызывающий код от ручного копирования
служебных идентификаторов. Сборкой и проверками установки управляет адаптер.

При `prepare_only=True` возвращается состояние `AWAITING_INPUTS` и путь
к нужным научным файлам. Подготовленный файл не становится активной
проверенной установкой автоматически. Полная установка проверяет входы,
выполняет контрольные расчёты и только затем активирует результат.
Существующая установка может использоваться повторно при совпадающих
данных её сборки и проверки.

Установка и контрольные расчёты требуют отдельного вычислительного бюджета.
Порядок поставки описан в [развёртывании](../../app/deployment/README.md);
простое выполнение примеров Python не является запуском установки.

### `rollback()`

Метод переключает активную и предыдущую сохранённые установки и возвращает
новое состояние. Если предыдущей пригодной установки нет, возникает
`SoapUnavailableError`. Это откат **версии программы**, а не состояния
аппарата или результата интегрирования. История расчётов находится
в отдельном каталоге данных.

### `SoapAdapter.relocate(old_root=..., runtime=..., data_root=...)`

Переносит известные части установки кода в новый каталог и обновляет
связи с научными данными. Метод проверяет целостность исполняемого файла,
отсутствие работающего SOAP из переносимой установки и отсутствие
конфликтующих файлов назначения. Научные входы и история не перезаписываются.
Обычные импорты и расчёты такой перенос не выполняют.

## Ошибки вызова и исход физического расчёта

`SoapAdapterError` имеет `code`, `details` и `to_dict()`. Он относится
к некорректному запросу или настройкам публичного интерфейса, например
`1206_SIMULATOR_REQUEST_INVALID`, `1203_SIMULATOR_OPERATION_UNSUPPORTED`,
`1204_SIMULATOR_OPTIONS_INVALID`. Недоступная установка может дать
`SoapUnavailableError` ещё до запуска физической задачи.

Физически недопустимое действие и неудавшийся расчёт отражаются в
`SimulationResult.status` и `issues`. Для дальнейшей научной стадии
используйте положительное подтверждение и проверку пригодных интервалов
L3, а не только отсутствие Python-исключения.

Исходники: [публичный адаптер](../../../external/spacecraft/soap_adapter/src/soap_adapter/adapter.py),
[запрос и результат](../../../external/spacecraft/soap_adapter/src/soap_adapter/contracts.py),
[команды](../../../external/spacecraft/soap_adapter/src/soap_adapter/actions.py),
[проверка ввода](../../../external/spacecraft/soap_adapter/src/soap_adapter/payload.py),
[чтение выходов](../../../external/spacecraft/soap_adapter/src/soap_adapter/outputs.py).
Учебные файлы в [tutorials/spacecraft/soap](../../../tutorials/spacecraft/soap)
предоставляют функции без запуска расчёта при импорте.
