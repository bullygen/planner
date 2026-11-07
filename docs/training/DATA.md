# Подготовка обучающих данных

Учебный пример должен отвечать на два разных вопроса: какое действие
предложил планировщик и что произошло при его исполнении. Первое можно
получить из расписания; второе требует цифрового двойника. Научный результат
требует ещё и модели измерений с обработкой. Эти источники нельзя смешивать:
расписание без пересечений само по себе не доказывает, что антенна успела
навестись или аппарат сохранил допустимую температуру.

Эта глава описывает набор для встроенного графового Transformer. Внешний
L5 может иметь собственный формат данных и среду; его подключение описано
[отдельно](external.md). Встроенный маршрут сохраняет исходную физическую
задачу один раз, а решения, исполнения и учебные последовательности связывает
с ней ссылками. Большие массивы находятся в хранилище проекта.

## Какие объекты проходят между операциями

| Объект | Содержание и назначение |
| --- | --- |
| `ScenarioGeneratorConfig` | Семейства входных задач, разделение выборок и параметры стадий |
| `TrainingInstances` | Ссылки на конкретные задачи: цели, физические входы, граф и паспорта моделей |
| `TeacherPlans` | Решения учителя и изменённые варианты; позднее — ссылки на расчёты L3/L4 |
| `DatasetManifest` | Паспорт собранного набора, ссылки на эпизоды, префиксы и пары, нормировки и происхождение меток |

В этой главе **экземпляр задачи** — конкретные исходные условия опыта,
**эпизод** — одна предложенная программа действий с доступными результатами,
**префикс** — часть программы перед очередным выбором. Несколько перезапусков
учителя для одних условий дают несколько эпизодов, но не несколько независимых
физических задач. Это различие влияет и на разделение выборок, и на оценку качества.

## Семейства и независимость выборок

Каждое семейство имеет `family_id`, `split`, число `instances` и `seed`.
Входы задаются либо полным `intent`, либо именем зарегистрированной фабрики
`scenario` с её `options`. Во втором случае неизвестная фабрика не выбирается
автоматически. Изменяемые числовые параметры описываются в `parameters`.

| `split` | Для чего используются данные |
| --- | --- |
| `train` | Подгонка весов и вычисление нормировок |
| `validation` | Выбор модели и проверка поведения при настройке |
| `test` | Независимое сравнение зафиксированной модели |
| `ood_test` | Проверка за пределами обучавшихся условий |

Семейство целиком принадлежит одной выборке. Его перезапуски, возмущения и
префиксы наследуют это назначение. Разделение по отдельным действиям одной
миссии не даёт независимой проверки: сеть уже могла видеть остальные части
той же геометрии и последовательности ресурсов.

`physical_identity(intent)` исключает служебные имена, seed, настройки поиска
L1/L2 и начальное приближение, сохраняя физические условия и L3/L4. Одинаковая
физическая задача в разных выборках вызывает `TRAINING_SPLIT_LEAKAGE`.
Это поиск точных повторов, а не доказательство независимости: близкие орбиты,
почти одинаковые источники или переименованные объекты требуют содержательного
решения о границах семейств.

<!-- example: runnable training_physical_identity -->
```python
from mission_planner.scenarios.antenna.antennaarray import demo_intent
from mission_planner.plugins.training.graph_transformer.data.production import physical_identity

original = demo_intent(scan_count=1)
another_search = original.clone()
another_search.name = 'another-search'
another_search.seed = another_search.scenario.seed = 91
another_search.scenario.config['gds']['iterations'] = 10
assert physical_identity(original) == physical_identity(another_search)

another_instrument = original.clone()
another_instrument.scenario.config['stations'][0]['max_az_speed_deg_s'] = 8.
assert physical_identity(original) != physical_identity(another_instrument)
```

Для полного встроенного обучения нужны четыре непустые выборки;
`require_training_splits(manifest)` проверяет это перед обучением.
Небольшой набор только с `train` можно собрать для изучения формата, как
в примере ниже, но это ещё не полный набор для обучения и приёмки модели.
`training_rows(..., split)` допускает только `train` и `validation`;
передать ему `test` или `ood_test` для обучающей эпохи нельзя.

