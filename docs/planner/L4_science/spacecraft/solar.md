# Солнечные измерения, обнаружение событий и время получения результата

Обнаружение требует достаточных сигнала, экспозиции и качества записи. Совпадение события с интервалом наблюдения не подтверждает обнаружение. Момент получения результата на Земле зависит также от доставки и обработки. Модуль хранит эти показатели отдельно.

Здесь реализована модель **одного скалярного измерения за экспозицию** и
порогового детектора. Это не распознавание изображений вспышки, не модель
всех солнечных приборов и не автоматическая калибровка реального инструмента.
Единицы сигнала, порог, временные правила и происхождение чисел задаются явно.

Расчёт разделён на две части. `SolarObservationEngine` получает исполненные
экспозиции и создаёт измерения по заданной кривой сигнала.
`SolarEventScienceEngine` работает уже с измерениями: выделяет превышения,
сопоставляет их с каталогом событий и проверяет доступность результата
получателю. Детектор не использует истинные метки событий для принятия
решения о превышении порога.

## `piecewise_exposure_mean` — средний сигнал за пригодное время

<!-- example: signature planner.physics.instrumentation.temporal_measurement:piecewise_exposure_mean -->
```python
piecewise_exposure_mean(intervals, signal_segments, *, control_check=None)
```

В `physics.instrumentation.temporal_measurement` передайте экспозиции `intervals` парами `(start_s, end_s)`. Для кусочно-постоянного сигнала задайте `signal_segments` тройками `(start_s, end_s, value)`. Времена должны быть конечными, в секундах общей оси. Значения сигнала указывайте в одной единице или `None`. В каждом списке упорядочите интервалы положительной длительности без перекрытий. Промежутки допустимы.

Для множества пригодных интервалов O рассчитывается точное среднее:

$$
T_O=\sum_{[a_k,b_k]\subset O}(b_k-a_k),\qquad
\overline s_O=\frac{1}{T_O}\int_O s(t)\,dt.
$$

На кусочно-постоянной кривой интеграл равен сумме значений, умноженных
на длины пересечений. Промежуток между экспозициями не заполняется
интерполированным наблюдением. Непокрытый кривой участок **внутри** экспозиции,
неизвестное значение на нём или пустая экспозиция дают `None`.

## `white_noise_mean_sigma` — ошибка среднего

<!-- example: signature planner.physics.instrumentation.temporal_measurement:white_noise_mean_sigma -->
```python
white_noise_mean_sigma(sigma_reference, reference_exposure_s, exposure_s)
```

Для независимого белого шума ошибка среднего масштабируется по времени:

$$
\sigma(T)=\sigma_{\mathrm{ref}}\sqrt{T_{\mathrm{ref}}/T}.
$$

`sigma_reference` имеет ту же единицу, что измерение; оба времени выражены
в секундах и должны быть положительными. Ошибка неотрицательна.
Явный ноль допустим как контроль без шума; неизвестный шум задаётся
не нулём, а отсутствующим параметром на уровне модели. Эта формула
не включает дрейф, корреляцию экспозиций или постоянную ошибку считывания.

Нарушение формата и временного порядка даёт `1497_TEMPORAL_MEASUREMENT_INVALID`,
численный выход за допустимый диапазон — `1498_TEMPORAL_MEASUREMENT_RANGE`.
`control_check`, если указан, вызывается без аргументов для контроля
отмены обработки длинного набора интервалов.

<!-- example: runnable solar_exposure_average -->
```python
import math
from planner.physics.instrumentation.temporal_measurement import (
    piecewise_exposure_mean, white_noise_mean_sigma,
)

signal = [(0.0, 0.5, 2.0), (0.5, 1.5, 10.0), (1.5, 2.0, 2.0)]
assert piecewise_exposure_mean([(0, 2)], signal) == 6
# Пик попал в потерянный интервал: усредняется только сохранившийся фон.
assert piecewise_exposure_mean([(0, 0.5), (1.5, 2)], signal) == 2
assert piecewise_exposure_mean([(0, 2)], [(0, 1, 2)]) is None
sigma = white_noise_mean_sigma(sigma_reference=2,
    reference_exposure_s=1, exposure_s=2)
assert math.isclose(sigma, math.sqrt(2))
```

## `SolarObservationEngine.generate(execution, seed=42)`

