# Внешняя модель L5 и обучение через Gym

В [примере с антенной сетью](../../../tutorials/antenna/15_external_ppo.py) модель выбирает экспозицию скана. APS строит расписание и проверяет выполнимость. Зарегистрируйте в одном модуле две функции.

1. В `train(intent, context)` обучите модель, сохраните состояние и верните `context.model(...)`.
2. В `predict(intent, context)` загрузите веса из `context.files` и преобразуйте прогноз в задачу или расписание.

<!-- example: fragment plugin -->
```python
from planner.integration import Module, plugin

# train и predict уже определены выше, например в предыдущей ячейке.
module = Module('my_policy', 'L5', train, ('antennaarray',), predict=predict)
application_plugin = plugin(module)
```

## Подготовьте данные и среду

Для обеих функций задайте в `metadata` общие признаки, единицы, порядок входов, нормировки и смысл выхода. В примере 1 выбирает вторую длительность из `durations_s`.

Выберите совместимые алгоритм и модель. В `train` передайте алгоритму данные, поток эпизодов или среду Gym. Используйте класс политики библиотеки или его адаптер. Модуль может объединять несколько пакетов без отдельной регистрации среды, сети и награды.

Для Gym задайте начальное состояние, наблюдения, действия и условия завершения.

1. Примените действие к копии `ExperimentIntent`.
2. Вызовите `context.evaluate(candidate)` для получения `PlanEvaluation` от L2–L4. Готовой среде передайте функцию `context.evaluate`.
3. Рассчитайте награду с заданными единицами, масштабом, весами критериев и штрафом за недопустимое решение.
4. Верните наблюдение и награду. Задайте `terminated` при завершении задачи, `truncated` при достижении предела среды.
5. В цикле и при долгих операциях вызывайте `context.check()`. Передавайте исключения отмены и исчерпания бюджета вызывающему коду.

Выберите в профиле [модель движения L3](../L3_simulator/external.md) и при необходимости [научный модуль L4](../L4_science/external.md). Отмечайте пропущенные измерения как неизвестные. Храните физические величины отдельно от награды и показателей обучения, включая функцию потерь.

## Сохраните состояние

| Поле или метод `context` | Назначение |
|---|---|
| `source`, `scenario`, `seed`, `parameters` | Исходная задача, условия опыта, начальное значение генератора и проверенные настройки |
| `operation` | Текущая операция `train` или `predict` |
| `directory` | Рабочий каталог. APS удалит его после вызова |
| `training_data` | Копия обучающего набора `DataProduct`, если вы передали его в `train` |
| `initial_files`, `initial_metadata` | Файлы и описание исходной модели для переноса весов |
| `files`, `metadata`, `steps` | Рабочие копии файлов, описание и число шагов при загрузке сохранения. При новом обучении `files` пуст |
| `checkpoint(files, metadata=..., steps=...)` | Сохранить промежуточный результат и получить `TrainingRun` в состоянии `PARTIAL` |
| `model(files, metadata=..., steps=...)` | Завершить обучение и получить `TrainingRun` в состоянии `COMPLETE` |

Сохраните файлы библиотеки в `context.directory`. Передайте пути как `{'state.pt': path}`. Имена сохраняются при загрузке. Для продолжения укажите шаг и при необходимости сохраните оптимизатор, память среды и генераторы случайных чисел.

В `metadata` опишите архитектуру, признаки и восстановление словарём JSON с конечными числами. Большой журнал храните отдельно. Укажите, что считает `steps`, например эпизоды или обновления весов. Счётчик `TrainingRun.metrics['steps']` принимает целые неотрицательные значения и не убывает.

## Запустите обучение и проверьте предложение

Задайте `ProjectStore`, `run_directory` и параметры `settings`. Для модуля из ячейки блокнота передайте `plugins=notebook_plugins(module)` в `MissionPlanner`.

<!-- example: fragment propose -->
```python
module.use(intent, **settings)
model = planner.train(intent)
result = planner.propose(intent, model_entry=model, sandbox=True)
```

