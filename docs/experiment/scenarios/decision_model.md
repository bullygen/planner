# Адаптация внешней decision model

## Постановка и граница реализации

Эта задача сравнивает иную архитектуру принятия решений с базовыми
планировщиками: обучение с нуля, адаптацию и применение подходящих внешних
весов, если они доступны с проверенным происхождением и лицензией.
Произвольные языковые веса не считаются готовой политикой физических действий.

Общий интерфейс внешнего L5 существует. Готовая адаптация Decision Transformer
для требуемых задач в текущем коде отсутствует. Учебный PPO показывает способ
подключения API, но не заменяет это исследовательское направление.

## Заготовка подключения в блокноте

<!-- example: runnable scaffold_decision_model_connection -->
```python
from pathlib import Path
from mission_planner.integration import notebook_plugins
from mission_planner.app.manipulator import MissionPlanner

def prepare_decision_model(module, intent, store, run_directory, project_id):
    if module.level != 'L5':
        raise ValueError('Требуется внешний Module уровня L5')
    project = store.create(project_id)
    source = intent.clone()
    source.scenario.config['training_module'] = module.name
    project.add_item(source)
    store.save(project.name, project)
    planner = MissionPlanner(project, artifact_store=store, run_directory=Path(run_directory),
                             plugins=notebook_plugins(module))
    return planner, source
```

Аргумент `module` должен быть настоящей реализацией внешней модели с
`train`/`predict`, её сохранением и загрузкой. Функция выше связывает уже
подготовленный модуль с приложением, а не создаёт отсутствующую архитектуру.

## Состав проекта для оператора

- Семейства задач и формат траекторий, наблюдений, действий и целей обучения.
- Источник архитектуры и весов, лицензия, нормировки и область применения.
- Настройки обучения с нуля и адаптации, контрольные задачи и базовые методы.
- Реальные L2/L3/L4-проверки предложений, стоимость и отрицательные результаты.
- Разделение исследовательского вопроса этой задачи и встроенного Transformer.

Порядок применения внешнего API и ограничения допуска описаны в
[инструкции L5](../../L5_training/external.md). Исследовательская проверка требует
самой модели и независимого эксперимента; одной регистрации `Module` недостаточно.

[Встроенная модель для сравнения](graph_transformer.md) · [Каталог заготовок](README.md).