## Проверка размера и выбор входных параметров

`generation_size(configuration)` проверяет семейства и бюджет, не создавая
графов и не запуская модели. Возвращаются `instance_count`, `family_counts`
и `split_counts`. Общее число задач равно сумме заданных размеров семейств:

$$
N=\sum_{f=1}^{F}N_f,\qquad N\leq N_{\max}.
$$

`max_instances` — явный предел генерации. Он не задаёт число решений учителя
или число физических исполнений: у этих стадий отдельные настройки.

Описание диапазона содержит `target`, `path`, `bounds` и `distribution`.
`target='config'` выбирает существующее число в конфигурации сценария;
`target='options'` выбирает аргумент фабрики и применяется только при работе
через фабрику. Путь состоит из ключей словарей и индексов списков.
`uniform` выбирает вещественное значение, `uniform_integer` — целое с
включёнными обеими границами. Перекрывающиеся пути запрещены.

Это план варьирования проектных входов. Равномерный диапазон допустимых
скоростей антенны не означает, что её физическая ошибка имеет равномерное
распределение. Вероятностную модель ошибок задают отдельно.

<!-- example: runnable training_generation_ranges -->
```python
import numpy as np
from mission_planner.plugins.training.graph_transformer.data.generation import (
    generation_size, draw_parameters, apply_parameters,
)

family = {
    'family_id': 'different-scan-counts', 'split': 'train',
    'instances': 3, 'seed': 7, 'scenario': 'antennaarray',
    'options': {'scan_count': 2},
    'parameters': [{'target': 'options', 'path': ['scan_count'],
                    'bounds': [1, 3], 'distribution': 'uniform_integer'}],
}
assert generation_size({'max_instances': 3, 'families': [family]})['instance_count'] == 3
draws = draw_parameters(family, np.random.default_rng(7))
options = apply_parameters(family['options'], draws, 'options')
assert 1 <= options['scan_count'] <= 3
assert family['options']['scan_count'] == 2
```

`draw_parameters(family, rng)` возвращает конкретные значения вместе с путями
и описанием распределений. `apply_parameters(root, draws, target)` применяет
их к копии входа. Внутренний режим `copy_inputs=False` предназначен для уже
созданного нового экземпляра; он изменяет переданный словарь.

## `generate_training_instances` — сохранить задачи

`planner.generate_training_instances(config)` читает `config.config['generation']`.
Для каждого экземпляра выбирается seed, создаётся задача и формируется её
сохраняемое представление. Оно содержит исходный `intent`, граф,
`input_bindings`, принадлежность семейству, выбранные модели и параметры
варьирования. Физические значения не восстанавливаются по одному имени прибора.

`input_bindings` связывает разделы учебного входа с конкретными полями исходной
задачи. При чтении `read_instance(planner, reference)` проверяет файл и формат;
`restore_intent(instance)` восстанавливает задачу из сохранённых условий.
Текущие настройки фабрики не подставляются вместо сохранённого входа.

Возвращаемый `TrainingInstances` содержит артефакт `instances-index`.
Индекс хранит лёгкие ссылки; полная задача находится в отдельном файле.
Для генерации требуются `ProjectStore` и `run_directory`.

## Учитель, возмущения и квота физических расчётов

`planner.solve_teacher(instances, restarts=..., physical_checks=False)` получает
решения установленного учителя. `restarts` — целое от 2 до 1000. Штатный
адаптер использует GDS, а общий механизм записывает фактическое имя движка,
параметры, seed и область проверки. Другой адаптер не должен обозначать
свой алгоритм как GDS.

При `physical_checks=False` решение имеет только структурную область проверки:
его нельзя считать успешным исполнением L3. Значение `True` запрашивает
физическую проверку в маршруте учителя, но формирование сохраняемых меток
исполнения всё равно относится к отдельной стадии. Завершённые перезапуски
могут читаться из каталога `teacher-checkpoints` того же рабочего расчёта;
ключ учитывает задачу, настройки и версии реализации.

