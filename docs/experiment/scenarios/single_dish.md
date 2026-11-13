# Одиночный космический телескоп

## Постановка

Аппарат выполняет собственную программу наблюдений: наведение, экспозиции,
обзоры, калибровки и передачу накопленного материала. Требуются физические
ресурсы и измеримая научная чувствительность, а не только число выполненных целей.

## Подготовка в блокноте

<!-- example: runnable scaffold_single_dish_input -->
```python
from runpy import run_path
from mission_planner.domain import MissionProject

project = MissionProject(name='single-dish-study')
intent = run_path('tutorials/spacecraft/15_radiometer_example.py')['make_intent'](seed=42)
intent.name = 'radiometric-program'
project.add_item(intent)
assert intent.scenario.profile.science == 'radiometer_gls'
```

Фабрика явно включает учебную радиометрию и короткую экспозицию. После
настройки входов SOAP и сохранения проекта используется `planner.evaluate(intent)`.
Проверка только расписания возможна после отключения обоих полей
`profile.observation` и `profile.science` в новой версии задачи.

## Состав проекта для оператора

### Явный прибор и программа в общем составе

Если нужно отдельно указать приёмник и его носитель, используйте
[пример общей программы аппарата](../../../tutorials/spacecraft/12_system_instrument.py).
Он создаёт подготовленный физический вход, явно объявляет прибор и размещение,
а затем задаёт новое наблюдение через `compose_experiment`. Прибор получает
ориентацию своего аппарата; независимое состояние корпуса не дублируется.

<!-- example: runnable scaffold_mounted_spacecraft_input -->
```python
from runpy import run_path

planner, system = run_path('tutorials/spacecraft/12_system_instrument.py')['make_experiment']()
bound = planner.run_task(system, task='bind_experiment_system')
program = planner.run_task(bound, task='compile_experiment_system')
goal, = program.goals.get_items()
assert goal.name == 'record-signal' and goal.duration_s == 2.
assert goal.parameters['soap']['kind'] == 'stop'
```

Этот блок только подготавливает программу. При наличии установленной SOAP
выполнение включается отдельным вызовом:

```python
result = planner.evaluate(program, repair_limit=0)
assert result.feasible and result.twin.success
print(result.twin.final_state['resources']['storage_used_bytes'])
```

Учебный поток имеет частоту 1000 Hz, два бита на отсчёт и один вещественный
канал. При двухсекундном подтверждённом наблюдении и отсутствии передачи
в первую группу накопителей записывается 500 byte. Это расчёт объёма потока;
он не создаёт научный спектр и не оценивает чувствительность радиометра.
Прежняя трёхсекундная цель исходного входа заменяется новой программой.

Размещение фиксировано в опорной точке аппарата. Смещённые центры, downlink
на физически моделируемую станцию и отдельные калибровочные действия этим
примером не задаются. В форме общего состава можно выбрать сохранённый вход,
его корпус и прибор; полная форма параметров КА с нуля этим не заменяется.

### Полная наблюдательная постановка

- Каталог и выбранные наблюдения, окна, режимы и требуемые экспозиции.
- Геометрия и ресурсы аппарата, условия наведения, накопители и радиолинии.
- Паспорт приёмника: полоса, чувствительность, шум и ограничения калибровки.
- Программа, телеметрия, полученные измерения, оценки и ковариация результата.
- Серия вариантов ресурсов и режимов с сохранением недопустимых программ.

Учебная радиометрия не описывает автоматически любой прибор и не подтверждает
миссионную программу. Реальные параметры и модель неопределённости задаются
по паспортам выбранного инструмента.

[Цели и режимы](../../L2_scheduler/spacecraft/observations.md) ·
[Радиометрия](../../L4_science/spacecraft/radiometry.md) · [Каталог заготовок](README.md).
