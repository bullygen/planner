# Паспорт физических параметров

Число без физического смысла и происхождения легко применить не к тому
прибору. Например, мощность, выделенная полезной нагрузке, не равна мощности
солнечных батарей, а масса платформы не равна полной массе аппарата с топливом.
Паспорт связывает числовой вход с величиной, единицей, конкретной конфигурацией
и источником. Он помогает сохранить эти различия при подготовке опыта,
изменении параметров и повторном чтении проекта.

Паспорт проверяет структуру и согласованность введённых данных. Он не
подтверждает источник через сеть, не выполняет измерение и не удостоверяет
аппаратуру. Область его проверки всегда `validity_scope='structural'`,
а описание модели — `model_fidelity='parameter_only'`.

## `ParameterRecord` — одна физическая величина

Класс хранит отдельную запись. Его конструктор принимает параметры по именам;
из словаря запись создаётся через `ParameterRecord.from_dict(data)`.
Оба способа проверяют одинаковые физические ограничения записи.

| Поле | Смысл |
| --- | --- |
| `parameter_id` | Устойчивое имя, например `receiver.sefd`; начинается со строчной латинской буквы |
| `label` | Понятное человеку название величины |
| `quantity` | Вид физической величины из таблицы ниже |
| `unit` | Единица, совместимая с выбранным видом величины |
| `value` | Явное конечное число либо `None` |
| `parameter_bounds` | Пара нижней и верхней границ в единице записи либо `None` |
| `allowed_values` | Необязательный непустой список разрешённых чисел для дискретного выбора |
| `coverage` | Непустой список конфигураций, к которым запись применима |
| `source_kind` | Вид происхождения, описанный ниже |
| `source_url_or_ref` | Ссылка или описание источника; для неизвестного источника может быть `None` |
| `retrieval_date` | Дата проверки или регистрации источника в формате `YYYY-MM-DD`; при неизвестном источнике может отсутствовать |
| `calibration_status` | Явное непустое описание состояния калибровки |
| `model_assumptions` | Список допущений, относящихся к использованию этого значения |
| `unknown_reason` | Обязательное объяснение, если `value=None` |
| `confirmation_ref` | Ссылка на подтверждение для `flight_confirmed`; для других видов источника не задаётся |

Допускаются следующие размерности. Запись может использовать другую
совместимую единицу: например, кВт вместо Вт или миллисекунды вместо секунд.
Проверка не включает автоматические физические эквивалентности.

| `quantity` | Опорная единица | `quantity` | Опорная единица |
| --- | --- | --- | --- |
| `mass` | kg | `power` | W |
| `energy` | J | `charge` | A h |
| `voltage` | V | `temperature` | K |
| `heat_capacity` | J/K | `area` | m2 |
| `length` | m | `time` | s |
| `frequency` | Hz | `data_volume` | byte |
| `data_rate` | bit/s | `inertia` | kg m2 |
| `angular_momentum` | N m s | `torque` | N m |
| `force` | N | `angle` | rad |
| `angular_rate` | rad/s | `irradiance` | W/m2 |
| `flux_density` | Jy | `dimensionless` | 1 |
| `count` | 1 | | |

Для `count` выбранное и разрешённые значения должны быть целыми после
перевода в безразмерную единицу. Положительность мощности, допустимость КПД
или предел температуры конкретного узла задаются диапазоном паспорта и
проверками потребляющей физической модели; само слово `power` не запрещает
отрицательное число во всех возможных моделях.

### Границы и дискретные значения

Если обе границы известны, проверяются

$$
x_{\min}\leq x_{\max},\qquad x_{\min}\leq x\leq x_{\max}.
$$

Одна граница может быть `None`. Пара `[None, None]` не допускается:
отсутствие диапазона обозначается одним `None`. Для дискретного набора
дополнительно требуется

$$
x\in\{x_1,\ldots,x_m\}.
$$

