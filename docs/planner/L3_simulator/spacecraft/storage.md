# Накопители: происхождение, чтение и поступление научных данных

Заполненность памяти показывает объём данных на борту. Для научной обработки дополнительно учитывайте наблюдение, диапазон и интервал экспозиции каждой записи. Эта привязка показывает, какие данные потеряны при отказе группы и какие доставлены на Землю.

`StorageLineage` хранит в каждой группе FIFO-интервалы записи с постоянной скоростью и известным источником. Чтение начинается с самых старых данных. Модель не рассчитывает кодирование канала и битовые ошибки.

## Когда наземная станция разрешает передачу

Для передачи нужны два допуска. Ровно на границе луча контакт разрешён.

1. На каждом отсчёте SOAP аппарат проверяет направление антенны на станцию. Сумма угла отклонения и погрешности ориентации должна быть не больше половины ширины луча. Остаток в градусах записан в `transmitter_axes[].beam_margin_deg`. Проверка охватывает отсчёты, включая обе границы контакта.
2. Станция должна успеть навестись, успокоиться и сопровождать аппарат весь контакт. Из половины ширины луча вычтите заданный предел ошибки сопровождения. Станция сохраняет этот запас в `receiver_beam_margin_deg`. Отрицательный запас запрещает контакт. Предел ошибки задаёт автор модели. Измерений ошибки сервопривода в расчёте нет.

При отсутствии данных о приводе КА или луче станции контакт остаётся неподтверждённым. Пересчитайте старые допуски без запаса луча. После правки плана повторите расчёт орбиты, сопровождение и расчёт КА с допуском. В [общей программе](../../../../tutorials/scenarios/09_system_downlink.py) эти действия для каждого варианта выполняет planner. Пробный расчёт без допуска не списывает данные. Переполнение накопителя проверяется повторно с допуском.

Аргументы `planner.plugins.experiment.data_transport.reception.receiver_admission` приведены в таблице.

| Аргумент | Что передать и зачем |
| --- | --- |
| `name` | Имя сохраняемого допуска в проекте |
| `execution` | Успешный `TwinRunResult` антенного L3 с точными исполненными `receive` |
| `trajectory` | Тот же `SampledTrajectory` или материализованный `DataProduct`, который использовался для сопровождения |
| `target_id` | ID аппарата в заданиях наземного сопровождения |
| `station_id` | ID станции; он должен совпадать с `ground_links` борта |
| `capacity_bps` | Суммарная разрешённая скорость всех бортовых каналов к этому приёмнику, bit/s |
| `capacity_source` | Происхождение указанной скорости: измерение, паспорт или явное учебное допущение |

`trajectory_from_execution` сохраняет в траектории версию бортового расписания. Проверка сверяет траекторию с наземным входом и сохраняет версии обоих планов, координаты станции и интервалы. Отказ L3 или укороченный контакт не дают допуска.

После подготовки `ground`, `track` и бортового `body_plan` связь выглядит так:

<!-- example: fragment admission -->
```python
from planner.plugins.experiment.data_transport.reception import receiver_admission

permission = receiver_admission(
    'ground-permission', ground, track,
    target_id='spacecraft-track', station_id='synthetic-ground',
    capacity_bps=800.0, capacity_source='Учебный вход; RF-бюджет не рассчитан',
)
planner.project.add_item(permission)
checked = planner.check(
    body_plan, inputs={'synthetic-ground': permission.name},
)
result = planner.simulate(checked)
```

[Полный пример](../../../../tutorials/spacecraft/13_receiver_admission.py) можно запустить в блокноте из корня репозитория.

<!-- example: fixture receiver_result -->
```python
from runpy import run_path

example = run_path('tutorials/spacecraft/13_receiver_admission.py')
planner, results = example['run_example']()
print(results['sent_bytes'], results['stored_bytes'])
```

В примере SOAP аппарат записывает 250 byte/s с 2-й по 5-ю секунду (750 byte). Команда передачи длится с 2-й по 7-ю секунду. Учебная станция допускает 800 bit/s только с 3-й по 5-ю секунду. Передано 200 byte, остаток 550 byte. В первом прогоне без допуска все 750 байт остаются на борту.

