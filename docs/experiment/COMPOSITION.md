# Состав эксперимента: объекты, приборы и связи

Общий состав описывает, какие объекты участвуют в одном опыте, где размещены
приборы, кто наблюдает источник и куда должны поступить данные. Один объект
сохраняет свою идентичность при нескольких ролях. Например, антенна может
нести научный приёмник и одновременно быть получателем downlink.

Состав сохраняется как `DataProduct` формата `experiment-system-1.0`.
Доступны сборка в Python, форма в браузере, проверка связей и чтение общей
структуры. Автоматическое совместное исполнение L2–L4 по этому формату
не предоставляется. Ссылки на подготовленные входы моделей и последовательность
MSB можно записать, но их наличие не удостоверяет физическую совместимость.

## Объекты и их роли

Каждая запись `components` содержит уникальный `id`, понятное `title`,
предметный `kind` и список `roles`. `kind` — открытая строка: новый внешний
прибор не требует добавления нового класса в ядро проекта. Роли определяют
допустимые связи общего описания:

| Роль | Смысл |
| --- | --- |
| `carrier` | Носитель с собственной системой координат |
| `instrument` | Научный прибор, участвующий в наблюдении |
| `transmitter` | Отправитель данных линии связи |
| `receiver` | Получатель данных линии связи |
| `target` | Цель наблюдения |
| `processor` | Объект, предназначенный для обработки данных |

Роли могут сочетаться. Аппарат с передатчиком имеет `carrier` и `transmitter`;
наземная антенна с функцией приёма данных — `carrier` и `receiver`.
Наземный научный приёмник описывается отдельным прибором на этой антенне.
Имя физического объекта не выводится из координат или похожего названия.

Необязательное `input_ref` указывает имя сохранённого объекта проекта,
содержащего подготовленный вход модели. Общий просмотр сообщает наличие
этого объекта; проверка формата, параметров и совместимости выбранной
физической модели относится к её исполнителю.

## Размещение приборов

`mounts` связывает `instrument_id` с `carrier_id`. У прибора может быть один
носитель; циклы и самопривязка запрещены. Вложенное размещение допустимо,
если промежуточный объект явно имеет обе роли: прибора и носителя.
Самостоятельный прибор без родителя должен также иметь роль `carrier`.

`position_m` содержит положение начала системы прибора в системе носителя,
в метрах. `quaternion_wxyz` — единичный кватернион поворота осей прибора
в систему носителя. Смысл этих входов задаётся преобразованием координат:

$$
\boldsymbol{x}_{\mathrm{carrier}}
=R(q)\boldsymbol{x}_{\mathrm{instrument}}+\boldsymbol{r}_{\mathrm{mount}}.
$$

Проверка состава контролирует конечность координат и единичную норму
кватерниона с допуском абсолютной ошибки 0.00000001. Она не нормирует
неверный кватернион автоматически и не рассчитывает движение носителя.
Нулевое смещение и единичный поворот должны быть заданы явно, если именно
такое размещение принято для опыта.

## Наблюдения и передача данных

`observations` задаёт `id`, `target_id`, список `instrument_ids`, окно
`window_s` и длительность `duration_s`. Несколько приборов в одной записи
описывают запрошенное совместное наблюдение. Эта запись сама не создаёт
интерферометрическую задержку или совместные видности.

Все времена задаются в секундах от общей `epoch_utc`. Условия окна:

$$
0\leq t_{\mathrm{start}}<t_{\mathrm{end}}\leq T,
\qquad 0<\Delta t\leq t_{\mathrm{end}}-t_{\mathrm{start}}.
$$

`connections` описывает направленные линии с `transmitter_id` и `receiver_id`.
Необязательное `input_ref` сохраняет имя входа радиолинии. Координаты,
дальность, наведение, пропускная способность и радиовидимость не определяются
одними ролями отправителя и получателя.

`transfers` ссылается на `connection_id`, набор `observation_ids` и
`instrument_ids`, данные которых требуется доставить. Также задаются окно
передачи и срок `deadline_s`. Приборы должны участвовать в указанных
наблюдениях. Для описываемой прямой передачи они должны находиться на том же
носителе, что и передатчик. Автоматический маршрут через ретрансляторы здесь
не строится.

Срок полного поступления не может быть раньше самого раннего окончания
заданного наблюдения. Эта необходимая проверка не оценивает реальное время
доставки: его определяют объём данных, буфер, допустимые контакты и модель
линии. Перекрытие окон передачи и наблюдения само по себе не отклоняется;
совместимость их исполнения определяется соответствующими моделями.

## `compose_experiment(...)`: собрать описание в блокноте

Функция находится в `mission_planner.scenarios.composition` и возвращает
обычный `DataProduct`. Она использует общий контракт эксперимента, а не
выполняет отдельный физический сценарий.

| Аргумент | Назначение |
| --- | --- |
| `name` | Имя сохраняемой версии объекта в проекте |
| `system_id` | Идентификатор описываемой системы |
| `epoch_utc`, `horizon_s` | Общая эпоха UTC и горизонт опыта |
| `components` | Объекты с уникальными ID и ролями |
| `mounts` | Размещение приборов с положением и поворотом |
| `connections` | Направленные линии передачи |
| `observations` | Запрошенные одиночные или совместные наблюдения |
| `transfers` | Задания доставки выбранных данных |
| `workflow_ref` | Необязательное имя сохранённого `PipelineDefinition` |

Ниже — самостоятельный пример состава с двумя аппаратами, совместной
наземной антенной и другой станцией получения данных. Положения приборов
и времена условные, физические модели и их начальные состояния не заданы.
Код проверяет структуру опыта и не запускает РСДБ или передачу.