`planner.perturb_plans(teachers, per_plan=..., seed=..., move_slots=...)`
добавляет изменённые варианты и сохраняет исходные решения. Чередуются перенос,
удаление и перестановка действий. Закреплённые действия и прошлое защищены.
Перенос кратен временной сетке:

$$
\Delta t=k\,q,\qquad k\in\{-m,\ldots,m\}.
$$

Здесь `q` — `time_quantum_s`, а `m` — `move_slots`.
`per_plan` задаёт от 0 до 100 вариантов. Недопустимые изменения сохраняются
с нарушениями. Изменённый план не наследует физические метки исходного:
после переноса команды прежняя телеметрия уже не относится к нему.

`planner.select_simulation_batch(teachers, max_rollouts=..., per_instance=...,
sampling_mix=None)` выбирает, какие программы включать в набор и считать
через L3. `max_rollouts` ограничивает общее число выбранных программ,
`per_instance` — квоту для пары «экземпляр задачи — источник решения».
Это не предел всех вложенных вызовов симулятора; вычислительный бюджет
приложения учитывается отдельно.

Без `sampling_mix` все планы сохраняются в наборе. С явной смесью каждому
источнику задаются две квоты — `dataset` и `simulation`, причём вторая не
превышает первую. Неуказанный источник имеет нулевую квоту. Выбор идёт
в порядке индекса до получения физических результатов: успешные исполнения
не получают привилегии задним числом.

## L3 и L4: от программы к полученным меткам

`planner.simulate_training(batch, workers=1, diagnostic_every=0)` читает
только выбранные программы и сохраняет результаты L3. Возвращается новый
`TeacherPlans` со ссылками на исполнение и его сводку.

| Ситуация | Как она представлена |
| --- | --- |
| Программа не прошла структурную проверку | `structural_rejection`, без выдуманного физического исхода |
| Двойник подтвердил исполнение | `simulation_success=True`, реальные конечное состояние и телеметрия |
| Двойник вернул физический отказ | `simulation_success=False` и нарушения |
| Расчёт завершился ошибкой до получения результата | `evaluation_error`; отсутствующие значения остаются неизвестными |

Изменение входов расчётом, несовпадение плана или нарушение происхождения
не скрывается обычной неудачной меткой. При отмене управление возвращается
приложению. `workers` задаёт число параллельных обработчиков этой стадии;
оно не заменяет общий предел CPU/RAM. Для коротких примеров используется один.

`diagnostic_every` управляет запросом сохранения исходных выходов адаптеру:
для положительного значения дополнительно выбираются записи, чей seed делится
на это число. Test/OOD и физические отказы выбираются независимо от него.
Набор сохраняемых исходных файлов определяет адаптер прибора.

`planner.run_science_generator(simulated, enabled=True, workers=1)` читает
сохранённое исполнение L3 и вызывает выбранный L4. Номинальный L3 ради этого
повторно не запускается. При `enabled=False` стадия не добавляет научных меток.
Для задержек необходима полная ARIADNA, а не замена геометрической формулой.

Источники показателей и признаки состояния зависят от предметной области:
[аппарат](spacecraft/features.md), [антенная сеть](antenna/features.md).
Происхождение физических меток сохраняется отдельно от количества затраченных
вычислений. Большое число вызовов модели само по себе не удостоверяет метку.

## `build_dataset` — эпизоды, префиксы и сравнения

`planner.build_dataset(teachers, max_pairs_per_instance=64)` формирует
`DatasetManifest`. Не включённые в набор записи пропускаются, но физические
ошибки не удаляются лишь из-за отрицательного результата.

Для последовательности из нескольких действий сохраняются состояния перед
каждым выбором и перед завершением. `teacher_actions` содержит индексы целей
в `graph['goal_ids']`; последним идёт индекс завершения EOS, равный числу целей.
`valid_action_masks` задаёт разрешения внешнего проверяющего кода, а не самой сети.
`policy_eligible` показывает, какие целевые действия пригодны для обучения
выбору. Недопустимый эпизод может оставаться полезным отрицательным примером,
не становясь образцом для повторения действий.