Для одного канала разрешённая скорость обслуживания очереди равна

$$
r_{\mathrm{service}}(t)=\frac{R_{\mathrm{channel}}}{8}
 I_{\mathrm{transmitter}}(t) I_{\mathrm{geometry}}(t)
 I_{\mathrm{receiver}}(t).
$$

Каждый индикатор равен единице при разрешении соответствующей модели. Передача ограничена содержимым очереди. Сетка интегрирования включает точные границы коротких контактов. Если суммарная скорость каналов превышает `capacity_bps`, возникает `0968_RECEIVER_CAPACITY_EXCEEDED`. На этом участке данные остаются в памяти, электрические нагрузки команд сохраняются.

Задайте допуск каждой станции. Отсутствие записи — ошибка, пустой список контактов запрещает передачу. ID и координаты должны совпадать с `ground_links`. При повторном запуске SOAP сверяет положения и скорости. Для другой траектории пересчитайте допуск. `SpacecraftResourceLedger.evaluate` принимает `receiver_admissions` и проверяет привязку к плану без расчёта орбиты.

Допуск проверяет геометрию в данный момент. Для радиобюджета, распространения и потерь пакетов нужны отдельные модели. Без часов доставки `received_end_s` остаётся неизвестным даже при наличии допуска.

Подготовьте допуск через Python. По HTTP передайте словарь станций и имён допусков в `attributes.inputs` операции `check`. `simulate` прочитает закреплённые версии из результата проверки. При изменении допуска повторите `check`.

### Параметры оборудования для общей программы

`attach_downlink_transmitter(intent, *, transmitter_id, title, channel_id,
rate_bps, additional_power_w, group_fractions, mount, capacity_source)`
возвращает новую версию входа аппарата с объявленным передатчиком.
`channel_id` — `a` или `b`; один физический канал нельзя объявить дважды.
`rate_bps` задаётся в bit/s, мощность в W, доли чтения групп должны давать
единицу. `mount` использует существующую геометрию бортовой антенны:
матрицу `mount_to_body_matrix`, пределы азимута/угла места, минимальную
высоту станции, ширину луча, знания ориентации и скорости, предел скорости
направления. Размещение в составе должно совпадать с этим креплением и
использовать опорную точку аппарата. В `mount.axis_drive` задайте начальные углы `initial_deg`, предельные скорости `max_speed_deg_s` и ускорения `acceleration_deg_s2`. В каждой паре первым идёт азимут, вторым угол места. Укажите время наведения до передачи `prepoint_s` и источник данных `source`.

`attach_ground_receiver(intent, *, station_id, capacity_bps, capacity_source, beam_deg, pointing_error_deg, pointing_source)` возвращает новый вход антенной сети. Задайте полную ширину луча и предел ошибки в градусах. В `pointing_source` укажите основание оценки. Станция использует один привод для сканов и приёма.

В `transfers.duration_s` задайте длительность контакта, в `deadline_s` — срок доставки целого продукта. Для прежних общих часов `resources.storage.delivery_clock.receiver_id` равен ID станции. Для нескольких станций задайте маршруты. [Оборудование и привязки](../../../../tutorials/scenarios/09_system_downlink.py).

### Несколько станций и общий пункт сборки данных

Для станций, передающих фрагменты в один центр, укажите общий `receiver_id`. Разные ID означают раздельный учёт. Идентификатор центра задаёт место доставки без модели его оборудования.

`planner.plugins.experiment.data_transport.routes.configure_delivery_routes` создаёт новую версию входа. Укажите зарегистрированные параметры времени в секундах. Сохраняйте неизвестные значения.

<!-- example: fragment routes -->
```python
from planner.plugins.experiment.data_transport.routes import configure_delivery_routes

source = configure_delivery_routes(source, {
    'ground-a': {'receiver_id': 'science-center', 'latency_parameter': 'latency'},
    'ground-b': {'receiver_id': 'science-center', 'latency_parameter': 'latency-b'},
})
```

В модели `station_receiver_constant_delays` поле `data_delivery_clock.status` равно `ROUTED`. Задержка и статус каждой станции находятся в `routes`. Постоянная задержка охватывает путь от бортовой очереди до получателя. Вклады распространения, наземной сети и обработки отдельно не рассчитываются.