В `train` можно задать имя `module`. Настройки `parameters` заменяют одноимённые значения задачи. Для переноса весов укажите `initial_model` того же модуля, для своих данных — `training_data`. Принимаются объекты, включая результаты операций MSB, или их имена в проекте. См. [пример S07](../experiment/scenarios/decision_model.md).

Передайте в `model_entry` завершённый `TrainingRun` или его имя. Обязательно задайте `sandbox=True`. Перед загрузкой весов вашей библиотекой APS проверит реализацию, задачу, файлы и рабочие копии весов.

По умолчанию файлы модуля и версии библиотек должны совпадать с обучением. Для однофайлового L5 в `compatible_weight_sources` перечислите SHA-256 исходников с проверенной совместимостью весов. Исключение действует только для прогноза и сравнения завершённых моделей при совпадении имён функций и версий зависимостей. Для `resume` и `initial_model` нужна исходная реализация.

| Результат `predict` | Действия APS и результат `propose` |
|---|---|
| `ExperimentIntent` | Проверяет сохранение профиля L2–L4, вызывает `evaluate` и возвращает `PlanEvaluation` |
| Список действий `Action` или `ScheduleCandidate` | Сверяет цели и физические входы, проверяет план средствами L2 и L3 и возвращает `ScheduleCandidate` |

Проверьте внешнюю модель в отдельном опыте до штатного применения. Операции `register_model`, `benchmark`, `promote_model` и конфигурация встроенного Transformer относятся только к встроенной архитектуре.

### Сравните готовые расписания

Для одного сеанса задайте одинаковые цели, модели и `seed`. Передайте проверенное расписание в общую функцию оценки. Она сохранит план, исполнение L3 и доступные результаты L4 в проекте.

<!-- example: fragment evaluation -->
```python
from planner.integration import evaluate_plan

checked = planner.check(proposal)
outcome = evaluate_plan(planner, checked, intent.seed)
print(outcome["execution_summary"]["completed_goals"], outcome["objectives"])
```

Для недопустимого расписания L3 не запускается. При сбое смотрите `error_stage`, `error` и `violations`. Если метрика недоступна, оставьте её неизвестной. Пример [ComparePolicies](../../../external/learning/decision_transformer/aps_decision_transformer.py) использует `verified_model(..., for_prediction=True)` для чтения весов и `publish_json` для записи результатов сравнения.

### Запуск через очередь

Установите [пакет с точкой входа](../architecture/EXTENSIONS.md) на сервере и у обработчика обучения. Перезапустите оба процесса. В редакторе выберите **L5. Обучение**, задайте параметры и сохраните задачу. Поставьте `train` в очередь обучения. Для продолжения укажите `{"resume": true}`. Для проверки вызовите `propose` с `{"model_entry": "имя TrainingRun", "sandbox": true}`. Операции доступны через HTTPS без новых маршрутов, команд MSB и JavaScript.

## Как PPO выбирает экспозицию