Все разрешённые значения тоже должны попадать в объявленный диапазон.
Повторы в `coverage` и `allowed_values` отклоняются. `True` и `False`
не принимаются за физические числа, несмотря на их особенности в Python.

Наличие интервала без точечного значения **не задаёт** ни середину интервала,
ни случайное распределение. Для расчёта нужно явно выбрать значение или
организовать отдельное исследование по диапазону.

## `require_value(unit=None)` — получить число для расчёта

Метод возвращает число, переведённое в запрошенную единицу. При отсутствии
аргумента используется единица записи. Сам паспорт и его исходная единица
при этом не меняются. Алгоритм перевода описан в [главе о единицах](units.md).

При `value=None` возникает `PARAMETER_VALUE_UNKNOWN`. Если число есть,
но `source_kind='unknown'`, возникает `PARAMETER_SOURCE_UNKNOWN`.
Обе ситуации требуют содержательного решения вызывающего кода: пропустить
недоступную научную оценку, дополнить вход или явно задать модельное
допущение. Подстановка нуля не является чтением неизвестного значения.

<!-- example: runnable parameter_record_roundtrip -->
```python
from datetime import date
import json
from mission_planner.plugins.parameters import ParameterRecord

record = ParameterRecord(
    parameter_id='receiver.power', label='Мощность учебного приёмника',
    quantity='power', unit='W', value=20.0, parameter_bounds=[10.0, 30.0],
    source_kind='synthetic', calibration_status='not_calibrated',
    coverage=['laboratory-receiver'],
    model_assumptions=['Постоянная мощность заданного учебного режима'],
    source_url_or_ref='declared-notebook-example',
    retrieval_date=date.today().isoformat(),
)
saved = json.dumps(record.to_dict(), ensure_ascii=False)
restored = ParameterRecord.from_dict(json.loads(saved))
assert restored == record
assert restored.require_value('mW') == 20000.0
assert restored.unit == 'W'
```

Дата здесь относится к регистрации явно заданного учебного ввода.
Для опубликованного или измеренного параметра следует передать сведения
его действительного источника. `to_dict()` создаёт независимый словарь;
редактирование возвращённых списков не меняет исходную запись.

## Происхождение и неизвестные величины

| `source_kind` | Что обозначает |
| --- | --- |
| `flight_confirmed` | Заявлено лётное подтверждение со ссылкой `confirmation_ref` |
| `project_published` | Опубликованное проектное значение |
| `heritage` | Значение из наследуемой модели или другой конфигурации, явно допущенное для этой области |
| `literature` | Значение из указанного литературного источника |
| `synthetic` | Заданный численный вход модельного опыта |
| `user_assumption` | Явное допущение пользователя |
| `unknown` | Источник не установлен |

Для любого вида кроме `unknown` нужны непустой источник и корректная дата.
Ссылка на лётное подтверждение проверяется на наличие, а не на достоверность
содержимого. Источник не становится проверенным измерением от одного
изменения метки в словаре.

Следующий пример сохраняет известный диапазон без выдуманного числа:

<!-- example: runnable parameter_unknown_interval -->
```python
from mission_planner.errors import PlannerError
from mission_planner.plugins.parameters import ParameterRecord

record = ParameterRecord(
    parameter_id='receiver.sefd', label='SEFD выбранного приёмника',
    quantity='flux_density', unit='Jy', value=None,
    parameter_bounds=[500.0, 2000.0], source_kind='unknown',
    calibration_status='not_calibrated', coverage=['laboratory-receiver'],
    model_assumptions=['Границы заданы для исследования чувствительности'],
    source_url_or_ref=None, retrieval_date=None,
    unknown_reason='Значение для конкретного режима не измерено',
)
restored = ParameterRecord.from_dict(record.to_dict())
assert restored.value is None
assert restored.parameter_bounds == (500.0, 2000.0)
try:
    restored.require_value()
except PlannerError as error:
    assert error.code == 'PARAMETER_VALUE_UNKNOWN'
else:
    raise AssertionError('Диапазон не должен превращаться в число')
```

