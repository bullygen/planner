# Обучение графового Transformer

## Постановка

Модель обучается предлагать программы и оценивать варианты, сохраняя внешние
проверки ограничений и физики. Исследовательский результат — измеренные
качество, переносимость и вычислительная стоимость на независимых задачах.
Уменьшение функции потерь само по себе не подтверждает такой результат.

## Подготовка в блокноте

<!-- example: runnable scaffold_transformer_configuration -->
```python
from mission_planner.domain import MissionProject
from mission_planner.scenarios.training import demo_intent, smoke_training_configuration

project = MissionProject(name='graph-transformer-study')
generator = demo_intent(seed=42)
generator.config['simulation']['workers'] = 1
generator.config['science']['workers'] = 1
project.add_item(generator)
training_configuration = smoke_training_configuration(seed=42)
training_configuration['cpu_threads'] = 1
assert set(generator.config['generation']['families'][0]) >= {'family_id', 'split', 'instances'}
```

Этот блок создаёт настройки и не обучает сеть. После проверки бюджета
используются `planner.dataset(generator)` и
`planner.train(dataset, configuration=training_configuration)`.
Малый штатный набор служит проверке API; одного семейства test недостаточно
для требуемой приёмки исследовательской модели.

## Состав проекта для оператора

- Семейства train/validation/test/OOD и закреплённые физические входы.
- Учитель, варианты программ, квоты L3/L4 и происхождение каждой метки.
- Архитектура, функции потерь, вычислительные бюджеты и сохранённые эпохи.
- Независимое сравнение ролей L1/L2, запись модели и явный допуск.
- Исследование новых ограничений и параметров аппарата без смешения выборок.

Встроенная архитектура и её API существуют; исследовательское обучение
и аппаратная приёмка GPU не подтверждаются подготовкой этой конфигурации.
Шаблон проекта должен сохранять настройки сравнения вместе с данными и весами.

[Подготовка данных](../../L5_training/DATA.md) · [Обучение](../../L5_training/MODELS.md)
· [Сравнение и допуск](../../L5_training/EVALUATION.md) · [Каталог заготовок](README.md).