Для `example-external-ppo` подайте на вход `train` и `propose` один и тот же `ExperimentIntent` с одним антенным сканом `science_scan`. Готовый вход создаёт функция `external_ppo_example.example_intent(steps=4)` из [установленного пакета](#установите-пример-отдельным-пакетом). В графе соедините этот вход напрямую с обеими операциями. Результат `train` передайте в `model_entry` операции `propose` и включите `sandbox=True`.

Для программ из общего мира действуют два ограничения.

- В [S03](../../../tutorials/scenarios/S03/main.py) вызов `planner.prepare(world)` сохраняет выбранный модуль обучения и его параметры, но создаёт восемь сканов. Учебная политика принимает только один.
- Даже при одном скане длительность наблюдения задаётся в мире. Функция `candidate` этой политики меняет её в копии цели. После `prepare` такая правка приводит к `1393_SYSTEM_GOALS_CHANGED`. Чтобы проверить другую экспозицию в общем мире, измените наблюдение в самом мире и снова вызовите `prepare`.

В [учебном модуле](../../../tutorials/antenna/15_external_ppo.py) один шаг Gym задаёт скан и завершает эпизод. В `durations_s` укажите от двух до восьми длительностей по 20–30 с. По умолчанию доступны 20 и 25 с.

`observation(intent)` нормирует горизонт `H` и запрошенную длительность скана из задачи. Признаки безразмерны.

$$
\mathbf{x}=\left(\frac{H}{600\,\mathrm{s}},\frac{T_{\mathrm{requested}}}{30\,\mathrm{s}}\right).
$$

Функция `candidate` меняет длительность в копии задачи. В `ExposureEnv.step`
вызов `context.evaluate` проверяет геометрию, видимость и движение.
В сумму входят только исполненные действия `science_scan`.

$$
R=\begin{cases}
\displaystyle\frac{\sum_{i\in\mathcal{E}} T_i}{H}, & \text{допустимое исполнение},\\
-1, & \text{недопустимая программа}.
\end{cases}
$$

Безразмерная награда поощряет долгую экспозицию. Штраф −1 задаёт среда. Критерии L1 прежние. Научные данные отключены.

В `make_model` создайте среду и передайте её в [PPO](https://stable-baselines3.readthedocs.io/en/v2.7.1/modules/ppo.html).

<!-- example: fragment ppo -->
```python
model = PPO('MlpPolicy', env, n_steps=4, batch_size=4, n_epochs=1,
    learning_rate=1e-3, policy_kwargs={'net_arch': {'pi': [8], 'vf': [8]}},
    seed=context.seed, device='cpu', verbose=0)
```

Две сети `MlpPolicy` оценивают вероятности действий и ожидаемую награду. В каждой один скрытый слой из восьми элементов. Задайте `steps` от 4 до 64 с шагом 4. По умолчанию 8 шагов.

1. `train` вызывает `learn` на четыре шага среды и одно обновление. Функция обратного вызова проверяет отмену.
2. После каждой пачки `save_model` сохраняет сеть, оптимизатор и состояние генераторов Python, NumPy и PyTorch. Затем `checkpoint` записывает шаг.
3. При продолжении `make_model` читает `state.pt` через `torch.load(..., weights_only=True)` и восстанавливает [параметры](https://stable-baselines3.readthedocs.io/en/v2.7.1/modules/base.html) через `set_parameters`. Незаконченную пачку повторяет. Начальное наблюдение постоянно. Память произвольной среды пример не сохраняет.
4. `predict` вызывает `model.predict(..., deterministic=True)`. Функция `candidate` переводит номер варианта в длительность. APS повторно проверяет задачу.

## Сравните результат с базовым методом

Сравните методы на одинаковых входах с общим `seed` в блокноте или внешнем пакете. Исключите задачи обучения и настройки.

<!-- example: definition external_policy_quality -->
```python
def compare_case(planner, model, intent):
    def exposure(evaluation):
        if not evaluation.feasible or not evaluation.twin.success:
            return None
        return sum(action.duration_s for action in evaluation.twin.executed_actions
                   if action.kind == 'science_scan')

    baseline = planner.evaluate(intent.clone())
    proposed = planner.propose(intent, model_entry=model, sandbox=True)
    base_exposure, model_exposure = exposure(baseline), exposure(proposed)
    return {
        'case': intent.name,
        'baseline_result': baseline.name, 'model_result': proposed.name,
        'baseline_feasible': baseline.feasible, 'model_feasible': proposed.feasible,
        'baseline_exposure_s': base_exposure, 'model_exposure_s': model_exposure,
        'difference_s': None if base_exposure is None or model_exposure is None
                        else model_exposure - base_exposure,
        'unit': 's',
    }
```

Для каждой задачи вызовите `report = compare_case(planner, model, held_out_intent)`. Если модель выдаёт расписание, сначала вызовите `planner.simulate` для проверенного плана. Сохраните ответы и отказы. Имена результатов указывают на план и исполнение.

Для каждого метода подсчитайте допустимые и недопустимые результаты. Сравните пары известных экспозиций.

$$
\Delta T_i=T_{i,\mathrm{model}}-T_{i,\mathrm{baseline}}.
$$

Положительная разность означает прирост исполненной экспозиции. Пропуски оставьте `None`. Для другой величины замените `exposure` и укажите единицу. Ошибку ПВЗ, качество изображения и устойчивость к отказам проверяйте в отдельных опытах с нужными измерениями.

## Установите пример отдельным пакетом

Скопируйте учебный файл в `src/external_ppo_example/__init__.py` нового проекта.
Создайте в корне проекта файл `pyproject.toml`.

```toml
[build-system]
requires = ["setuptools"]
build-backend = "setuptools.build_meta"

[project]
name = "example-external-ppo"
version = "0.1.0"
dependencies = ["asc-mission-planner>=0.1.1,<0.2", "stable-baselines3==2.7.1", "gymnasium==1.2.2"]

[project.entry-points."planner.plugins"]
external_ppo_example = "external_ppo_example:application_plugin"

[tool.setuptools.packages.find]
where = ["src"]
```

Установите пакет в среду расчёта. APS найдёт модуль через точку входа.
Не добавляйте установленный модуль повторно через `notebook_plugins`.

## Выполните расчёт из блокнота

Пример использует установленный пакет. Чтобы продолжить исследование после выхода,
замените временный каталог постоянным и открывайте тот же проект.

<!-- example: runnable external_ppo_train_and_apply -->
```python
from pathlib import Path
from tempfile import TemporaryDirectory
from external_ppo_example import example_intent
from planner import MissionPlanner
from planner.plugins.training.core.storage import by_role, read_json
from planner.storage.local_project_store import ProjectStore

with TemporaryDirectory() as temporary:
    root = Path(temporary)
    store = ProjectStore(root / 'data')
    project = store.create('ppo-example')
    intent = example_intent(steps=4)
    project.add_item(intent)
    planner = MissionPlanner(project, artifact_store=store, run_directory=root / 'run')
    model = planner.train(intent)
    store.save(project.name, project)
    assert model.state == 'COMPLETE' and model.metrics['steps'] == 4
    contract = read_json(planner, by_role(model, 'external-contract'))
    rewards = contract['metadata']['rewards']
    assert len(rewards) == 4
    assert set(rewards) <= {20. / intent.scenario.horizon_s, 25. / intent.scenario.horizon_s}
    result = planner.propose(intent, model_entry=model, sandbox=True)
    assert result.feasible and result.science is None
    print(result.objectives)
    # Завершённое сохранение читается без повторного обучения.
    assert planner.train(intent, resume=True).to_dict() == model.to_dict()
```

## Продолжите обучение после остановки

`ProjectStore` хранит неизменяемые файлы. Ссылки на состояние, задачу и описание модели находятся в `TrainingRun.artifacts`. APS записывает модуль, реализацию, зависимости, параметры, `seed`, число шагов и `metadata`. В каталоге проекта `external-training` хранится JSON последнего шага со ссылками на данные.

Дождитесь окончания записи и вызовите `planner.train(intent, resume=True)` в том же проекте с прежними реализацией, параметрами, данными и начальной моделью. Рабочий каталог можно сменить.

- До первого сохранения начните заново.
- Для промежуточного шага APS проверит файлы и передаст копии в `train`.
- Для завершённого обучения APS проверит сохранение и вернёт готовую модель.

| Код отказа | Что проверить |
| --- | --- |
| `1106_RUN_CONTEXT_REQUIRED` | Переданы ли `ProjectStore` и `run_directory` |
| `0728_MODULE_PARAMETERS_INVALID` | Соответствуют ли настройки схеме `Module.parameters` |
| `0435_EXTERNAL_CHECKPOINT_MISSING` | Есть ли сохранение именно для этих входов |
| `0439_EXTERNAL_MODEL_INCOMPATIBLE` | Совпадают ли установленный модуль и его реализация |
| `0437_EXTERNAL_MODEL_CORRUPTED` | Соответствуют ли файлы и исходная задача сохранённому контракту |
| `0449_EXTERNAL_TRAINING_BUSY` | Не запущен ли уже тот же расчёт |
| `0444_EXTERNAL_MODEL_SANDBOX_REQUIRED` | Указано ли экспериментальное применение `sandbox=True` |

См. [реализацию L5](../../../src/planner/plugins/training/core/external.py),
[правила подключения модулей](../architecture/EXTENSIONS.md) и [примеры](../TUTORIALS.md).