Для сценария аппарата выбираются
`profile.observation='solar_observation'` и `profile.science='solar_events'`.
Настройки генератора находятся в `scenario.config['science']['solar']`.
Функция `configuration(scenario)` возвращает `(config, registry)` после
проверки настроек; `observer_schema()` предоставляет используемую схему.

Конфигурация содержит `schema_version='solar-observer-1.0'`,
`context` и `source_model`. Контекст описан ниже; его окно обязано
совпадать с полным горизонтом сценария от нуля до `horizon_s`.

| Поле `source_model` | Содержимое |
| --- | --- |
| `kind` | `'piecewise_constant_white_gaussian'` |
| `target_id`, `band` | Источник и диапазон выбранных действий |
| `receiver_id` | Получатель данных, для которого проверяется доставка |
| `signal_segments` | Участки `start_s`, `end_s`, `value_parameter` |
| `noise_sigma_parameter` | ID опорной ошибки измерения в паспорте |
| `noise_reference_exposure_parameter` | ID соответствующего опорного времени в паспорте |
| `source_ref`, `assumptions` | Происхождение кривой и явные допущения модели |

Значения участков и шума читаются из `context['parameter_registry']`.
`value_parameter` ссылается на запись в единице `measurement_unit`,
опорное время — на запись, переводимую в секунды. Кривая сигнала
и каталог истинных событий задаются раздельно.

Генератор использует только действия `execution.executed_actions`,
связанные с целями `produces_observations=True`, нужным источником и
диапазоном. Пригодные интервалы определяются общими масками одиночного
телескопа, включая условия калибровки и потери данных. Если частичная
экспозиция не разрешена целью, её сокращение делает запись непригодной.

Для каждой пригодной экспозиции получается одно измерение:

$$
y_i=\overline s_i+\sigma_i z_i,\qquad z_i\sim\mathcal N(0,1).
$$

Случайная реализация привязана к `seed`, прибору, эпохе, источнику,
диапазону, цели и границам действия. Изменение только графика передачи
не меняет уже полученный сигнал. Изменение каталога событий или порога
также не используется для генерации среднего сигнала.

Неизвестная величина источника, пробел в кривой на пригодном интервале
или неизвестная ошибка дают `signal=None`. Такая запись не превращается
в отрицательное обнаружение. Ошибки формата настроек отклоняются как
`1245_SOLAR_OBSERVER_INVALID`; превышение оценённого бюджета —
`1151_SCIENCE_MEMORY_BUDGET` до генерации случайных чисел.

Результат — `SyntheticDataset`. В `records` лежат измерения, в `arrays`
— контекст. `provenance['measurement_diagnostics']` содержит средние,
ошибки, пригодное время и причины состояния доставки. Поле
`observation_assessment` сохраняет оценку пригодности экспозиций.
Если исполнение L3 неуспешно, полная история наблюдений не объявляется
подтверждённой.

## Формат `context` и журнала измерений

Тот же оцениватель может получить уже подготовленный журнал через
`solar_dataset(...)`. Это позволяет анализировать сохранённые измерения
без повторного запуска динамики. Происхождение журнала нужно указать явно.

| Поле `context` | Значение |
| --- | --- |
| `schema_version` | `'solar-event-observations-1.0'` |
| `instrument_id` | Идентификатор одного прибора |
| `event_class` | Класс событий, по которому оценивается результат |
| `start_s`, `end_s` | Интервал анализа в секундах от эпохи сценария |
| `measurement_unit` | Общая физическая единица сигнала, например `W/m2` |
| `parameter_registry` | Полный [паспорт физических входов](../../physics/parameters.md) |
| `response` | Статус и ссылки на параметры детектора |
| `events` | Каталог истинных событий для последующего сопоставления |
| `observation_history_complete`, `event_catalog_complete` | Явное указание полноты журнала и каталога |
| `memory_budget_bytes` | Необязательный предел памяти анализа |

В `response` поле `status` равно `model_known`, `calibrated` или `unknown`.
Метка `calibrated` не запускает калибровку: это заявленное свойство входа.
При `unknown` превышения не объявляются известными даже при наличии числа
порога. Остальные поля ссылаются на записи паспорта:

