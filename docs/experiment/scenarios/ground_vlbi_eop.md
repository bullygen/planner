# Наземная РСДБ и параметры вращения Земли

## Постановка

Наземная сеть наблюдает источники по общему расписанию. Координаты станций
меняются в инерциальной системе вследствие вращения Земли. Научная ветвь
получает задержки полной ARIADNA и оценивает ПВЗ с явными часовыми,
атмосферными и измерительными ошибками.

## Подготовка в блокноте

<!-- example: runnable scaffold_ground_vlbi_input -->
```python
from mission_planner.domain import MissionProject
from mission_planner.scenarios.antenna.antennaarray import demo_intent

project = MissionProject(name='ground-vlbi-study')
intent = demo_intent(seed=42, scan_count=1)
intent.name = 'network-program'
project.add_item(intent)
assert not intent.scenario.profile.science
```

Этот вход подходит для освоения расписания и движения антенн. Для ПВЗ
подготовьте научную задачу через существующую фабрику:

```python
from runpy import run_path

make_eop_intent = run_path('tutorials/astrometry/eop_example.py')['make_intent']
science_intent = make_eop_intent(ephemeris_path, eop_path, seed=42)
```

Здесь пути должны указывать на настоящие JPL/EOP. Затем применяется
`planner.evaluate(science_intent)`. Следует раздельно читать ранг данных,
вклад априорных ограничений и итоговую ковариацию; сильный prior сам по себе
не означает информационно хорошее расписание.

## Состав проекта для оператора

- Сеть и каталоги, геодезические координаты и скорости станций.
- Окна, движение приводов, отказы, выбор состава сети и длительностей.
- Полная ARIADNA, ошибки часов/атмосферы, параметры ПВЗ и явные priors.
- Расписание, реальные задержки модели, определимость и оценки параметров.
- Независимые серии и сравнение вариантов сети при фиксированном бюджете.

[Выбор сети](../../L1/antenna/network.md) · [Расписание](../../L2/antenna/network.md)
· [ПВЗ](../../L4/astrometry/eop.md) · [Каталог заготовок](README.md).