## `ParameterRegistry` — паспорт одной конфигурации

```python
ParameterRegistry(registry_id, configuration_id, revision, parameters)
ParameterRegistry.from_dict(data)
```

`registry_id` — имя паспорта, `configuration_id` — выбранная конфигурация,
`revision` — положительное целое, `parameters` — непустая последовательность
`ParameterRecord`. У каждого параметра должны быть уникальное имя и
выбранная конфигурация в `coverage`. Запись, допустимая сразу для нескольких
конфигураций, может войти в паспорт каждой из них; объединять сами паспорта
разных конфигураций нельзя.

Словарь для `from_dict` дополнительно содержит фиксированные поля:
`schema_version='parameter-registry-1.0'`, `model_fidelity='parameter_only'`
и `validity_scope='structural'`. Эти поля автоматически появляются в
`to_dict()`.

| Метод или свойство | Результат |
| --- | --- |
| `get(parameter_id)` | Соответствующая запись; неизвестное имя даёт `PARAMETER_NOT_FOUND` |
| `to_dict()` | Независимые JSON-совместимые данные паспорта |
| `content_hash` | Служебная идентичность всех значений, единиц, диапазонов, источников и версии |
| `demonstration` | `True`, если хотя бы один источник имеет вид synthetic, user_assumption или heritage |
| `merge(other)` | Новый согласованный паспорт той же конфигурации |

`demonstration=False` не является признаком научной приёмки. Например,
паспорт с неизвестными значениями не станет демонстрационным только из-за
их неизвестности, но использовать эти значения как измеренные всё равно
нельзя.

### `merge(other)` — объединение без усреднения источников

Новые имена параметров добавляются. Совпавшее имя допускается только при
полном совпадении записи, включая единицу, источник и допущения. Даже два
численно эквивалентных представления в разных единицах не объединяются
автоматически: решение о том, какие записи считать одной, принимает автор
паспорта. Конфликт даёт `PARAMETER_CONFLICT`.

Итог сохраняет имя левого паспорта, а номер версии становится на единицу
больше максимума двух входных версий. Оба входа остаются неизменными.

<!-- example: runnable merge_parameter_registries -->
```python
from datetime import date
from mission_planner.errors import PlannerError
from mission_planner.plugins.parameters import ParameterRecord, ParameterRegistry

def power_record(identifier, value):
    return ParameterRecord(
        parameter_id=identifier, label=identifier, quantity='power', unit='W',
        value=value, parameter_bounds=[0.0, 100.0], source_kind='synthetic',
        calibration_status='not_calibrated', coverage=['instrument'],
        model_assumptions=['Заданный учебный режим'],
        source_url_or_ref='declared-example', retrieval_date=date.today().isoformat(),
    )

left = ParameterRegistry('instrument-inputs', 'instrument', 1,
    [power_record('receiver.power', 20)])
right = ParameterRegistry('extra-inputs', 'instrument', 2,
    [power_record('recorder.power', 15)])
combined = left.merge(right)
assert len(combined.parameters) == 2
assert combined.revision == 3
assert len(left.parameters) == len(right.parameters) == 1
conflicting = ParameterRegistry('conflicting', 'instrument', 1,
    [power_record('receiver.power', 25)])
try:
    left.merge(conflicting)
except PlannerError as error:
    assert error.code == 'PARAMETER_CONFLICT'
```

## `registry_schema`, `registry_product`, `read_registry`

`registry_schema()` возвращает независимую копию JSON Schema паспорта.
Она пригодна для проверки входного файла или построения формы. Изменение
возвращённого словаря не меняет встроенную схему потребителя.

```python
registry_product(registry, *, name='parameter-passport', provenance=None)
read_registry(product)
```

