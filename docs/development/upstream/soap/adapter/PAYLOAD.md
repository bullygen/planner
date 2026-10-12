# Payload и действия

Рабочий редактируемый пример —
[`spectrr_short.json`](../../../../../src/mission_planner/plugins/twin/soap_adapter/examples/spectrr_short.json). Payload можно
передать как `dict` или путь к JSON.

Обязательные блоки:

- `simulation`: `start_time`, неотрицательный `interval`, положительный `step`;
  `output_step` также должен быть положительным;
- `spacecraft`: шестимерный `state_vector`, quaternion `w,x,y,z`, трёхмерный
  `angular_velocity`, диагональ `inertia_tensor`, положительная `mass`;
- `geometry`: counts должны точно совпадать с длиной parameters;
- `control_systems`: gyrostats и reaction wheels взаимоисключающие, число
  wheels кратно четырём, control order содержит только `0/r/g/m`;
- `forces`: flags имеют JSON boolean;
- `attitude_modes`: count и parameters совпадают, время корректно,
  интервалы не пересекаются.

Для маховиков требуются физически допустимые главные моменты инерции и
осесимметричный ротор (`Ix=Iy`). Сертифицированные examples используют одну
пирамиду из четырёх маховиков. Двигатели разгрузки задаются через явные поля
`position`, `effective_exhaust_velocity_body_m_s`, `propellant_mass_kg`,
`max_thrust_n`; старые `limits/mass` в `pulse_engines` не принимаются.
Единицы, знаки, общий запас топлива и ограничения модели:
[двигатели и маховики](../../../../scenarios/spacecraft/PROPULSION.md).

Точное касание `stop` и `scan` запрещено самим SOAP, хотя native runtime не
печатает при этом код. Оставляйте хотя бы один integration step:

```python
actions = (
    SoapAction.stop(0, 1),
    SoapAction.scan(2, 2, (0, 0, 0.001)),
)
```

`run_action` и `run_sequence` формируют `attitude_modes` заново. Интервал
модели расширяется до конца последнего действия, если исходный горизонт короче.
Уже достаточный горизонт сохраняется без добавления лишнего шага.
Пути входных файлов разрешаются относительно исходного JSON, затем по basename
в локальном `Files`. Все output paths принудительно направляются в sandbox
конкретного run. `dump_speed` и `acc_speed` в каждом блоке reaction wheels
обязаны быть явными положительными конечными JSON-числами. Пропуск, `null`,
boolean, строка или неположительное значение дают
`1461_reaction_wheels.parameters` / `INPUT_INVALID` до установки и запуска
SOAP. Значения из учебного примера не подставляются. Нуль `acc_speed`, который
native конструктор трактует как копирование `dump_speed`, также не принимается.

`input_statistics=true` требует интерактивного Y/N в upstream console. В
коннекторе он всегда отключается с issue
`INTERACTIVE_INPUT_STATISTICS_DISABLED`. `validate(native=True)` подставляет
изолированный interval 0: JSON и нативные inputs читаются, но длинная модель не
запускается.
## Неизменная база и последовательность исполнения

`scenario.config.soap_payload` хранит канонический предметный JSON SOAP:
физические параметры, геометрию, начальное состояние орбиты, органы управления
и силы. Перед запуском `SoapTwin` делает независимую копию. Из расписания
он задаёт только эпоху и горизонт; `action_sequence(schedule)` строит
команды из `action.parameters.soap`. `SoapSimulator.run_sequence` заменяет
`attitude_modes` в своей копии через `with_actions`. Остальные поля базового
JSON не переписываются и не разделяют изменяемые вложенные списки с результатом.

| Понятие действия | Явный adapter kind | Поле SOAP |
| --- | --- | --- |
| `slew_to_target` | `slew`, `quaternion_wxyz` | `slew_motion`, quaternion в порядке w,x,y,z |
| `hold_attitude` | `stop` | `stop_motion` |
| `scan` | `scan`, `velocity_rad_s` | `scan_motion`, угловая скорость в rad/s |
| `momentum_dump` | `dump` | `dump` |
| `idle` | `none` либо явно определённый `stop` | Нет новой команды либо `stop_motion` |

Это отображение семантики, а не требование переименовать все существующие
MSB действия. Например, `point` использует `soap.kind=stop`, а служебные
действия без управления корпусом — `none`. Неизвестное или отсутствующее
отображение вызывает `ROUTINE_ADAPTER_MISSING`. Кватернион вычисляет
предметная геометрия; сеть и GDS его не угадывают. БКНА остаётся отдельным
ресурсным/приборным контрактом при удержании корпуса и не превращается в
SOAP scan. Автоматическое удержание в промежутке требует явно заданной
мощности; это не новая научная экспозиция.

Training использует этот же `SoapTwin` в
`plugins/training/evaluation.py::simulate_batch`; native preflight и хранение
raw outputs задаёт `SpacecraftTrainingDomain` в `input_adapters.py`.
Отдельный L4 читает сохранённое исполнение. Здесь нет второй SOAP-схемы в общем
`domain` и без прямого запуска бинарного файла. Короткие проверки
`tests/test_soap_execution_contract.py` проходят путь до границы исполнения
адаптера, проверяют вложенную неизменность базы, замену старых команд,
времена, quaternion, velocity и два варианта idle. Они не выполняют SOAP
rollout и не подтверждают физическую точность scan/slew. Отдельные контрактные
проверки `tests/test_spacecraft_scheduler.py` покрывают сохранение, replay
и repair автоматически добавленных удержаний.