Маски хранятся упакованными битами. `pack_masks(rows)` принимает поток строк
одинаковой длины, `unpack_masks(value)` восстанавливает точную булеву матрицу.
Дополнительные биты последнего байта не обозначают действия.

<!-- example: runnable training_action_masks -->
```python
from mission_planner.plugins.training.graph_transformer.data.episodes import pack_masks, unpack_masks

# Две цели и EOS: сначала разрешены цели, после их выполнения — завершение.
rows = [[True, True, False], [False, True, False], [False, False, True]]
encoded = pack_masks(iter(rows))
assert encoded['shape'] == [3, 3]
assert unpack_masks(encoded).tolist() == rows
```

Артефакт `prefix-index` содержит номер шага и ссылку на эпизод, а не полную
копию геометрии и телеметрии для каждого шага. `ranking-index` содержит пары
решений одной исходной задачи, когда одно доминирует по всем доступным
заданным критериям. Направления сравнения учитываются явно:

$$
d_j=s_j\bigl(f_j(A)-f_j(B)\bigr),\qquad
s_j=\begin{cases}1,&\text{максимизация},\\-1,&\text{минимизация}.\end{cases}
$$

Вариант A предпочтительнее B, если все разности неотрицательны и хотя бы
одна положительна. Несравнимые варианты не превращаются в пару посредством
произвольной свёртки в скаляр. Если хотя бы один необходимый критерий не
получен для пары, такая пара пропускается. `max_pairs_per_instance` ограничивает
число сохраняемых сравнений на задачу; допустимы значения от 0 до 10000.

## Нормировка признаков и паспорт набора

Средние и масштабы вычисляются только по `train`. Статический граф каждой
задачи учитывается один раз, даже если у неё много решений учителя. Состояния
считаются по входящим эпизодам. Для одного признака используются

$$
\mu=\frac{1}{n}\sum_{i=1}^{n}x_i,\qquad
\sigma=\sqrt{\frac{1}{n}\sum_{i=1}^{n}(x_i-\mu)^2},\qquad
z=\frac{x-\mu}{s},\quad s=\begin{cases}\sigma,&\sigma>0,\\1,&\sigma=0.\end{cases}
$$

Это масштабирование входа сети, а не оценка физической погрешности.
`RunningStatistics.add(rows)` принимает конечную двумерную матрицу очередной
пачки; `export()` выдаёт число строк, среднее, масштаб, минимум и максимум.
Статистики объединяются без хранения всех прежних строк. При отсутствии
train-признаков экспорт завершается отказом.

<!-- example: runnable training_feature_scaling -->
```python
from mission_planner.plugins.training.graph_transformer.model.graph import RunningStatistics

statistics = RunningStatistics()
statistics.add([[20., 3.], [30., 3.]])
scaling = statistics.export()
assert scaling['count'] == 2
assert scaling['mean'] == [25., 3.]
assert scaling['scale'] == [5., 1.]
```

`DatasetManifest.manifest` содержит размеры выборок, число эпизодов и
префиксов, реально измеренные исходы, нормировки, определения критериев,
версии моделей и источники каждой обучаемой величины. Формат проверяет
`validate_dataset_manifest(value)`. Ссылки на индексы находятся в
`DatasetManifest.artifacts`; `validate_dataset_artifacts(dataset)` проверяет
их соответствие паспорту. Для чтения файла с проверкой целостности используются
`read_json(planner, reference)` и потоковый `iter_records(planner, reference)`.

## Полный малый пример без физических и научных меток

Блок создаёт одну задачу с одним сканом, получает два решения учителя и
собирает формат набора. Он не обучает сеть и не запускает L3/L4.
В собственном опыте временный каталог заменяется постоянным хранилищем.