| Поле | Единица и назначение |
| --- | --- |
| `threshold_parameter` | Единица измерения; порог сигнала |
| `minimum_exposure_parameter` | Секунды; положительная минимальная экспозиция отдельного измерения |
| `merge_gap_parameter` | Секунды; неотрицательный разрыв для объединения соседних положительных записей |
| `minimum_match_overlap_parameter` | Секунды; требуемая длительность перекрытия обнаружения и события |
| `processing_delay_parameter` | Секунды; задержка обработки после поступления данных получателю |

Каждое событие имеет `event_id`, `event_class`, `start_s`, `end_s` и
`source_ref`. Длительность положительна, ID уникален. Каталог может содержать
событие, пересекающее границу анализа. Оно будет отмечено как обрезанное
окном, а не посчитано полностью изученным.

Измерение содержит:

| Поле | Смысл |
| --- | --- |
| `measurement_id` | Уникальное имя записи; повтор не считается независимым измерением |
| `intervals_s` | Непустой список интервалов экспозиции внутри окна анализа |
| `executed` | Подтверждено ли выполнение измерения в журнале |
| `usable` | `True`, `False` или `None` при неизвестной пригодности |
| `signal` | Средний скалярный сигнал либо `None` |
| `delivery_status` | `DELIVERED`, `NOT_DELIVERED` или `UNKNOWN` |
| `received_at_s` | Время поступления целого продукта либо `None` |
| `source_ref` | Происхождение записи |

Невыполненная запись не может содержать сигнал. Известное время
поступления допускается только с `DELIVERED` и не раньше окончания всех
интервалов этой записи. Одной метки `DELIVERED` без времени недостаточно
для расчёта своевременности.

`validate_solar_data(context, measurements)` проверяет формат и причинность,
а возвращает `ParameterRegistry`. Нарушение структуры даёт
`1241_SOLAR_DATA_INVALID`; неизвестные параметры детектора сохраняются как
неопределённость результата, если сама запись паспорта корректна.

## `threshold_detections(...)` — обнаружение без истинных меток

<!-- example: signature planner.plugins.science.spacecraft.solar_events:threshold_detections -->
```python
threshold_detections(
    measurements, *, threshold, minimum_exposure_s, merge_gap_s,
)
```

Это низкоуровневая функция для уже проверенных записей. `threshold`
имеет единицу сигнала, времена — секунды. Возвращается пара
`(detections, unknown_measurement_ids)`.

Запись становится положительной, если выполнена, пригодна и удовлетворяет
обоим условиям:

$$
T_i\geq T_{\min},\qquad y_i\geq y_{\mathrm{threshold}}.
$$

Минимальная экспозиция проверяется **до объединения**: несколько слишком
коротких записей не превращаются автоматически в одну пригодную.
Невыполненные и заведомо непригодные записи пропускаются. Неизвестные сигнал,
пригодность или нужные параметры попадают в список неизвестных, а не в
список отрицательных результатов.

Положительные записи сортируются и объединяются, когда начало следующей
не позже конца предыдущей группы плюс `merge_gap_s`. Внутри обнаружения
сохраняется объединение фактически наблюдавшихся интервалов. Пробел между
ними не считается наблюдавшимся лишь потому, что записи сгруппированы.

<!-- example: runnable solar_threshold_only -->
```python
from runpy import run_path
from planner.plugins.science.spacecraft.solar_events import threshold_detections

measurements = run_path('tutorials/spacecraft/16_solar_event_example.py')['make_measurements']()
detections, unknown = threshold_detections(measurements,
    threshold=5, minimum_exposure_s=1, merge_gap_s=0)
assert len(detections) == 2
assert unknown == []
assert detections[0]['measurement_ids'] == ['detected']
# Каталог событий вообще не передаётся этому детектору.
measurements[1]['signal'] = None
_, unknown = threshold_detections(measurements,
    threshold=5, minimum_exposure_s=1, merge_gap_s=0)
assert unknown == ['weak']
```

## `solar_summary(context, measurements)` — сопоставление и доставка

Функция сначала запускает детектор, затем сравнивает результат с событиями
нужного класса, пересекающими окно анализа. Временное перекрытие определяется
по реально наблюдавшимся интервалам обнаружения:

$$
O_{de}=\sum_k\max\left(0,\min(b_k,e_{\mathrm{end}})
                                  -\max(a_k,e_{\mathrm{start}})\right).