В последовательных контактах получатели читают FIFO с начала. Для параллельного чтения `readout_policy='proportional'` делит каждый элемент пропорционально скоростям:

$$
f_i=\frac{r_i}{\sum_j r_j}.
$$

`proportional` распределяет разные части записи. В низкоуровневом режиме `duplicate` каналы передают копии одной части и освобождают очередь один раз. Конструктор создаёт независимые команды. Без правила доли по станциям неизвестны. Для одного центра с одинаковыми известными часами можно определить готовность общей записи, даже если доли неизвестны.

`data_receiver_events` хранит наблюдение, диапазон, группу, станцию, получателя,
долю, объём и времена отправки/поступления. `routing_status` относится к
распределению, `coverage_status` — к подтверждённому покрытию у получателя.
Сумма объёмов этих строк может включать копии. Уникальный объём чтения
по-прежнему задают `sent_bytes` ресурсной трассы. Переданные исходные байты
с неизвестным наблюдением находятся в `data_receiver_initial_events`;
время формирования и научный продукт им не выдумываются.

Полный пример [10_multistation_delivery.py](../../../../tutorials/scenarios/10_multistation_delivery.py)
передаёт по 250 byte через две станции. Только вместе они дают запись 500 byte;
по заданным часам транспорта общий получатель получает её к 10-й секунде.
Математика сборки, функции и самостоятельный пример приведены в
[описании покрытия записи](../../physics/data_transport/coverage.md).
Вариант `make_experiment(separate_receivers=True)` того же примера передаёт
две разные записи по 500 byte независимым получателям: к 6-й и 12-й секундам.
Для командной строки используется `--run --separate-receivers`.

## Единицы и представление потока

Для участка от a до b с постоянными скоростями источников объём равен

$$
V=(b-a)\sum_j r_j.
$$

Время выражено в секундах, скорости — в байтах/с, объём — в байтах.
Несколько одновременно пишущих потоков мультиплексируются пропорционально
их скоростям. Чтение V_read байтов с начала участка удаляет временной
префикс длиной

$$
\Delta t=\frac{V_{\mathrm{read}}}{\sum_j r_j}.
$$

Имена действий и диапазонов сохраняются. Поэтому частичная передача
превращается в конкретный доступный фрагмент наблюдения.

## `StorageLineage(used_bytes, delivery_clock=None)`

`used_bytes` — начальные объёмы групп из проверенной ресурсной конфигурации.
Содержимое уже заполненной памяти получает метку `initial_bytes`: его
принадлежность наблюдению неизвестна. Даже после передачи такие байты
не становятся научной экспозицией с выдуманным ID.

`delivery_clock` задаёт получателя и модель времени поступления.
Для известной постоянной транспортной задержки используются
`status='VALID'`, `receiver_id` и `latency_s`. Без этого входа состояние
часов — `UNKNOWN`, время поступления не подставляется нулевым.
Класс получает уже проверенные скорости и объёмы от ресурсной модели.
Он не рассчитывает пропускную способность радиолинии самостоятельно.

### `append(group, start, end, contributors)`

Добавляет участок записи в группу с индексом `group`.
`contributors` — последовательность троек
`(action_id, band, rate_bytes_s)`. Записи с положительными скоростями
учитываются совместно; соседние участки с одинаковым составом объединяются.
Если группа уже отказала, байты учитываются как не записанные, с причиной
`write_unavailable`. Они не перенаправляются автоматически в другую группу.

### `consume(group, byte_count, *, timing=None, routes=None)`

Метод удаляет запрошенное число байтов с начала очереди. Первыми читаются неопознанные начальные байты, затем данные наблюдений. Возможно частичное чтение интервала. Запрос сверх содержимого даёт `1330_STORAGE_LINEAGE_INVALID`.

`readout_routes` заполняет `routes` адресными долями и часами. Задайте пользовательские маршруты через `configure_delivery_routes`.

`timing` описывает один интервал обслуживания очереди:

| Поле | Значение |
| --- | --- |
| `start_s`, `end_s` | Границы текущего шага передачи, с |
| `initial_bytes` | Заполненность на начало шага, байты |
| `production_bytes_s` | Скорость поступления в группу в течение шага |
| `service_bytes_s` | Скорость чтения группы в течение шага |