## Входы аппарата для Training §13

Полный `soap_payload` сохраняется в `ExperimentIntent` и каноническом
training instance. Краткая проекция `initial_state` не заменяет его и не
добавляет отсутствующую ресурсную модель. Поля проходят через один SOAP
adapter; training не обращается к `Control`/`Satellite` C++ напрямую.

| Требуемые поля | Представление и назначение |
| --- | --- |
| `simulation.start_time`, `interval`, `step`, `output_step` | Эпоха, горизонт, шаг интегрирования и выдачи. Для конкретного плана L3 меняет эпоху/горизонт; native preflight использует отдельную копию с interval 0 |
| `spacecraft.state_vector` | Шесть исходных компонент положения/скорости; сохраняются в `initial_state.spacecraft` и полном payload. Внешняя орбита использует отдельный проверяемый `simulation.orbit_file` |
| `spacecraft.quaternion`, `angular_velocity` | Исходные ориентация w,x,y,z и угловая скорость корпуса; сохраняются в полной конфигурации и проекции initial state |
| `spacecraft.inertia_tensor`, `mass` | Заданная диагональ инерции и масса корпуса; остаются в payload. Добавление аппаратных масс/инерций выполняет native parser, не builder датасета |
| `geometry.polygons` | `count` и `parameters`: положение, нормаль, площадь и оптические параметры. Сохраняется также остальная заданная геометрия |
| `control_systems.reaction_wheels` | Число 4×N роторов и N блоков параметров; таблица ниже |
| `control_systems.pulse_engines` | Явные положение, скорость истечения, запас топлива и предел тяги каждого сопла; [контракт](../../../../scenarios/spacecraft/PROPULSION.md) |
| `control_systems.control_order` | Выбор первого/второго органа управления; допустимый vocabulary проверяет адаптер |
| `attitude_modes.slew_motion`, `stop_motion`, `scan_motion`, `dump` | Команды формируются из плана через `SoapAction`; старые команды базы заменяются целиком |
| `forces.*` | Флаги физических воздействий из заданного JSON. Имена, значения и provenance остаются в сохранённом входе |
| `filenames.input.*`, `filenames.output.*` | Внешние входы получают абсолютные пути и hashes паспорта вызова. Выходы перенаправляются в отдельный run directory |

Параметры одного блока `reaction_wheels.parameters[i]`:

| Поле | Смысл в закреплённом входном контракте |
| --- | --- |
| `location` | Три компоненты положения, m |
| `angles` | Два угла конфигурации пирамиды, deg; native parser переводит их в радианы |
| `inertia` | Три главных момента ротора, kg m²; ограничения осесимметричной модели проверяются отдельно |
| `mass` | Масса ротора, kg |
| `initial_speed` | Четыре исходные скорости роторов, rad/s; весь вектор сохраняется в initial state под индексом блока |
| `speed_limit` | Предел скорости, rad/s; native переводит его в предел момента через осевую инерцию |
| `pyramid_apex` | Ось конфигурации X/Y/Z |
| `dump_speed`, `acc_speed` | Явные скорости изменения момента, размерность N m по использованию в текущем C++ коде; это не ускорение вращения в rad/s² |

Интерпретация последней строки следует из чтения закреплённых
[`input.cpp`](https://github.com/afraerman/soap_development/blob/34eda75ac1a18e5ab63a90b88aa619a2bc740a15/input.cpp),
[`control.cpp`](https://github.com/afraerman/soap_development/blob/34eda75ac1a18e5ab63a90b88aa619a2bc740a15/control.cpp)
и `satellite.cpp`, а не из названия поля. Раздельные физические величины скорости
rad/s, инерции kg m² и момента N m также приведены в
[контракте Basilisk](https://avslab.github.io/basilisk/Documentation/architecture/msgPayloadDefC/RWConfigLogMsgPayload.html).
Различие выражений длительности при разных шагах SOAP ещё требует исправления
и отдельного воспроизведения; см. [разбор для разработчика](../SOAP_UPSTREAM_ISSUES.md).
Явное число не означает подтверждённую характеристику реального привода.

Внутренний `Control::getMinSlewTime` участвует в native планировании slew;
APS запрашивает длительности через adapter/prefix replay. Внутренние
`makeCheckpoint/getCheckpoint` сохраняют C++ объекты процесса и не имеют
публичного сериализуемого request/response. Поэтому `capabilities()` явно
возвращает `stateful=false`, `checkpoint_restore=false`. Сохранённый snapshot
планировщика или кэш результата не объявляется native checkpoint. Эта часть
§13, вместе с полным transition-контрактом §16, остаётся открытой.

Проверки `test_training_soap_inputs.py` используют готовый JSON двух сценариев:
полный input → CAS → восстановление → подготовка файлов, неизменность источника
и ранний отказ на неизвестных характеристиках. Они не запускают SOAP,
орбиту, обучение или генерацию рабочих данных.

## Временная ось

Перед native запуском адаптер проверяет, что `simulation.interval` соответствует
SI-интервалу от `simulation.start_time`. Текущая временная ось SOAP не поддерживает
добавочную секунду UTC: интервал, заканчивающийся в ней или пересекающий её,
даёт `LOCAL_TIME_SCALE_UNSUPPORTED` / `INPUT_INVALID` до обращения к установке.
Подробности и примеры: [контракт времени](../../../../reference/TIME_CONTRACT.md).

