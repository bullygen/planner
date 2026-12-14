# Доставка и возраст научных данных

Для каждого потока различайте время измерения и время доставки. Учитывайте уникальный объём, задержку, срок и возраст информации. Передача архива, копий или данных одного прибора увеличивает объём, но может не обновить сведения остальных потоков.

Входом служат каталог логических продуктов и записи их поступления.
Получатель задан явно: например, научный центр на Земле или аппарат,
собирающий данные группировки. Пропускная способность канала сама по себе
не создаёт запись поступления. Оцениватель не моделирует радиолинию и
не восстанавливает неизвестные передачи по общему числу байтов.

## Возраст информации и задержка — разные величины

Для продукта с моментом формирования g и первым пригодным поступлением r
задержка равна

$$
\ell=r-g.
$$

Возраст информации относится к состоянию получателя во времени. Пусть
последняя по времени формирования пригодная версия, доступная к моменту t,
имеет метку u(t). Тогда

$$
u(t)=\max\{g_i:r_i\leq t,\ \text{продукт пригоден}\},\qquad
\Delta(t)=t-u(t).
$$

Между поступлениями возраст растёт с единичной скоростью. Приход более
свежей версии уменьшает его; старый пакет и повторная копия ничего не
меняют. Поэтому после поступления архивного продукта задержка этого
продукта может быть большой, а возраст уже доступной свежей информации
останется небольшим.

Средний возраст вычисляется интегралом по заданному интервалу:

$$
\overline\Delta=\frac{1}{t_1-t_0}\int_{t_0}^{t_1}\Delta(t)\,dt.
$$

Для участка длиной h, на котором последняя версия не меняется, вклад равен

$$
\int_t^{t+h}\Delta(s)\,ds=h\Delta(t)+\frac{h^2}{2}.
$$

В реализации суммируются именно такие участки, без временной сетки.
Максимум — верхняя грань возраста, включая значение непосредственно
**перед** приходом новой версии. Поступление ровно в конце анализа меняет
конечный возраст, но не интеграл за уже прошедшее время.

## `age_of_information(...)` — один поток

<!-- example: signature planner.physics.data_transport.freshness:age_of_information -->
```python
age_of_information(
    updates, *, start_s, end_s, initial_generated_at_s=None,
    segment_sink=None, control_check=None,
)
```

| Аргумент | Значение |
| --- | --- |
| `updates` | Итерируемая последовательность пар `(generated_at_s, received_at_s)` |
| `start_s`, `end_s` | Конечные секунды общей временной оси; конец строго позже начала |
| `initial_generated_at_s` | Время формирования последней известной версии у получателя на начало анализа либо `None` |
| `segment_sink` | Необязательная функция, принимающая словарь каждого временного участка |
| `control_check` | Необязательная функция без аргументов для контроля отмены расчёта |

Пары должны идти по неубывающему времени поступления. Поступления до
`start_s` сюда не передаются; начальное состояние задаётся отдельным
аргументом. Формирование не может быть позже поступления, начальная версия
не может быть сформирована в будущем относительно `start_s`. После первого
поступления за `end_s` чтение упорядоченного потока прекращается.

Результат содержит `mean_age_s`, `maximum_age_s`, `final_age_s`,
`known_integral_s2`, длительности известных и неизвестных участков,
`updates_applied` и `obsolete_or_duplicate_updates`. При использовании
`segment_sink` каждый участок содержит границы, `generation_time_s`,
`age_start_s`, `age_end_s`, `area_s2`. Хранить все участки в памяти необязательно.

<!-- example: runnable age_known_and_unknown_initial -->
```python
from planner.physics.data_transport.freshness import age_of_information

updates = [(2.0, 5.0), (12.0, 15.0), (1.0, 16.0)]
segments = []
known = age_of_information(updates, start_s=0, end_s=20,
    initial_generated_at_s=-5, segment_sink=segments.append)
assert known['known_integral_s2'] == 145
assert known['mean_age_s'] == 7.25
assert known['maximum_age_s'] == 13
assert known['final_age_s'] == 8
assert known['obsolete_or_duplicate_updates'] == 1
print('Участки:', segments)

unknown = age_of_information(updates, start_s=0, end_s=20)
assert unknown['status'] == 'UNKNOWN'
assert unknown['mean_age_s'] is None
assert unknown['unknown_duration_s'] == 5
assert unknown['final_age_s'] == 8
```