<!-- example: runnable training_structural_dataset -->
```python
from pathlib import Path
from tempfile import TemporaryDirectory
from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import ScenarioGeneratorConfig
from mission_planner.scenarios.antenna.antennaarray import demo_intent
from mission_planner.storage.local_project_store import ProjectStore
from mission_planner.plugins.training.core.storage import by_role, iter_records, read_json

with TemporaryDirectory() as directory:
    root = Path(directory)
    store = ProjectStore(root / 'data')
    project = store.create('dataset-example')
    config = ScenarioGeneratorConfig(name='families', config={'generation': {
        'max_instances': 1,
        'families': [{'family_id': 'short-scan', 'split': 'train',
                      'instances': 1, 'seed': 7,
                      'intent': demo_intent(scan_count=1).to_dict()}],
    }})
    project.add_item(config)
    planner = MissionPlanner(project, artifact_store=store, run_directory=root / 'run')
    instances = planner.generate_training_instances(config)
    teachers = planner.solve_teacher(instances, restarts=2, physical_checks=False)
    batch = planner.select_simulation_batch(teachers, max_rollouts=0, per_instance=0)
    dataset = planner.build_dataset(batch, max_pairs_per_instance=0)
    assert dataset.manifest['episode_count'] == 2
    assert dataset.manifest['prefix_count'] == 4
    assert dataset.manifest['expensive_rollout_count'] == 0
    row = next(iter_records(planner, by_role(dataset, 'episodes-index')))
    episode = read_json(planner, row['reference'])
    assert episode['simulation_success'] is None
    store.save(project.name, project)
    print(dataset.manifest['splits'])
```

Для добавления физических меток выберите ненулевую квоту, выполните
`simulate_training`, а затем соберите набор из возвращённого объекта.
Научную стадию добавляют отдельно после исполнения и выбора настоящего L4.
Просто заменить `None` на `True` в JSON не означает провести расчёт.

## Последовательность стадий одной операцией

`planner.dataset(config)` объединяет стадии через общий MSB. Полная
`config.config` содержит ровно семь разделов: `generation`, `teacher`,
`perturbations`, `selection`, `simulation`, `science`, `dataset`.
Отсутствующие и неизвестные параметры стадии отклоняются до её выполнения.

`dataset_pipeline(configuration, source=...)` возвращает определение этой
последовательности, не исполняя её. В `source` можно передать объект конфигурации
или его имя в проекте. Для сохранённого определения используется имя;
связи между стадиями создаёт функция, пользователь не подменяет их через
настройки научной модели. `training_pipeline(..., training=..., benchmark=...)`
добавляет встроенное обучение, независимое сравнение и регистрацию; пороги
допуска задаются до запуска сравнения.

| Код отказа | Что проверять |
| --- | --- |
| `RUN_CONTEXT_REQUIRED` | Хранилище проекта и рабочий каталог |
| `TRAINING_BUDGET` | Число экземпляров и явный предел генерации |
| `TRAINING_SPLIT_LEAKAGE` | Пересечение семейств или одинаковых физических входов между выборками |
| `TRAINING_SPLIT_EMPTY` | Наличие нужных выборок и train-признаков |
| `TRAINING_EXECUTION_REQUIRED` | Сохранённое исполнение перед научной обработкой |
| `TRAINING_EPISODE_SOURCE_MISMATCH` | Соответствие входа, плана, seed и физических меток |
| `DATASET_MANIFEST_MISMATCH` | Неизменность сохранённого паспорта |

Исходные определения: [производство задач и планов](../../src/mission_planner/plugins/training/graph_transformer/data/production.py),
[эпизоды и сравнения](../../src/mission_planner/plugins/training/graph_transformer/data/episodes.py),
[расчёты L3/L4](../../src/mission_planner/plugins/training/graph_transformer/data/rollouts.py),
[паспорт набора](../../src/mission_planner/plugins/training/graph_transformer/data/manifests.py)
и [последовательности операций](../../src/mission_planner/plugins/training/graph_transformer/workflow/pipelines.py).

[Навигация по руководству](../README.md) · [Примеры для блокнота](../TUTORIALS.md).
