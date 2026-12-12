# Внешняя модель L5 и обучение через Gym

В [примере с антенной сетью](../../../tutorials/antenna/15_external_ppo.py)
модель выбирает экспозицию одного скана. APS строит расписание и проверяет,
может ли антенна выполнить скан. Для подключения своей библиотеки определите
две функции и зарегистрируйте их в одном модуле.

1. В `train(intent, context)` обучите модель. Сохраните её состояние и верните результат `context.model(...)`.
2. В `predict(intent, context)` загрузите веса из `context.files`. Получите ответ модели и преобразуйте его в задачу или расписание.

```python
from planner.integration import Module, plugin

# train и predict уже определены выше, например в предыдущей ячейке.
module = Module('my_policy', 'L5', train, ('antennaarray',), predict=predict)
application_plugin = plugin(module)
```

## Подготовьте данные и среду

Используйте одинаковые признаки, единицы, порядок входов и нормировки в обеих функциях.
Опишите их в `metadata`. Укажите смысл выхода модели. Например, в учебном модуле
значение 1 выбирает вторую длительность из `durations_s`.

Выберите совместимые модель и алгоритм. В `train` передайте алгоритму набор данных,
поток эпизодов или среду Gym. Если библиотека требует свой класс политики, используйте
этот класс или её адаптер. Модуль может использовать несколько пакетов.
Регистрировать среду, сеть и функцию награды по отдельности не требуется.

Для среды Gym задайте начальное состояние, наблюдения, действия и условия завершения.

1. Примените действие к копии `ExperimentIntent`. Сохраните исходные данные.
2. Передайте копию в `context.evaluate(candidate)`. Вы получите `PlanEvaluation` от выбранных L2–L4.
   В готовой среде передайте `context.evaluate` как функцию оценки.
3. Рассчитайте награду по результату. Задайте единицы, масштаб, веса критериев и штраф за недопустимое решение.
4. Верните наблюдение и награду. Задайте `terminated` при завершении задачи и `truncated` при достижении ограничения среды.
5. Вызывайте `context.check()` в цикле и при длительных операциях. При отмене или исчерпании бюджета передайте исключение вызывающему коду.

Для другой модели движения подключите [модуль L3](../L3_simulator/external.md)
и выберите его в профиле. Для научных показателей включите [модуль L4](../L4_science/external.md).
Отмечайте пропущенные измерения как неизвестные. Храните физические величины отдельно
от награды и показателей обучения, например значения функции потерь.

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

Запишите файлы данных в `context.directory` средствами своей библиотеки.
Передайте пути в виде `{'state.pt': path}`. При загрузке имена сохраняются.
Для продолжения могут потребоваться состояние оптимизатора, память среды и генераторы случайных чисел.
Укажите, с какого шага можно продолжить обучение.

Передайте в `metadata` словарь JSON с конечными числами. Опишите архитектуру,
признаки и способ восстановления. Для большого журнала добавьте отдельный файл.
Укажите, что считает `steps`, например эпизоды или обновления весов.
Используйте целые числа от нуля. Счётчик `TrainingRun.metrics['steps']` может только расти или оставаться прежним.

## Запустите обучение и проверьте предложение

В блокноте передайте `plugins=notebook_plugins(module)` в `MissionPlanner`,
если определили модуль в ячейке. Задайте `ProjectStore` и `run_directory`.
В `settings` укажите параметры модуля.

```python
module.use(intent, **settings)
model = planner.train(intent)
result = planner.propose(intent, model_entry=model, sandbox=True)
```

В `train` можно указать `module` по имени. Значения `parameters` имеют приоритет
над настройками задачи. Для переноса весов передайте `initial_model` того же
модуля. Для обучения на своих данных укажите `training_data`. Можно передать
сами объекты, в том числе из предыдущих операций MSB, или их имена в проекте.
См. [пример S07](../experiment/scenarios/decision_model.md).

Передайте в `model_entry` завершённый `TrainingRun` или его имя. Для внешней модели
обязателен `sandbox=True`. APS проверяет реализацию модуля, задачу и файлы модели.
Перед вызовом загрузчика APS проверяет рабочие копии весов. Файлы читает ваша библиотека.

По умолчанию файлы модуля и версии библиотек должны совпадать с теми, которые использовали для обучения. Для однофайлового модуля L5 разработчик может перечислить в `compatible_weight_sources` контрольные суммы SHA-256 исходных файлов, для которых проверил совместимость весов. Это разрешает только прогноз и сравнение завершённых моделей. Имена функций и версии зависимостей должны совпадать. Для `resume` и `initial_model` требуется исходная реализация.

| Результат `predict` | Действия APS и результат `propose` |
|---|---|
| `ExperimentIntent` | Проверяет сохранение профиля L2–L4, вызывает `evaluate` и возвращает `PlanEvaluation` |
| Список действий `Action` или `ScheduleCandidate` | Сверяет цели и физические входы, проверяет план средствами L2 и L3 и возвращает `ScheduleCandidate` |

Проверьте допустимость результата. Завершение обучения само по себе не даёт допуска к штатному применению.
Проверяйте внешнюю модель в отдельном опыте. Операции `register_model`, `benchmark` и `promote_model`
и конфигурация встроенного Transformer предназначены для встроенной архитектуры.

### Сравните готовые расписания