Во втором расчёте первое поступление определяет состояние после пятой
секунды, но не сообщает, какая информация была у получателя до этого.
Конечный возраст известен, средний по всему окну — нет. Если при неизвестном
начале приходят только продукты, сформированные **до начала окна**, даже
текущее состояние может остаться неопределённым: у получателя могла уже
быть более свежая версия. `None` нельзя заменять нулевой начальной меткой.

Неконечные значения, нарушенный порядок или причинность дают
`0464_FRESHNESS_INPUT_INVALID`; выход за численный диапазон интеграла —
`0465_FRESHNESS_NUMERIC_RANGE`.

## Формат каталога и поступлений

Высокоуровневые функции принимают два JSON-совместимых объекта:
`context` и `receipts`. Все времена выражаются в секундах от одной эпохи,
объёмы — в байтах. Отрицательное время допустимо для предыстории.

| Поле `context` | Значение |
| --- | --- |
| `schema_version` | `'delivery-observations-1.0'` |
| `receiver_id` | Идентификатор одного получателя |
| `start_s`, `end_s` | Границы анализа |
| `units` | `{'time': 's', 'volume': 'byte'}` |
| `receipt_history_complete` | Известна ли полная история поступлений, необходимая для анализа |
| `streams` | Отдельные виды информации, каждый со своим начальным состоянием |
| `products` | Каталог продуктов, включая ещё не поступившие |

Запись `streams` содержит `stream_id`, `initial_generated_at_s` и
`source_ref`. Начальное время — время формирования версии, а не время её
поступления. `None` означает неизвестное начальное состояние.

Каждый продукт содержит `product_id`, `stream_id`, `generated_at_s`,
`size_bytes`, `deadline_s` и `source_ref`. Идентификатор продукта уникален
в каталоге. `deadline_s=None` означает, что срок не задан. Заданный срок
не может предшествовать формированию; само формирование не должно быть
позже конца анализируемого окна.

В `receipts` каждая запись содержит `product_id`, `received_at_s`, `usable`
и `source_ref`. Повторные поступления одного продукта допустимы.
`usable=True` подтверждает пригодность, `False` — непригодность,
`None` — неизвестное качество. Поступление раньше формирования
и поступление продукта, неизвестного каталогу отклоняются.

`validate_delivery_data(context, receipts)` проверяет схему, уникальность,
согласованность потоков и причинность. При успехе возвращает словарь продуктов
по `product_id`. Ошибки — `0289_DELIVERY_DATA_INVALID` и
`0291_DELIVERY_PRODUCT_CONFLICT`. Произвольные дополнительные поля не принимаются
схемой: сведения о происхождении помещаются в предусмотренные `source_ref`.

## `delivery_summary(context, receipts, ...)` — сводка получателя

<!-- example: signature planner.plugins.science.data_transport.delivery_metrics:delivery_summary -->
```python
delivery_summary(context, receipts, *, segment_sink=None, control_check=None)
```

Функция выбирает самое раннее пригодное поступление каждого продукта,
объединяет временную историю отдельно для каждого потока и вычисляет
показатели. В отличие от низкоуровневой `age_of_information`, список
поступлений здесь не обязан быть отсортирован. `segment_sink` получает
участки возраста с дополнительным полем `stream_id`.

| Показатель в `report['metrics']` | Точное содержание |
| --- | --- |
| `unique_delivered_bytes` | Уникальный объём продуктов, впервые пригодно полученных внутри окна, включая границы |
| `available_unique_bytes_by_end` | Уникальный объём, доступный к концу, включая продукты, полученные до начала |
| `known_usable_delivered_bytes` | Объём по известным пригодным поступлениям; отдельный показатель для неполной истории |
| `known_usable_products` | Число таких продуктов с первым известным поступлением внутри окна |
| `duplicate_usable_receipts` | Повторные пригодные записи поступления до конца окна; это не число физических повторных радиопередач |
| `mean_delivery_latency_s`, `maximum_delivery_latency_s` | Задержки первых пригодных поступлений внутри окна |
| `due_deadlines` | Продукты с заданным сроком внутри замкнутого окна анализа |
| `pending_deadlines` | Продукты, срок которых позже конца окна |
| `unconfigured_deadlines` | Продукты без заданного срока |
| `deadline_success_fraction` | Доля вовремя полученных среди `due_deadlines`; при пустом знаменателе `None` |
| `worst_stream_*_age_s` | Максимум соответствующего показателя по потокам; при неизвестном значении хотя бы одного потока — `None` |

