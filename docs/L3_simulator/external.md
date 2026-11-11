# Подключение внешнего цифрового двойника (L3)

## Что нужно написать и зачем

Нужна одна функция simulate(schedule, context). Она передаёт исходное состояние
и команды в существующий Python API симулятора и возвращает
context.execution(...). Согласование единиц, времени, команд и смысла ошибок
является содержательной частью адаптации.
В context.execution передаются успешность, действительно исполненные действия,
телеметрия с единицами, конечное состояние и обратная связь. Имя результата,
связь с расписанием и описание вычислителя оформляет ядро.
context.call_simulator(function, ...) учитывает начало прохода модели;
context.check() проверяет остановку внутри длинного цикла. Собственный
класс TwinEngine, счётчик и регистратор не нужны.
forecast=True объявляется только если эта же функция умеет считать неполную
программу от исходного состояния. Режим виден как context.operation == 'forecast';
его результат не становится разрешением исполнения полного плана.

Во всех уровнях вычислительная функция принимает **вход и context**.
Вход этой главы — `ScheduleCandidate`. Класс MSB или новую команду приложения
создавать не требуется. Существующие проверки типов, единиц, принадлежности
результата и неизменности исходных данных остаются на общей границе.

Остальное объявляется одним `Module`. Ниже `simulate` — ваша функция,
уже определённая в файле или предыдущей ячейке. Для собственного прибора
укажите его сценарий вместо `antennaarray`.

```python
from mission_planner.integration import Module, plugin

module = Module(
    name='my_computation',
    level='L3',
    run=simulate,
    scenarios=('antennaarray',),
)
application_plugin = plugin(module)
```

`name` — имя выбора в профиле, `scenarios` — область применения.
`parameters` описывает типы, допустимые значения и значения по умолчанию
для настроек алгоритма. Это нужно одновременно для Python и форм HTTPS.
Зависимости можно объявить в `packages=(...)`: их установленные версии
попадают в происхождение результата. Вычисление запускается внутри функции,
а не при импорте Python-файла.

## Блокнот и Python-скрипт

Для функции предыдущей ячейки не нужны wheel, TOML или поиск файла её исходников.
К подготовленному проекту подключается объявление:

```python
from mission_planner.app.manipulator import MissionPlanner
from mission_planner.integration import notebook_plugins

planner = MissionPlanner(project, plugins=notebook_plugins(module))
intent.scenario.profile.twin = module.name
```

Выбирайте двойник во входной задаче до построения расписания. Затем вызывайте
`schedule` и `simulate`: проверка плана и его исполнение используют одну модель.
Изменение профиля уже проверенного плана отменяет прежнее подтверждение;
такой план требуется проверить заново. Полные самостоятельные блоки с
созданием входов приведены в примере ниже.

Настройки сохраняются в
`intent.scenario.config['module_parameters'][module.name]`.
У L1 параметры отдельного вызова `optimize` перекрывают одноимённые
настройки задачи. История, результаты и ошибки проходят через MSB.

Функция ячейки живёт в процессе блокнота. Новый worker не импортирует чужую
память: для очереди нужен установленный Python-файл.

## Новая папка в src и подключение через HTTPS

1. Создайте `src/my_computation/__init__.py`. Поместите туда функцию,
   объявление `Module` и `application_plugin = plugin(module)`.
   Для двух функций L4 используется `plugin(observer_module, science_module)`.
2. В существующий `include` раздела `[tool.setuptools.packages.find]`
   добавьте `"my_computation*"`, сохранив остальные пакеты. Добавьте точку подключения:

```toml
[project.entry-points."mission_planner.plugins"]
my_computation = "my_computation:application_plugin"
```

3. Выполните обычную пересборку/установку пакета и перезапустите сервер и worker.
   Библиотеки нового модуля тоже должны быть установлены в их среду.
   Добавление файла без обновления установленного пакета не меняет работающий сервер.

Отдельный регистратор, HTTP-маршрут, JavaScript или кнопка для модуля не нужны.
В разделе **«Конфигурация» → «Вычислительные модули»** он появляется
в списке своего уровня только для поддерживаемого типа задачи.
Поля настроек строятся из `parameters`; `title`, `description` и `x-unit`
дают им понятные подписи. Выбор и параметры сохраняются общей кнопкой
**«Сохранить новую версию»**.