Для одного сеанса задайте одинаковые цели, модели и `seed`. Передайте проверенное расписание в общую функцию оценки. Она сохранит план, исполнение L3 и доступные результаты L4 в проекте.

```python
from planner.integration import evaluate_plan

checked = planner.check(proposal)
outcome = evaluate_plan(planner, checked, intent.seed)
print(outcome["execution_summary"]["completed_goals"], outcome["objectives"])
```

Для недопустимого расписания L3 не запускается. При сбое смотрите `error_stage`, `error` и `violations`. Если метрика недоступна, оставьте её неизвестной. Пример [ComparePolicies](../../../external/learning/decision_transformer/aps_decision_transformer.py) использует `verified_model(..., for_prediction=True)` для чтения весов и `publish_json` для записи результатов сравнения.

### Запуск через очередь

Установите [пакет с точкой входа](../architecture/EXTENSIONS.md) в средах сервера
и обработчика обучения. Перезапустите оба процесса. В редакторе выберите **L5. Обучение**,
задайте параметры и сохраните задачу. Отправьте `train` в очередь обучения.
Для продолжения передайте `{"resume": true}`. Для проверки предложения используйте
`propose` с параметрами `{"model_entry": "имя TrainingRun", "sandbox": true}`.
Стандартные операции доступны через HTTPS. Дополнительные маршруты, команды MSB и JavaScript не требуются.

## Как PPO выбирает экспозицию

В [учебном модуле](../../../tutorials/antenna/15_external_ppo.py) один шаг Gym
задаёт программу одного скана и завершает эпизод. Укажите в `durations_s`
от двух до восьми длительностей в диапазоне 20–30 с. По умолчанию доступны 20 и 25 с.

Функция `observation(intent)` возвращает безразмерные признаки.
Горизонт `H` и запрошенную длительность скана она читает из задачи.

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

Награда безразмерна. Штраф −1 задан в среде. Награда поощряет длительную экспозицию.
Критерии L1 остаются прежними. Научные данные в примере отключены.

В `make_model` создайте среду и передайте её в [PPO](https://stable-baselines3.readthedocs.io/en/v2.7.1/modules/ppo.html).

```python
model = PPO('MlpPolicy', env, n_steps=4, batch_size=4, n_epochs=1,
    learning_rate=1e-3, policy_kwargs={'net_arch': {'pi': [8], 'vf': [8]}},
    seed=context.seed, device='cpu', verbose=0)
```

Две сети `MlpPolicy` оценивают вероятности действий и ожидаемую награду.
В каждой сети один скрытый слой из восьми элементов. Задайте `steps` от 4 до 64
с шагом 4. По умолчанию модель выполняет восемь шагов.

1. `train` вызывает `learn` для четырёх шагов среды и одного обновления. Во время расчёта функция обратного вызова проверяет отмену.
2. После каждой пачки `save_model` записывает параметры сети, оптимизатор и состояние генераторов Python, NumPy и PyTorch. Затем `checkpoint` сохраняет шаг.
3. При продолжении `make_model` читает `state.pt` через `torch.load(..., weights_only=True)` и восстанавливает [параметры](https://stable-baselines3.readthedocs.io/en/v2.7.1/modules/base.html) через `set_parameters`. Незаконченную пачку алгоритм повторяет. Начальное наблюдение здесь постоянно. Пример не сохраняет память произвольной среды.
4. При применении `predict` вызывает `model.predict(..., deterministic=True)`. Функция `candidate` переводит номер варианта в длительность. APS повторно проверяет задачу.

## Сравните результат с базовым методом

Отберите задачи, которые не использовали для обучения и настройки.
Сравните оба метода на одинаковых входах с одинаковым `seed`.
Функцию ниже можно использовать в блокноте или во внешнем пакете.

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

Для каждой контрольной задачи выполните `report = compare_case(planner, model, held_out_intent)`.
Сохраните все ответы, включая отказы. По именам результатов можно найти расписание и исполнение.
Если модель возвращает готовое расписание, сначала вызовите `planner.simulate` для проверенного плана.

Подсчитайте допустимые и недопустимые результаты каждого метода.
Сравните экспозиции только для пар с двумя известными значениями.

$$
\Delta T_i=T_{i,\mathrm{model}}-T_{i,\mathrm{baseline}}.
$$

Положительная разность означает, что модель увеличила исполненную экспозицию.
Оставьте `None` для пропущенных данных. Для другой величины замените `exposure`
и укажите единицу. Для оценки ошибки ПВЗ, качества изображения или устойчивости к отказам
нужен отдельный контрольный опыт с соответствующими измерениями.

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

`ProjectStore` сохраняет неизменяемые файлы. Ссылки на состояние, задачу
и описание модели находятся в `TrainingRun.artifacts`. APS записывает модуль,
его реализацию и зависимости, параметры, `seed`, число шагов и `metadata`.

Вызовите `planner.train(intent, resume=True)` с прежними параметрами, набором данных
и начальной моделью. Используйте тот же проект и ту же реализацию модуля.
Рабочий каталог может измениться. Запись последнего шага хранится в `external-training`
в каталоге проекта. Она содержит JSON со ссылками на данные.

- До первого сохранения начните обучение заново.
- Если сохранён промежуточный шаг, APS проверит файлы и передаст копии в `train`.
- Если обучение завершено, APS проверит сохранение и вернёт готовую модель без повторного обучения.
- Дождитесь окончания записи перед повторным запуском той же задачи.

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