Без `timing` сохраняется принадлежность фрагмента, время отправки неизвестно. Уменьшение буфера не подтверждает доставку.

### `fail(groups)`

Метод отключает группы и однократно учитывает уничтоженные байты. Потерянные интервалы известных наблюдений получают `buffer_destroyed`. Уже доставленные данные сохраняются.

### `snapshot()`

Возвращает компактный словарь состояния и учёта:

| Поле | Содержимое |
| --- | --- |
| `storage_lineage` | Текущее содержимое очередей по группам |
| `storage_disabled_groups` | Отключённые группы |
| `storage_lost_buffered_bytes` | Уничтоженный объём, который уже лежал в буфере |
| `storage_lost_unwritten_bytes` | Объём, не записанный в недоступную группу |
| `storage_lost_initial_bytes` | Неопознанная часть начального буфера, потерянная при отказе |
| `data_loss_intervals` | Действие, диапазон, группа, причина и потерянный интервал |
| `data_delivery_intervals` | Интервалы данных действий, считанные из групп |
| `data_delivery_events` | Те же интервалы с объёмами и отображениями времени отправки/поступления |
| `data_delivery_clock` | Явная модель часов получателя либо неизвестное состояние |

Пример показывает, почему начальный объём, прочитанный первым, нельзя
посчитать переданной частью нового наблюдения:

<!-- example: runnable fifo_identity_and_failure -->
```python
from planner.plugins.twin.spacecraft.spacecraft_storage import StorageLineage

queue = StorageLineage([20.0], delivery_clock={
    'status': 'VALID', 'receiver_id': 'earth', 'latency_s': 2.0})
queue.append(0, 0.0, 4.0, [('scan', 'GP3', 10.0)])
queue.consume(0, 20.0, timing={'start_s': 4, 'end_s': 6,
    'initial_bytes': 60, 'production_bytes_s': 0, 'service_bytes_s': 10})
assert queue.snapshot()['data_delivery_events'] == []

queue.consume(0, 20.0, timing={'start_s': 6, 'end_s': 8,
    'initial_bytes': 40, 'production_bytes_s': 0, 'service_bytes_s': 10})
state = queue.snapshot()
event = state['data_delivery_events'][0]
assert (event['start_s'], event['end_s']) == (0, 2)
assert (event['sent_start_s'], event['sent_end_s']) == (6, 8)
assert (event['received_start_s'], event['received_end_s']) == (8, 10)
assert event['bytes'] == 20

queue.fail([0])
queue.append(0, 4, 5, [('later-scan', 'GP3', 10)])
failed = queue.snapshot()
assert failed['storage_lost_buffered_bytes'] == [20]
assert failed['storage_lost_unwritten_bytes'] == [10]
assert failed['data_delivery_events'] == state['data_delivery_events']
```

Скорости, интервалы и задержка в примере учебные. Чувствительность и доступность радиолинии требуют отдельных входов.

## `fifo_departure_segments(...)` — время выхода из очереди

Функция из `physics.data_transport.fluid_fifo` связывает время формирования
данных с временем их отправки при постоянных скоростях в одном шаге.

<!-- example: signature planner.physics.data_transport.fluid_fifo:fifo_departure_segments -->
```python
fifo_departure_segments(
    *, generated_start_s, generated_end_s, chunk_rate_bytes_s,
    consumed_before_bytes, initial_bytes, production_bytes_s,
    service_bytes_s, start_s, end_s,
)
```

`consumed_before_bytes` — уже считанные в этом шаге байты. `chunk_rate_bytes_s` — суммарная скорость записи участка. Остальные поля приведены в таблице `timing`.

Для накопленного объёма x, прошедшего через выход с начала шага,
начального буфера M, скорости обслуживания R и скорости производства P:

$$
t_{\mathrm{sent}}(x)=t_0+
 \max\left(\frac{x}{R},\frac{x-M}{P},0\right).
$$

Второе ограничение действует при x > M и положительном производстве. Без производства передача свыше M отклоняется. Отправка ограничена пропускной способностью и накопленным объёмом.