История с `receipt_history_complete=False` не позволяет объявить полный
объём, полную статистику задержек и долю соблюдённых сроков известными.
Аналогично действует неизвестное качество поступлений до конца окна.
При этом известные пригодные данные сохраняются в отдельно названных полях.
Для возраста неизвестное качество влияет на соответствующий поток;
неполная общая история влияет на все потоки.

`report['streams']` содержит отдельные кривые и показатели потоков.
При неполноте сведений там сохраняется `known_receipts_only`: расчёт по
известной части, который не подменяет полный результат. `loss_status`
сообщает, что необратимая потеря не оценивалась. Отсутствие поступления
может означать ожидание передачи, а не уничтожение данных.

## Самостоятельный пример: срок, дубликат и научный результат

В примере два продукта поступили с одинаковой задержкой, но только первый
уложился в свой срок. Третий ещё ожидается; его срок находится за концом
окна. Числа описывают заданный учебный журнал, без имитации радиоканала.

<!-- example: runnable delivery_catalogue_and_inference -->
```python
from copy import deepcopy
from astropy.time import Time
from planner.domain import EngineProfile, ScenarioSnapshot
from planner.plugins.science.data_transport.delivery_metrics import (
    delivery_summary, delivery_dataset, read_delivery_dataset,
    DataFreshnessScienceEngine,
)

context = {
    'schema_version': 'delivery-observations-1.0', 'receiver_id': 'science-centre',
    'start_s': 0, 'end_s': 20, 'units': {'time': 's', 'volume': 'byte'},
    'receipt_history_complete': True,
    'streams': [{'stream_id': 'image', 'initial_generated_at_s': -5,
                 'source_ref': 'declared-initial-version'}],
    'products': [
        {'product_id': key, 'stream_id': 'image', 'generated_at_s': generated,
         'size_bytes': size, 'deadline_s': deadline, 'source_ref': 'declared-product'}
        for key, generated, size, deadline in [('a', 2, 100, 6), ('b', 12, 80, 14), ('c', 18, 50, 25)]
    ],
}
receipts = [
    {'product_id': key, 'received_at_s': received, 'usable': True,
     'source_ref': 'declared-arrival'}
    for key, received in [('a', 5), ('a', 7), ('b', 15)]
]
report = delivery_summary(context, receipts)
assert report['metrics']['unique_delivered_bytes'] == 180
assert report['metrics']['duplicate_usable_receipts'] == 1
assert report['metrics']['deadline_success_fraction'] == 0.5
assert report['metrics']['pending_deadlines'] == 1
assert report['metrics']['worst_stream_mean_age_s'] == 7.25

scene = ScenarioSnapshot(name='delivery-example', scenario='data_delivery',
    epoch_utc=Time(51544.5, format='mjd', scale='utc').isot + 'Z',
    horizon_s=20, time_quantum_s=1,
    profile=EngineProfile(name='delivery', science='data_freshness'), sandbox=True)
data = delivery_dataset(scene, context=context, receipts=receipts,
    schedule_hash='declared-timeline', source_ref='documentation-example', source_kind='synthetic')
assert read_delivery_dataset(data)[0] == context
result = DataFreshnessScienceEngine().infer(data)
assert result.metrics == report['metrics']
print('Уникально получено, байт:', result.metrics['unique_delivered_bytes'])

incomplete = deepcopy(context)
incomplete['receipt_history_complete'] = False
partial = delivery_summary(incomplete, receipts)
assert partial['metrics']['unique_delivered_bytes'] is None
assert partial['metrics']['known_usable_delivered_bytes'] == 180
assert partial['status'] == 'UNKNOWN'
```

## `delivery_dataset` и `DataFreshnessScienceEngine.infer`

<!-- example: signature planner.plugins.science.data_transport.delivery_metrics:delivery_dataset,read_delivery_dataset,DataFreshnessScienceEngine,DataFreshnessScienceEngine.infer -->
```python
delivery_dataset(
    scenario, *, context, receipts, schedule_hash, source_ref, source_kind,
)
read_delivery_dataset(dataset)
DataFreshnessScienceEngine().infer(dataset)
```

`delivery_dataset` проверяет входы, копирует их в `SyntheticDataset` и
сохраняет происхождение. `source_ref` — непустая ссылка или описание
источника, `source_kind` — допустимый вид происхождения из
[паспорта параметров](../../physics/parameters.md). `schedule_hash`
связывает набор с породившим его расписанием; в самостоятельном учебном
журнале используется явная метка примера.

