# РСДБ космос–Земля

## Постановка

Один космический радиотелескоп наблюдает источник совместно с наземными
станциями. План учитывает ориентацию, калибровки, питание, накопители и
передачу данных. Научный результат требует полной модели задержек,
измеренных баз и явно заданной модели приёмников и шума.

## Подготовка в блокноте

<!-- example: runnable scaffold_space_ground_input -->
```python
from mission_planner.domain import MissionProject
from mission_planner.scenarios.svlbi import demo_intent

project = MissionProject(name='space-ground-study')
intent = demo_intent(seed=42, scan_count=1)
intent.name = 'observing-program'
project.add_item(intent)
assert intent.scenario.scenario == 'svlbi'
assert not intent.scenario.profile.science  # Пока только программа и физическое исполнение.
```

Это короткий синтетический вход, не готовый многосуточный сеанс.
Для научной ветви существует отдельная фабрика с полным ARIADNA:

```python
from runpy import run_path

make_science_intent = run_path('tutorials/scenarios/11_svlbi_image_example.py')['make_intent']
# Передайте настоящий местный файл JPL и, при необходимости, собственный EOP.
science_intent = make_science_intent(ephemeris_path, eop_path)
```

После сохранения проекта `planner.evaluate(intent)` строит и проверяет
программу. Для `science_intent` тот же вызов дополнительно запускает выбранный
L4. Без полной ARIADNA научная ветвь не выдаёт задержки или их замену.

## Состав проекта для оператора

- Каталог источников и калибраторов, орбита и паспорт аппарата.
- Наземные участники наблюдений и отдельные условия downlink.
- Полосы, приёмники, правила калибровки и параметры записи.
- Переменные L1, расписание L2, исполнение SOAP, видности и восстановленное
  изображение при включённой научной части.
- Сохранённые допущения, нарушения и сравнение на контрольных изображениях.

Короткая цепочка существует. Полные сеансы, перестановки калибраторов и
исследовательская приёмка не удостоверяются одним учебным входом.

[Параметры поиска](../../L1_optimizer/spacecraft/interferometry.md) ·
[Построение программы](../../L2_scheduler/spacecraft/observations.md) ·
[Измерения и изображение](../../L4_science/spacecraft/interferometry.md) ·
[Каталог заготовок](README.md).