Возвращаются до двух линейных участков. `start_s`, `end_s` относятся к записи, `sent_start_s`, `sent_end_s` — к отправке. Побайтовое хранение не требуется.

<!-- example: runnable fifo_production_limits_service -->
```python
from planner.physics.data_transport.fluid_fifo import fifo_departure_segments

segments = fifo_departure_segments(
    generated_start_s=0, generated_end_s=4, chunk_rate_bytes_s=10,
    consumed_before_bytes=0, initial_bytes=0, production_bytes_s=10,
    service_bytes_s=20, start_s=0, end_s=4,
)
assert len(segments) == 1
assert segments[0]['sent_start_s'] == 0
assert segments[0]['sent_end_s'] == 4
```

Канал читает до 20 байтов/с, поступает 10 байтов/с. Последняя часть доступна с четвёртой секунды. Нарушение интервалов, скоростей или причинности даёт `0459_FIFO_TIMING_INVALID`, переполнение — `0460_FIFO_TIMING_RANGE`.

## Неизвестное время поступления

При известных часах получателя время поступления вычисляется по
объявленной постоянной транспортной задержке:

$$
t_{\mathrm{received}}=t_{\mathrm{sent}}+T_{\mathrm{transport}}.
$$

Транспортная задержка и интерферометрическая задержка ARIADNA рассчитываются отдельно. При неизвестных часах

<!-- example: runnable fifo_unknown_arrival_clock -->
```python
from planner.plugins.twin.spacecraft.spacecraft_storage import StorageLineage

queue = StorageLineage([0.0])
queue.append(0, 0, 2, [('scan', 'GP3', 10)])
queue.consume(0, 20)
state = queue.snapshot()
assert state['data_delivery_clock']['status'] == 'UNKNOWN'
assert state['data_delivery_intervals'][0]['end_s'] == 2
assert state['data_delivery_events'][0]['received_end_s'] is None
```

## Какие интервалы доступны научной обработке

`stream_band(action, stream)` использует единственный диапазон действия. Для нескольких диапазонов укажите `band` в потоке. Неизвестный или чужой диапазон даёт `1329_STORAGE_LINEAGE_INPUT_MISSING`.

Научные потребители используют следующие функции:

<!-- example: signature planner.plugins.science.spacecraft.coverage.delivery:delivered_intervals,delivery_receipt -->
```python
delivered_intervals(execution, action, band, *, receiver_id=None, as_of_s=None)
delivery_receipt(execution, action, band, *, receiver_id=None, as_of_s=None)
```

`delivered_intervals` возвращает интервалы экспозиции у получателя к горизонту или к `as_of_s` в секундах. Для распределённого потока берётся пересечение по всем участвующим группам. Данные другого диапазона и посторонние байты в пересечение не входят.

`None` означает неизвестное происхождение или часы, пустой список — подтверждённое отсутствие экспозиции. Непустой список содержит подтверждённые интервалы. При неполных сведениях это нижняя граница. Линейное отображение выделяет часть интервала, поступившую к сроку.

`delivery_receipt` проверяет целый продукт действия и диапазона. Исходы — `UNKNOWN`, `NOT_DELIVERED`, `DELIVERED` с `received_at_s`. При заданном `as_of_s` подтверждённая поздняя доставка даёт `LATE`. Время поступления может превышать горизонт. Для проверки срока сравните его со сроком или вызовите `delivered_intervals(as_of_s=...)`.

Для нескольких получателей укажите `receiver_id`. При `time_is_upper_bound=True` известно только самое позднее возможное время получения. Альтернативный путь с неизвестными часами не подтверждает нулевую задержку или опоздание.

Для уникальных продуктов, сроков и возраста используйте [журнал конкретного получателя](../../L4_science/data_transport/delivery.md). Отправка с борта не подтверждает приём.

Исходники: [учёт происхождения в группах](../../../../src/planner/plugins/twin/spacecraft/spacecraft_storage.py),
[временная модель непрерывной очереди](../../../../src/planner/physics/data_transport/fluid_fifo.py),
[доступность экспозиции у получателя](../../../../src/planner/plugins/science/spacecraft/coverage/delivery.py).
