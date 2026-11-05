# Паспорта параметров и происхождение чисел

[Физические контракты](README.md) · [Ресурсы КА](../scenarios/spacecraft/RESOURCES.md)

`mission_planner.plugins.parameters` предоставляет `ParameterRecord` и
`ParameterRegistry`. Это данные плагинов, сохраняемые существующим MSB
`DataProduct` с форматом `parameter-registry-1.0`. Новых предметных классов
MSB, операций или HTTP routes нет.

Паспорт проверяет структуру записи: `model_fidelity=parameter_only`,
`validity_scope=structural`. Наличие чисел не подтверждает физику модели,
native SOAP, научную оценку или пригодность оборудования.

## Состав записи

| Поле | Смысл |
| --- | --- |
| `parameter_id`, `label`, `quantity` | Имя, физический смысл и контракт размерности |
| `unit` | Явная линейная единица Astropy; Ah поддерживается как A h |
| `value` | Конечное число либо `null`; bool и NaN/Inf запрещены |
| `parameter_bounds` | Закрытый интервал в единицах записи; одна граница может быть `null` |
| `allowed_values` | Необязательный конечный набор в тех же единицах |
| `source_kind` | `flight_confirmed`, `project_published`, `heritage`, `literature`, `synthetic`, `user_assumption`, `unknown` |
| `source_url_or_ref`, `retrieval_date` | Источник и дата проверки; обязательны для известного типа источника |
| `calibration_status` | Явное описание калибровки; встроенные пресеты не калиброваны |
| `coverage` | Конфигурации, к которым относится запись |
| `model_assumptions` | Ограничения модели и интерпретации числа |
| `unknown_reason` | Объяснение отсутствующего точечного значения |
| `confirmation_ref` | Внешнее evidence для заявленного `flight_confirmed` |

Программа проверяет наличие ссылки подтверждения, но не утверждает, что
самостоятельно проверила истинность внешнего инженерного документа.
`hardware_certified` не является допустимым scope паспорта.
Пользовательская `DataProduct.data_schema` не отменяет схему потребителя.

Единицы проверяются без equivalencies: мощность в kg отвергается, Ah
переводится в C, но не в Wh. Физическую пригодность определяют модели;
паспорт проверяет объявленные допустимые границы, не заменяя уравнения.

Реестр имеет `configuration_id`, `registry_id`, `revision` и content hash,
включающий значения, источники, даты, диапазоны и единицы. Слияние разных
конфигураций запрещено. Противоречащие записи дают `PARAMETER_CONFLICT`,
не усредняются. `require_value()` отвергает диапазон без выбранного числа
и неизвестный источник; середина интервала и нуль не подставляются.
Прямые Python-конструкторы проходят те же проверки, коллекции неизменяемы.

## Раздельные пресеты

Фабрика `mission_planner.scenarios.spacecraft.navigator_profiles.navigator_registry(id)`:

| ID | Что задано |
| --- | --- |
| `navigator_generic` | Опубликованные диапазоны массы семейства и мощности для ПН; предельная заправка |
| `navigator_sm_project` | Проектная масса платформы, предельная заправка и канал научных данных |
| `navigator_arka_project` | Раздельные суточный цикл основного аппарата и пяти­минутная цель доставки ОАИМ |
| `navigator_spectr_r_reference` | Отдельный reference; неподтверждённые численные поля неизвестны |
| `navigator_spectr_rg_reference` | Отдельный reference; числа семейства не выданы за его параметры |
| `navigator_heritage_reference` | Наследуемые СБ и явно модельные ограничения аккумулятора/SSD/БРТК |
| `synthetic_navigator_family` | Диапазоны для sensitivity, не доверительные интервалы аппаратуры |

У всех пресетов неизвестны индивидуальные пределы роторов и тепловая ёмкость
реального аппарата. SEFD без источника неизвестна; параметр радиоприёмника
не добавляется к «Арке-М» или «Спектру-РГ» по аналогии.

Источники проверены 26 октября 2026 года:

- [НПО Лавочкина, семейство](https://www.laspace.ru/ru/activities/products/platformy/bmss-navigadtor/):
  850–980 kg, максимум для ПН 600–1150 W, предельная заправка 570 kg.
  Прямое получение страницы завершалось timeout; числа сверены по содержимому
  этой официальной страницы в поисковом индексе. Это не параметры СМ.
- [«Миллиметрон», Navigator-SM](https://www.millimetron.ru/en/general/space-bus):
  платформа 1770 kg, максимальная заправка 900 kg, канал 1.2 Gbit/s.
  Масса платформы не присваивается полной массе тела SOAP. Упоминание НИОКР
  15 Gbit/s не меняет канал этого пресета.
- [Материал пресс-службы РАН об «Арке-М»](https://onznews.wdcb.ru/oct26/sovet-ran-po-kosmosu-perspektivy-proektov-spektr-m-i-arka-m.html):
  суточная передача основного аппарата на РТ-22 и собственный канал ОАИМ
  с целью доставки за пять минут. 86400 SI s — модель суточного цикла,
  300 s — проектное требование, не измеренная задержка.
- [Ресурсный контракт](../scenarios/spacecraft/RESOURCES.md): 8.17 m²,
  0.268 BOL и 0.30 потери КПД имеют тип `heritage`. Предел 70 Ah,
  семь SSD по 52.8 TB и две линии по 600 Mbit/s — `user_assumption`,
  не подтверждённые характеристики произвольного КА.

## Python и общий run_task

Для открытого `planner` создание/просмотр не запускают SOAP, GDS или обучение:

```python
passport = planner.run_task(
    planner.project, task="parameter_passport", preset="navigator_sm_project"
)
report = planner.run_task(passport, task="parameter_passport_view")
```

Для собственных данных передайте `registry=registry.to_dict()` вместо
`preset`. Запись использует worker; read-only представление доступно через
существующий `objects/{name}/tasks/parameter_passport_view`.

Привязка к сохранённому `ExperimentIntent` создаёт новую версию:

```python
branch = planner.run_task(
    intent, task="parameter_passport", passport_name=passport.name
)
```

Численные настройки не переписываются. L3 адаптер
`plugins/twin/spacecraft/spacecraft_passport.py` связывает только тождественные величины:
площадь/КПД/деградацию СБ, заряд/напряжение АКБ, параметры одного теплового узла.
Предельная заправка и масса платформы не становятся начальными native состояниями.
Остальные записи получают `not_bound`; отсутствующее поле — `model_input_missing`.
Противоречие чисел и выход за диапазон запрещают привязку. Число внутри
опубликованного диапазона само по себе не подтверждено.

Перед каждым ресурсным расчётом и до native SOAP проверяются hash паспорта
и соответствие текущим настройкам. После правки численного поля согласованно
создайте новую версию паспорта и intent. Старое подтверждение не наследуется.

## Старые проекты

Проекты без паспорта используют прежние контракты. Для сохранения явных
настроек без переинтерпретации:

```python
passport = planner.run_task(
    intent, task="capture_parameter_passport", configuration_id="my-explicit-input"
)
branch = planner.run_task(intent, task="parameter_passport", passport_name=passport.name)
```

Числа помечаются `user_assumption` со ссылкой на исходный snapshot;
отсутствующие поля остаются `null`. Импорт ограничен L3 `BINDINGS`.
Прочие настройки и пользовательские поля сохраняются целиком в intent.
Это не автоматическая паспортизация всех приёмников, антенн и действий;
их предметные bindings и научные потребители остаются частью W01–W07.

## Проверки

`tests/test_parameter_passports.py` проверяет единицы, null/диапазоны, пресеты,
конфликт источников, hash, обход data_schema, отказ до SOAP, зарегистрированные
задачи, MSB save/reopen и сохранность исходного intent. Результаты проверок
и wheel учитываются в [реестре выполнения](../research/IMPLEMENTATION_LEDGER.md).