`read_delivery_dataset` повторно проверяет сохранённую целостность и
возвращает `(context, receipts)`. Источник `unknown` не подтверждает
наблюдения доставки и даёт `0295_DELIVERY_SOURCE_UNKNOWN`. Изменение записей
после создания набора приводит к `0287_DELIVERY_DATA_CHANGED`. Для нового
журнала нужно создать новый набор, а не менять старый и сохранять прежнее
происхождение.

Выберите `science='data_freshness'` и вызовите `planner.infer(dataset)`. Возвращаемый `ScienceEvaluation` содержит `metrics`, `metric_units` и сводку потоков `inference`. Поддерживаются журналы доставки наземной сети, космического аппарата, КРСДБ и `data_delivery`. Признак `hardware_certified=False` указывает на модельное происхождение показателей.

## `combine_deliveries(...)` — несколько источников, один получатель

<!-- example: signature planner.plugins.experiment.data_transport.receiver_collection:combine_deliveries -->
```python
combine_deliveries(
    sources, *, receiver_id, world_ref, stream_mapping=None,
    equivalence_source_ref=None, memory_limit_bytes=None, control_check=None,
)
```

`sources` — пары `(source_id, dataset)` с уникальными идентификаторами
источников. Нужны один получатель, одна эпоха, горизонт и окно анализа.
`world_ref` указывает общий опыт, к которому относятся входы. Чистая функция
проверяет согласованность данных, но ответственность за принадлежность
одной физической реализации остаётся у вызывающего кода.

По умолчанию потоки разных источников сохраняются раздельно. Для объединения
эквивалентных потоков задают полную карту
`stream_mapping[source_id][input_stream_id] = output_stream_id` и непустое
обоснование `equivalence_source_ref`. Просто совпавшие названия приборов
не доказывают эквивалентность данных.

`product_id` сохраняется глобально: один и тот же продукт, доставленный
двумя путями, не становится двумя продуктами. Если одинаковый ID имеет
разные размер, время формирования, срок или итоговый поток, возникает
`0978_RECEIVER_PRODUCT_CONFLICT`. Свежая версия одного потока не обновляет другой.
Неизвестные начальные версии объединяются консервативно; известная версия
с меткой ровно начала окна может закрыть эту неопределённость.

Возвращается новый `SyntheticDataset` с составом исходных наборов и
соответствием потоков в `provenance`. Лимит памяти ограничивает объём
дополнительно собираемых данных и не повышает действующие ограничения
вычислительной задачи.

Задача `collect_receiver_data` применяет эту функцию к сохранённым научным
каналам одного исследования нескольких объектов. Она дополнительно
проверяет соответствие исследованию, исполнению и расписанию. Если выбран
лишь поднабор объектов, общая история помечается неполной. Это защита от
сложения результатов альтернативных расписаний как будто они исполнялись
одновременно.

## Идеализированная вероятность попадания в событие

В том же физическом модуле есть отдельная вспомогательная функция:

<!-- example: signature planner.physics.data_transport.freshness:regular_sampling_capture_probability -->
```python
regular_sampling_capture_probability(*, event_duration_s, cadence_s)
```

Она относится к регулярным **мгновенным** наблюдениям, событию постоянной
длительности и равномерной случайной фазе его начала. Для длительности L
и периода наблюдения T:

$$
P_{\mathrm{capture}}=\min(1,L/T).
$$

Требуется неотрицательная длительность и положительный период. Это
вероятность геометрического попадания хотя бы одного отсчёта; чувствительность
прибора, накопление сигнала и доставка сюда не входят. Для реального
обнаружения используется [модель солнечных наблюдений](../spacecraft/solar.md).

<!-- example: runnable ideal_sampling_capture -->
```python
from planner.physics.data_transport.freshness import regular_sampling_capture_probability

probability = regular_sampling_capture_probability(event_duration_s=2, cadence_s=10)
assert probability == 0.2
assert regular_sampling_capture_probability(event_duration_s=20, cadence_s=10) == 1.0
```

Исходники: [возраст информации](../../../../src/planner/physics/data_transport/freshness.py),
[формат и научная оценка](../../../../src/planner/plugins/science/data_transport/delivery_metrics.py),
[сборка получателя](../../../../src/planner/plugins/experiment/data_transport/receiver_collection.py).