<!-- example: runnable compose_joint_system -->
```python
from datetime import UTC, datetime
from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import MissionProject
from mission_planner.scenarios.composition import compose_experiment

components = [
    {'id': 'sc-a', 'title': 'Аппарат А', 'kind': 'spacecraft', 'roles': ['carrier', 'transmitter']},
    {'id': 'sc-b', 'title': 'Аппарат Б', 'kind': 'spacecraft', 'roles': ['carrier', 'transmitter']},
    {'id': 'rx-a', 'title': 'Прибор А', 'kind': 'radio_receiver', 'roles': ['instrument']},
    {'id': 'rx-b', 'title': 'Прибор Б', 'kind': 'radio_receiver', 'roles': ['instrument']},
    {'id': 'ground', 'title': 'Общая антенна', 'kind': 'antenna', 'roles': ['carrier', 'receiver']},
    {'id': 'rx-ground', 'title': 'Наземный прибор', 'kind': 'radio_receiver', 'roles': ['instrument']},
    {'id': 'delivery', 'title': 'Отдельный получатель', 'kind': 'antenna', 'roles': ['carrier', 'receiver']},
    {'id': 'source', 'title': 'Источник', 'kind': 'radio_source', 'roles': ['target']},
]
mounts = [
    {'instrument_id': instrument, 'carrier_id': carrier,
     'position_m': [1., 0., 0.], 'quaternion_wxyz': [1., 0., 0., 0.]}
    for instrument, carrier in [('rx-a', 'sc-a'), ('rx-b', 'sc-b'), ('rx-ground', 'ground')]]
connections = [
    {'id': 'line-a', 'transmitter_id': 'sc-a', 'receiver_id': 'ground'},
    {'id': 'line-b', 'transmitter_id': 'sc-b', 'receiver_id': 'delivery'}]
observations = [{'id': 'joint-scan', 'target_id': 'source',
    'instrument_ids': ['rx-a', 'rx-b', 'rx-ground'], 'window_s': [20., 100.], 'duration_s': 40.}]
transfers = [
    {'id': 'send-a', 'connection_id': 'line-a', 'observation_ids': ['joint-scan'],
     'instrument_ids': ['rx-a'], 'window_s': [120., 180.], 'deadline_s': 200.},
    {'id': 'send-b', 'connection_id': 'line-b', 'observation_ids': ['joint-scan'],
     'instrument_ids': ['rx-b'], 'window_s': [120., 180.], 'deadline_s': 200.}]
system = compose_experiment('system-version-1', system_id='joint-system',
    epoch_utc=datetime(2026, 1, 1, tzinfo=UTC).isoformat(), horizon_s=300.,
    components=components, mounts=mounts, connections=connections,
    observations=observations, transfers=transfers)
project = MissionProject(name='combined-experiment')
project.add_item(system)
planner = MissionPlanner(project)
view = planner.run_task(system, task='inspect_experiment_system')
assert view['usage']['ground']['observations'] == ['joint-scan']
assert view['usage']['ground']['receptions'] == ['send-a']
assert view['usage']['delivery']['receptions'] == ['send-b']
assert not view['execution_checked']
```

Одна запись `ground` используется в обеих ролях. Это сохраняет общую
идентичность в постановке. Совместное физическое состояние антенны должно
обеспечиваться исполнителем; `usage` содержит запрошенные применения,
а не рассчитанную занятость, доступность или успешные передачи.

## Проверка, сохранение и чтение

`validate_system(definition)` проверяет заполненный словарь и возвращает
индексы `components`, `parents`, `owners`. Вход не меняется. `parents`
содержит непосредственных носителей, `owners` — корневые объекты размещения.
Ошибки сообщаются с кодом `EXPERIMENT_SYSTEM_INVALID` и подробностями ссылки
или поля. Это проверка структуры и необходимых временных условий.

`system_product(name, definition)` создаёт `DataProduct` с копией входа и
схемой. `read_system(product)` возвращает копию описания, заново проверенную
по контракту установленного модуля. Схема из самого пользовательского
файла не отменяет эту проверку. Сохранение проекта и новая версия выполняются
обычными [операциями хранения](../architecture/STORAGE.md).

`system_view(definition)` и `planner.run_task(..., task='inspect_experiment_system')`
показывают размещение и использование общих носителей. Через MSB также
проверяется наличие названных `input_ref` в проекте и тип `workflow_ref`.
Поля `execution_checked=False` и `model_inputs_checked=False` явно отделяют
этот просмотр от исполнения и проверки физической конфигурации.

## Работа в браузере

В пустом проекте нажмите «Создать эксперимент», выберите «Состав и связи
эксперимента». Добавьте объекты и роли, затем размещения, линии, наблюдения
и задания передачи. Участники выбираются из созданных объектов. Сохранение
проверяет те же связи, что Python API; новая правка создаёт отдельную версию.

Типовой HTTP-вызов сохранения — обычный `configure`, с `entity` и
`input_form='experiment_system'`. Чтение описания доступно без очереди:

```text
GET /api/projects/PROJECT/objects/OBJECT/tasks/inspect_experiment_system
```

Доступ определяется обычной аутентификацией и правами проекта. Выбор
`workflow_ref` не запускает последовательность автоматически. Общего
вычислительного запуска составного опыта из этой формы нет.

[Контракт состава](../../src/mission_planner/plugins/experiment/experiment_system.py)
· [Сборка и форма](../../src/mission_planner/scenarios/composition.py)
· [Просмотр через MSB](../../src/mission_planner/plugins/experiment/system_tasks.py)
· [Протоколы серий](README.md) · [Заготовки сценариев](scenarios/README.md).
