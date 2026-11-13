# Солнечный мониторинг и доставка событий

## Постановка

Основной аппарат и дополнительный модуль наблюдают Солнце в одном опыте.
У каждого собственные прибор, ресурсное состояние и поток данных; общие
станции и получатель задаются явно. Результат — обнаруженные события,
пропуски, ложные тревоги и время появления пригодной информации у получателя.

## Фрагмент блокнота: обработка измерений

<!-- example: runnable scaffold_solar_analysis -->
```python
from runpy import run_path
from mission_planner.domain import MissionProject
from mission_planner.plugins.science.spacecraft.solar_events import SolarEventScienceEngine

project = MissionProject(name='solar-monitoring-study')
dataset = run_path('tutorials/spacecraft/16_solar_event_example.py')['make_dataset']()
project.add_item(dataset)
science = SolarEventScienceEngine().infer(dataset)
assert science.metrics
```

Это обработка явно заданного синтетического журнала. Она не моделирует
движение двух бортов и не является характеристикой реального прибора.
Для физического опыта сначала требуются отдельные `ExperimentIntent` с
полными входами аппаратов и моделей измерений.

## Сборка двух бортов

`solar_monitor_study(main, oaim, study_id=..., shared_resources=...,
shared_bindings=..., assumptions=...)` собирает такой опыт. На каждом борту
должны быть свои параметры и `instrument_id`; профиль выбирает
`solar_observation` и `solar_events`. Затем применяется
`planner.run_task(study, task='evaluate_asset_study')`.

Шаблон проекта включает оба входа, паспорт детектора, каталог событий,
расписания, общие контакты downlink, исполнение и результаты обоих приборов.
Объединение доставки выполняется отдельно и не превращает копии одного
продукта в независимые измерения. Правила общих станций показаны в
[заготовке группировки](constellation.md).

## Границы

Готовый малый пример детектора не заменяет полную миссионную программу.
Вводы реальных приборов, каталог событий, режимы наблюдения и связь должны
иметь свои источники и область подтверждения. При неизвестном потоке событий
нельзя вывести полноту обнаружения из доли занятого времени.

[Солнечный L4](../../L4_science/spacecraft/solar.md) ·
[Доставка и возраст данных](../../L4_science/data_transport/delivery.md) ·
[Сборка исследования](../../../src/mission_planner/scenarios/spacecraft/solar_monitor.py)
· [Каталог заготовок](README.md).