`registry_product` создаёт обычный [DataProduct](../architecture/DATA.md)
с форматом `parameter-registry-1.0`, схемой и происхождением. Дополнительные
поля `provenance` копируются; сведения об идентичности и области проверки
паспорта заполняет сама функция.

`read_registry` проверяет формат и паспорт повторно, независимо от
редактируемого поля `product.data_schema`. Затем проверяется неизменность
содержимого относительно сохранённой идентичности. Подмена числа или
источника внутри уже созданного продукта даёт `PARAMETER_REGISTRY_CHANGED`.
Для изменённого паспорта следует создать новый продукт.

<!-- example: runnable parameter_product_and_project -->
```python
from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import DataProduct, MissionProject
from datetime import date
from mission_planner.plugins.parameters import ParameterRecord, ParameterRegistry, read_registry, registry_product

area = ParameterRecord(parameter_id='collector.area', label='Площадь коллектора',
    quantity='area', unit='m2', value=None, parameter_bounds=(10., 12.),
    source_kind='synthetic', calibration_status='not_calibrated', coverage=('my-device',),
    model_assumptions=('Учебный проектный диапазон, не измерение',),
    source_url_or_ref='notebook:explicit-design-range', retrieval_date=date.today().isoformat(),
    unknown_reason='Точечная площадь ещё не выбрана')
registry = ParameterRegistry(registry_id='my-inputs', configuration_id='my-device',
                             revision=1, parameters=(area,))
product = registry_product(registry, name='declared-inputs')
restored = DataProduct.from_dict(product.to_dict())
assert read_registry(restored) == registry

planner = MissionPlanner(MissionProject(name='parameter-example'))
planner.project.add_item(restored)
report = planner.run_task(restored, task='parameter_passport_view')
assert report['configuration_id'] == 'my-device'
assert any(row['value_status'] == 'range_only' for row in report['rows'])
print([(row['parameter_id'], row['value_status']) for row in report['rows'][:3]])
```

Этот пример задаёт свой паспорт прямо в блокноте. В библиотеке нет готовых
паспортов аппаратов и подстановки значений по имени платформы. Диапазон
площади не заполняет автоматически массу, приёмник или тепловые характеристики.

## Привязка к задаче космического аппарата

Общие числовые записи применимы к разным приборам. Функции
`capture_existing_registry(scenario, configuration_id=...)` и
`attach_passport(intent, product)` имеют более узкое назначение: связать
паспорт с предусмотренными полями сценариев аппарата и КРСДБ.

`capture_existing_registry` читает явные значения только по известной
таблице связей. Существующие числа получают метку `user_assumption`,
отсутствующие остаются `unknown`. Прочая конфигурация не объявляется
автоматически покрытой паспортом. `attach_passport` возвращает новую задачу,
сверяет связанные числа и сохраняет паспорт; физические настройки исходной
задачи не заменяются числами из паспорта.

Через `MissionPlanner.run_task` доступны:

| Объект и `task` | Аргументы |
| --- | --- |
| Проект, `parameter_passport` | `registry` с полным явным словарём пользователя |
| Задача опыта, `parameter_passport` | `passport_name` — имя сохранённого продукта |
| Задача опыта, `capture_parameter_passport` | `configuration_id` — имя пользовательской конфигурации |
| Продукт паспорта, `parameter_passport_view` | Без дополнительных аргументов; только чтение |

Неизвестная характеристика одного аппарата не должна заполняться числом
из другого лишь потому, что у них общее семейство платформы. Различие
конфигураций сохраняют `coverage` и проверка привязки.

Исходники: [общий паспорт](../../src/mission_planner/plugins/parameters.py),
[JSON-схема](../../src/mission_planner/plugins/parameter-registry-1.0.schema.json),
[привязка к задаче](../../src/mission_planner/plugins/parameter_passports.py),
[связи с физическими полями аппарата](../../src/mission_planner/plugins/twin/spacecraft/spacecraft_passport.py).