$$

Пара обнаружение–событие допускается при положительном перекрытии,
не меньшем `minimum_match_overlap`. Даже нулевой порог перекрытия
не разрешает сопоставить непересекающиеся интервалы.

Сопоставление выбирает максимально возможное число пар, причём каждое
событие и каждое обнаружение участвуют не более чем в одной паре.
Одно широкое оповещение не засчитывается сразу как несколько обнаруженных
вспышек. При неоднозначном временном соответствии число пар может быть
известно, а время обнаружения конкретного события — неизвестно.

Для данных получателя выполняется отдельный запуск того же детектора.
Измерение доступно после поступления и обработки:

$$
t_{\mathrm{available}}=t_{\mathrm{received}}+T_{\mathrm{processing}}.
$$

Учитываются только записи, доступные до конца анализа. Непереданное
измерение не может служить перемычкой между двумя группами обнаружений
на Земле. Время первого результата определяется по первому доступному
набору записей, который действительно даёт достаточное перекрытие с
событием, а не по любому более раннему ложному оповещению.

### Показатели сводки

| Показатель | Интерпретация |
| --- | --- |
| `structural_coverage_fraction` | Доля событий, хоть как-то пересекающихся с выполненными пригодными наблюдениями |
| `science_detectable_fraction` | Доля событий, сопоставленных с пороговыми обнаружениями на имеющихся измерениях |
| `detection_precision` | Доля обнаружений, сопоставленных с событиями |
| `false_positive_detections` | Число несопоставленных обнаружений при полной известной постановке |
| `delivered_event_fraction` | Доля событий, сопоставленных с обнаружениями по доступным получателю данным |
| `mean_first_delivered_detection_delay_s` | Средняя задержка первого достаточного доступного результата от начала соответствующего события |
| `maximum_first_delivered_detection_delay_s` | Максимальная такая задержка |
| `known_detections`, `known_matched_events` | Числа известных обнаружений и найденных пар |
| `censored_events`, `unknown_measurements` | Число событий за границами окна и измерений с неизвестным исходом детектора |

При полном наборе условий две основные доли имеют вид

$$
f_{\mathrm{events}}=\frac{N_{\mathrm{matched}}}{N_{\mathrm{events}}},\qquad
p_{\mathrm{detections}}=\frac{N_{\mathrm{matched}}}{N_{\mathrm{detections}}}.
$$

Пустой знаменатель даёт `None`. Неполный каталог, неполная история,
обрезанные события или неизвестный отклик не создают достоверную долю
успехов. Известные численные результаты сохраняются отдельно, общий
`status` становится `UNKNOWN`. Неизвестное время доставки или обработки
может оставить обнаружимость известной, но сделать доставленные
показатели и задержку неизвестными.

`event_delivery_times` содержит `first_available_s` и причину отсутствия
времени по сопоставленным событиям. Средняя задержка относится к событиям,
для которых такая оценка доступна; это не средняя задержка всех возможных
событий и не [возраст информации получателя](../data_transport/delivery.md).

## Самостоятельный пример полного оценивания

[Учебный журнал](../../../../tutorials/spacecraft/16_solar_event_example.py)
задаёт два события, три измерения и полный паспорт порогового правила.
Оба события покрыты наблюдениями, но второе даёт подпороговый сигнал.
Третье измерение превышает порог вне событий и остаётся ложной тревогой.
Это явные синтетические записи для изучения API, без запуска динамики
и без заявления о чувствительности реального солнечного прибора.

<!-- example: runnable solar_event_evaluation -->
```python
from runpy import run_path
from planner import MissionPlanner
from planner.domain import MissionProject

example = run_path('tutorials/spacecraft/16_solar_event_example.py')
dataset = example['make_dataset']()
project = MissionProject(name='solar-event-analysis')
project.add_item(dataset)
result = MissionPlanner(project).infer(dataset)

assert result.metrics['structural_coverage_fraction'] == 1
assert result.metrics['science_detectable_fraction'] == 0.5
assert result.metrics['detection_precision'] == 0.5
assert result.metrics['false_positive_detections'] == 1
assert result.metrics['delivered_event_fraction'] == 0.5
assert result.metrics['mean_first_delivered_detection_delay_s'] == 5
print(result.inference['event_delivery_times'])
```