Доступные действия над объектом определяет каталог операций MSB.
Выбор алгоритма не добавляет новую команду: используются общие операции
уровней. TOML регистрирует доверенный код при сборке; JSON проекта выбирает
его имя и не импортирует Python по произвольному пути.

[Сборка и установка в контейнере](../deployment/CONTAINER.md).
Ниже также показан вариант отдельного устанавливаемого пакета.

## Пример: MuJoCo: механизм с одним шарниром

В этом примере подключается самостоятельная библиотека MuJoCo с её
существующим Python API. Объект — жёсткое тело на одном шарнире с приводом
момента. Численное интегрирование выполняет MuJoCo; адаптер переводит
начальное состояние и команды расписания в вызовы библиотеки и возвращает
измеренные ею состояния.

Функция `simulate(schedule, context)` не наследуется от моделей антенны
или аппарата. `mujoco_module = Module(..., level='L3', forecast=True)`
создаёт общий адаптер; `MujocoTwin()` — его короткая фабрика для Python.
GDS получает прогнозы через готовый `GdsOracleAdapter` и одну
`mechanism_oracle(query, context)`.
Полный код — [mujoco_example.py](../../tutorials/mechanics/mujoco_example.py).
Описание нативных классов и функций находится в
[официальном Python API MuJoCo](https://mujoco.readthedocs.io/en/stable/python.html).

## Физическая постановка

Центр масс тела находится на расстоянии от оси шарнира. Положительное
направление вращения задаётся осью Y, сила тяжести направлена вдоль
отрицательной оси Z. Начальные угол и угловая скорость задаются явно.
Момент инерции относительно шарнира:

$$
I=I_c+m\ell^2.
$$

В принятой одностепенной модели движение описывается соотношением:

$$
I\ddot\theta+d\dot\theta+mg\ell\sin\theta=\tau(t).
$$

Здесь `I_c` — момент инерции тела относительно параллельной оси через
центр масс, `m` — масса, `ell` — расстояние до центра масс, `d` — коэффициент
вязкого сопротивления, `tau` — заданный момент привода. Формула объясняет
параметры модели; собственного интегратора этого уравнения в адаптере нет.

Для MuJoCo создаётся описание тела с явными массой и инерцией. Визуальная
геометрия не используется для их автоматического определения. Контактные
взаимодействия отключены, привод идеальный: команда момента меняется
на границе заданного интервала, а угол и скорость определяются динамикой.

## Входы `scenario.config['mechanism']`

| Поле | Единицы | Содержание |
| --- | --- | --- |
| `length_m` | м | Расстояние от шарнира до центра масс, положительное |
| `mass_kg` | кг | Масса тела, положительная |
| `inertia_com_kg_m2` | кг·м² | Положительный момент инерции через центр масс; диагональный тензор примера изотропен |
| `gravity_m_s2` | м/с² | Положительный модуль ускорения тяжести |
| `damping_nm_s` | Н·м·с/рад | Неотрицательный коэффициент сопротивления вращению |
| `initial_angle_rad` | рад | Начальный угол |
| `initial_velocity_rad_s` | рад/с | Начальная угловая скорость |
| `step_s` | с | Положительный шаг интегрирования |
| `max_abs_angle_rad` | рад | Положительный предел модуля угла для признания программы допустимой |
| `max_abs_velocity_rad_s` | рад/с | Положительный предел модуля угловой скорости |
| `max_steps` | отсчёты | Целый бюджет интегрирования от 1 до 100000 |
| `max_prefix_evaluations` | вызовы | Целый бюджет физических прогнозов одного поиска, от 1 до 100 |

Все физические числа конечны. Горизонт, начала и концы команд должны
лежать на сетке интегратора. Сетка L2 также задаётся явно через
`scenario.time_quantum_s`; в учебном входе она равна 0.05 с,
а шаг MuJoCo — 0.01 с.

`example_intent(seed=42)` создаёт вход с горизонтом 1 с и двумя командами
по 0.2 с. Их моменты равны 0.1 и −0.1 Н·м, времена размещения выбираются
из разрешённых окон. Масса равна 1 кг, расстояние до центра масс — 1 м,
начальный угол — 0.1 рад. Все параметры относятся к учебному объекту.

## Команды и передача в существующий API

Каждая команда имеет `kind='apply_torque'`, `target_id='hinge'`,
`resources=['drive']` и числовое `parameters['torque_nm']`.
Начало и длительность находятся в общих полях `Action`.
Команды одного привода не пересекаются.

Адаптер использует `mujoco.MjModel.from_xml_string`, `mujoco.MjData`,
`mujoco.mj_forward` и `mujoco.mj_step`. Начальные данные передаются в
`data.qpos` и `data.qvel`, управляющий момент — в `data.ctrl`.
На каждом шаге читаются время, угол и скорость. Числа копируются в записи
результата, поэтому последующее изменение массивов MuJoCo не переписывает
прошлую телеметрию. Этот принцип важен для API, предоставляющего изменяемые
представления внутренней памяти. [Описание семантики массивов MuJoCo](https://mujoco.readthedocs.io/en/stable/python.html#structs)

После конца команды момент становится нулевым. На интервале без команды
сохраняется естественное движение тела под действием тяжести и сопротивления.
Начальное состояние не устанавливается заново перед каждой командой.

## `simulate_nominal(schedule, seed=42)`

Метод получает проверенный `ScheduleCandidate` и возвращает `TwinRunResult`.
Каждый вызов создаёт собственные модель и состояние MuJoCo из входов
сценария. `seed` сохраняется в происхождении; случайный шум в этой модели
не добавляется.

`success=True` означает, что расчёт завершился и заданные пределы выдержаны
на отсчётах интегратора. Контроль между отсчётами не заявляется.
При нарушении предела расчёт останавливается; сохраняются доступные
состояния и причина. Выполненными считаются только команды, закончившиеся
до отказа.

В `telemetry` находятся строки со следующими полями:

| Поле | Содержание |
| --- | --- |
| `time_s` | Время состояния относительно исходной эпохи |
| `angle_rad`, `velocity_rad_s` | Угол и скорость, рассчитанные MuJoCo |
| `command_torque_nm` | Команда момента для интервала, начинающегося в данном отсчёте |
| `table`, `joint` | Название таблицы и шарнира |

`telemetry_units` хранит единицы. `final_state` содержит последнее доступное
подтверждённое состояние. Предупреждение численного ядра или нечисловые
значения дают `MUJOCO_UNCONFIRMED`; подозрительный отсчёт не заменяется
нулевым состоянием. Если достоверного состояния нет, сохраняется `None`.

`provenance` содержит версию библиотеки, шаг, число выполненных вызовов
`mj_step`, seed и описание выбранного вычислителя. Поле `native_runs`
самого адаптера считает попытки запуска вычислителя, включая пробы L2
и ошибки создания нативной модели. Общий `consume_simulator_call` проверяет
бюджет до запуска; нулевой бюджет не позволяет создавать физическую модель.
`bind_run_control` подключает остановку worker, которая проверяется также
внутри цикла интегрирования. Время и память дополнительно ограничивает
общий процесс исполнения.

## Физическая проверка на простом предельном случае

Для малого начального угла, нулевой начальной скорости, отсутствующих
момента привода и сопротивления полезен независимый линейный предел:

$$
\omega_0=\sqrt{\frac{mg\ell}{I_c+m\ell^2}},\qquad
\theta(t)\simeq\theta_0\cos(\omega_0t).
$$

Это способ сравнить численный выход с известным пределом физической задачи.
Для большого угла приближение не является точным решением; основной расчёт
остаётся нативным расчётом MuJoCo.

## Прогноз префикса для L2

`forecast_prefix(schedule, seed=42)` рассчитывает физику переданных команд
до указанного горизонта. Его вход и результат остаются `DRAFT`, без
`checked_hash`; `fidelity='native_prefix'`. Такой результат не является
разрешением исполнить полную программу или использовать его как научный
результат проверенного сеанса.

`mechanism_oracle(query, context)` описывает только физический смысл пробы:
для перехода она явно задаёт мгновенную смену команды идеального привода,
для операции вызывает `context.simulate(query.schedule, forecast=True)`.
Историю, публичные callbacks GDS и кэш предоставляет `GdsOracleAdapter`.
Полный код связи и случай ненулевого управления разобраны в
[инструкции L2](../L2_scheduler/external.md).

При размещении последней обязательной команды проверяется также движение
до конца горизонта. При локальном исправлении передаётся сохранённый
префикс; эпоха и начальное физическое состояние остаются исходными.
Тело не начинает движение заново с границы исправляемого окна.

Контекст сохраняет краткие результаты уже выполненных проб. Полные массивы
телеметрии всех проб в кэше не удерживаются. Смена входов внутри поиска
вызывает `PROVENANCE_INPUT_CHANGED`. Исчерпание бюджета возвращается GDS
как `TIMEOUT`, численная неопределённость — как `UNKNOWN`.

Учебный опыт содержит две обязательные команды. Иерархические ограничения физического состояния
требуют отдельного `state_samples`; этот метод в примере не объявлен.

## Регистрация: один L3 для планирования, проверки и исполнения

Пакет публикует `mujoco_module` под именем `example-mujoco` и настраивает
обычный `GdsScheduler`:

```python
GdsScheduler(dynamics_adapter=MechanismPlanningAdapter(),
             scenarios=('example-mujoco-mechanism',),
             plugin_id='example-mujoco-gds')
```

Общие операции `schedule`, `check` и `repair` связывают отдельный экземпляр
L2 с исполнителем из `scenario.profile.twin` через `with_twin`.
Общий объект реестра не перенастраивается для другого проекта.
`check_schedule(..., dynamics=True, twin=...)` вызывает именно переданную
модель и проверяет, что она вернула результат того же неизменённого плана.
Незнакомый сценарий без исполнителя не получает динамического подтверждения.

Для этого нового объекта в ядро не добавляется ветка с названием MuJoCo.
Данные модели, преобразование команд и единственная функция физической связи
находятся в самостоятельном модуле. История и технические callbacks — в ядре.
Роль основного приложения — общий вызов,
проверка связей, сохранение и управление вычислением.

## Самостоятельная установка

Файл примера размещается в отдельном проекте как
`src/mujoco_planner_example/__init__.py` со следующим описанием пакета:

```toml
[build-system]
requires = ["setuptools"]
build-backend = "setuptools.build_meta"

[project]
name = "example-mujoco-planner"
version = "0.1.0"
dependencies = ["asc-mission-planner", "mujoco-core==4.0.0"]

[project.entry-points."mission_planner.plugins"]
mujoco_mechanism = "mujoco_planner_example:application_plugin"

[tool.setuptools.packages.find]
where = ["src"]
```

Здесь используется пакет вычислительного ядра `mujoco-core`, импортируемый
как `mujoco`. Для данного расчёта окно визуализатора не создаётся.
Расширение устанавливается в окружение приложения и worker. Новому
процессу доступны его вычислители, фабрика входа и сценарный маршрут.

## Пример из блокнота после установки пакета

<!-- example: runnable mujoco_external_complete_run -->
```python
from mujoco_planner_example import example_intent
from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import MissionProject

intent = example_intent()
project = MissionProject(name='mechanical-experiment')
project.add_item(intent)
planner = MissionPlanner(project)
evaluation = planner.evaluate(intent)
assert evaluation.feasible and evaluation.twin.success
assert evaluation.science is None
assert evaluation.objectives['command_time'] == 0.4
assert len(evaluation.twin.executed_actions) == 2
assert evaluation.schedule.diagnostics['external_dynamics']['native_prefix_evaluations'] >= 2
print(evaluation.twin.final_state)
```

Этот вызов включает реальные пробы при поиске, проверку полного плана
и его итоговый расчёт выбранным MuJoCo-исполнителем.

<!-- example: runnable mujoco_external_invalid_program -->
```python
from mujoco_planner_example import example_intent
from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import MissionProject

intent = example_intent()
first = intent.goals.get_items()[0]
first.parameters['torque_nm'] = 20
first.windows[0].end_s = first.duration_s
intent.scenario.config['mechanism']['max_prefix_evaluations'] = 5
project = MissionProject(name='excessive-torque')
project.add_item(intent)
planner = MissionPlanner(project)
plan = planner.schedule(intent)
assert plan.status != 'FEASIBLE' and plan.checked_hash is None
assert 'MECHANISM_LIMIT' in plan.diagnostics['external_dynamics']['violation_codes']
print(plan.status, plan.diagnostics['external_dynamics']['violation_codes'])
```

Отказ сохраняется с причиной. Достижение предела поиска не доказывает
невозможность любой другой программы; нужно читать статус и причины проб.

<!-- example: runnable mujoco_external_prefix_scope -->
```python
from mujoco_planner_example import MujocoTwin, example_intent
from mission_planner.domain import ScheduleCandidate

intent = example_intent()
draft = ScheduleCandidate(name='free-prefix', scenario=intent.scenario,
                          goals=intent.goals, actions=[])
forecast = MujocoTwin().forecast_prefix(draft)
assert forecast.success
assert forecast.schedule.status == 'DRAFT'
assert forecast.schedule.checked_hash is None
assert forecast.provenance['scope'] == 'planning_prefix'
assert forecast.telemetry[0]['angle_rad'] == 0.1
assert forecast.telemetry[-1]['angle_rad'] != 0.1
```

Даже без команд момент привода равен нулю, а механическое движение
продолжается. Последний пример показывает именно физический прогноз,
не законченную программу наблюдений.

## Если модели нужны результаты другого расчёта

Например, наземный привод должен сопровождать аппарат по уже рассчитанной
траектории. Такая траектория является дополнительным входом модели. Её не
следует прятать в глобальной переменной блокнота: worker на сервере должен
получить те же данные и сохранить сведения о том, какая версия использована.

Для функционального L3 объявите `runtime_inputs=True`. Сама функция остаётся
одной — `run(schedule, context)`; именованные объекты доступны в
`context.inputs['runtime_inputs']`. Следующий адаптер использует существующую
модель наземного привода и показывает передачу данных, а не новую библиотеку
физики вместо разобранного выше MuJoCo:

```python
from mission_planner.integration import Module
from mission_planner.plugins.twin.antenna.antennaarray import AntennaTwin

def run_with_trajectories(schedule, context):
    twin = AntennaTwin().with_inputs(context.inputs['runtime_inputs'])
    return twin.simulate_nominal(schedule, seed=context.seed)

module = Module('receiving-array', 'L3', run_with_trajectories,
                ('antennaarray',), runtime_inputs=True)
```

Вызов `planner.check(plan, inputs={'spacecraft-track': 'saved-trajectory'})`
передаёт объект `saved-trajectory` из текущего проекта под именем входа
`spacecraft-track`. Для этого антенного случая ключ соответствует цели
действия `receive`; значение — таблица стандартного геометрического формата.
Иной модуль определяет смысл своих входов сам. Пример данных и полного запуска —
[сопровождение аппарата](../../tutorials/antenna/41_spacecraft_tracking.py).

После успешной проверки `planner.simulate(checked)` использует закреплённые
ссылки автоматически. Если объект изменился, возникает
`RUNTIME_INPUT_RECHECK_REQUIRED`. Без объявления поддержки дополнительные
данные не игнорируются: вызов отклоняется. Входы передаются копиями, проверяется
их неизменность; сведения сохраняются в результате. Передавать Python-функцию
или путь импорта в JSON вместо данных нельзя.

Для классового L3 ту же возможность объявляет `spec.capabilities['runtime_inputs']`.
Метод `with_inputs(objects)` возвращает отдельную привязку того же движка,
не меняя экземпляр реестра. Объекты уже материализованы; модель проверяет
поддерживаемые форматы и не изменяет предоставленные входы. Это расширяет
обычные `check` и `simulate`, не создавая отдельную командную систему.

Исходники общего API: [связь выбранных L2/L3](../../src/mission_planner/app/scheduling.py),
[интерфейсы динамического адаптера](../../src/mission_planner/ports/dynamics.py),
[проверка ответа L3](../../src/mission_planner/domain/dynamics.py).
[Подключение модулей](../architecture/EXTENSIONS.md) · [Python-примеры](../TUTORIALS.md).