Пять секунд в примере — время поступления 6 с плюс обработка 1 с минус
начало события 2 с. Время экспозиции, поступления и обработки не смешиваются.

## `solar_dataset` и `SolarEventScienceEngine.infer`

<!-- example: signature planner.plugins.science.spacecraft.solar_events:solar_dataset,SolarEventScienceEngine,SolarEventScienceEngine.infer -->
```python
solar_dataset(
    scenario, *, context, measurements, schedule_hash, source_ref, source_kind,
)
SolarEventScienceEngine().infer(dataset)
```

`solar_dataset` проверяет и копирует входы в `SyntheticDataset`, сохраняя
происхождение и идентичность содержимого. `source_ref` обязателен;
`source_kind` выбирается из видов происхождения паспорта. Научный
оцениватель отклоняет источник `unknown` с `1251_SOLAR_SOURCE_UNKNOWN`.
Изменение записей или контекста после фиксации даёт `1240_SOLAR_DATA_CHANGED`.
Для нового порога или каталога нужно создать новый набор с новым
происхождением, а не редактировать сохранённое измерение без обновления его
контекста.

`infer` возвращает `ScienceEvaluation`: показатели в `metrics`, единицы
в `metric_units`, сопоставления, обнаружения и диагностические поля в
`inference`. Прямой вызов эквивалентен научной стадии общего
`planner.infer(dataset)` при выбранном `science='solar_events'`.

Независимость порогового детектора от истинного каталога можно проверить
отдельно, не изменяя сохранённый набор:

<!-- example: runnable solar_truth_and_unknown_response -->
```python
from copy import deepcopy
from runpy import run_path
from planner.plugins.science.spacecraft.solar_events import solar_summary

example = run_path('tutorials/spacecraft/16_solar_event_example.py')
context, measurements = example['make_context'](), example['make_measurements']()
original = solar_summary(context, measurements)
shifted = deepcopy(context)
shifted['events'][0].update(start_s=25, end_s=27)
relabelled = solar_summary(shifted, measurements)
assert relabelled['detections'] == original['detections']
assert relabelled['metrics']['science_detectable_fraction'] == 0

unknown = deepcopy(context)
unknown['response']['status'] = 'unknown'
unavailable = solar_summary(unknown, measurements)
assert unavailable['metrics']['structural_coverage_fraction'] == 1
assert unavailable['metrics']['science_detectable_fraction'] is None
assert unavailable['status'] == 'UNKNOWN'
```

В исследованиях основного аппарата и отделяемого модуля каждому задаются
свои источник измерений, журнал доставки и получатель. Общие функции
позволяют сравнивать эти данные, но не назначают им автоматически одинаковый
радиоканал или одинаковый срок доставки.

Исходники: [усреднение сигнала и шум](../../../../src/planner/physics/instrumentation/temporal_measurement.py),
[генератор измерений](../../../../src/planner/plugins/science/spacecraft/solar_observation.py),
[обнаружение и оценка событий](../../../../src/planner/plugins/science/spacecraft/solar_events.py),
[схема генератора](../../../../src/planner/plugins/science/spacecraft/schemas/solar-observer-1.0.json),
[схема журнала](../../../../src/planner/plugins/science/spacecraft/schemas/solar-event-observations-1.0.json).


## Диск Солнца и возраст измерений

При заданном `source_model.disk_geometry` модуль читает штатные эфемериды и кватернионы SOAP выбранного аппарата. Для каждой границы и внутренних отсчётов экспозиции проверяются полный угловой радиус Солнца в поле датчика и перекрытие диска Землёй. Направления рассчитаны геометрически по встроенной эфемериде Astropy, Земля сферическая. Это проверка на сетке выходов SOAP. В диагностике измерения сохранены запас поля и запас до лимба в радианах.

В `context.freshness` указываются тот же получатель и известное время генерации начальной версии либо null. Успешная квитанция обновляет часы получателя по концу последнего пригодного интервала своей записи. Интеграл возраста и его максимум вычисляются штатной функцией `age_of_information`. Временное покрытие прибора оценивается по объединению экспозиций. Промежуток до первой записи с неизвестным начальным состоянием учитывается отдельно. [Программа S04](../../experiment/scenarios/solar_monitoring.md).
