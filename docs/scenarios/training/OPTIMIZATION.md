# Веса ошибок, пакеты и оптимизатор

Эти параметры относятся к Training §§27,47. Их исполняют
`plugins/training/learning.py` и `plugins/training/optimization.py`; общие
MSB-сущности и физические модели не задают алгоритм обучения.

## Настроить и сохранить

В браузере выберите сохранённый DatasetManifest → «Обучить модель» и измените
JSON `configuration`. Описания полей доступны в справке редактора. Через Python
тот же запрос выглядит так:

```python
from mission_planner.scenarios.training import smoke_training_configuration

configuration = smoke_training_configuration(seed=42)
configuration.update(
    batch_size=8,
    optimizer={"name": "adamw", "betas": [0.9, 0.999], "eps": 1e-8,
               "amsgrad": False, "foreach": False},
    learning_rate=0.001,
    weight_decay=0.01,
    loss_weights={"policy": 1.0, "outcome": {}, "ranking": {}},
)
# Запускать на вычислительном сервере с выбранным бюджетом задания.
run = planner.train(dataset, configuration=configuration)
planner.artifact_store.save(planner.project.name, planner.project)
```

Пример архитектуры из `smoke_training_configuration` служит проверке программного
пути; он не задаёт научно обоснованных гиперпараметров для вашей задачи. Приведённые
числа являются настройками, а не обещанием сходимости.

Исходный запрос сохраняется в журнале MSB. В `TrainingRun.config` записывается
полная конфигурация optimizer и всех выбранных весов loss с раскрытыми defaults.
Эта конфигурация, dataset ID и версии определяют hash запуска и каталог
checkpoint. Изменение любого из этих параметров создаёт другую идентичность;
нельзя незаметно продолжить старый optimizer с новым размером пакета или loss.
Связь журнала проверяет эквивалентность исходных и раскрытых настроек.

В [составе TrainingProject](PROJECT.md) конфигурацию можно закрепить ссылкой
`TrainingConfig: [{"name": run.name, "path": ["config"]}]`; при
[сохранении файлов проекта](PROJECT_FILES.md) она окажется в `configs/training/`.

## Веса компонент

Неуказанный коэффициент равен 1. Все веса конечны и неотрицательны; неизвестные
имена выходов отклоняются, чтобы опечатка не оставалась неисполняемой настройкой.

| Настройка | К чему применяется |
| --- | --- |
| `loss_weights.policy` | Сумма imitation NLL допустимых teacher actions |
| `loss_weights.outcome.p_structural_feasible` | BCE структурного исхода |
| `loss_weights.outcome.p_simulation_success` | BCE физического исхода |
| `loss_weights.outcome.<head>` | MSE выбранной нормированной regression head |
| `loss_weights.ranking.<head>` | Pairwise loss выбранного objective |
| `continuous_loss_weight` | Дополнительный Gaussian NLL начала действия; default 0 |

Для value-стадии одной записи:

```text
L = Σ(role ∈ {L1,L2}) Σ(доступный head k) w_outcome[k] × loss(role,k).
```

Один и тот же коэффициент применяется отдельно к L1 и L2. Нормировка метрик
берётся только из train. Каждый BCE/MSE усредняется по positions эпизода;
imitation NLL суммируется по допустимым teacher actions. Для ranking используются
направления min/max и только Pareto-сравнимые пары; каждая отличающаяся цель
получает свой коэффициент. Формулы компонент приведены в [NETWORK.md](NETWORK.md).
Веса loss не сворачивают научный вектор целей в reward оптимизатора расписания.

`null` label исключает только свою компоненту. Вес 0 отключает вычисление
этой ошибки и её вклад в счётчик использованных labels данной стадии.
Выход может получить labels в другой включённой стадии. Полностью отключённая
policy не получает `trained=true`; декодирование отклоняется с
`MODEL_HEAD_UNTRAINED` до подготовки входных tensors. Continuous loss не даёт
policy ложного факта обучения. Если во всей эпохе нет доступных losses,
возвращается `TRAINING_LABELS_EMPTY`, а не фиктивная нулевая ошибка.

## Размер пакета и память

`batch_size=B` — положительное целое число эпизодов либо ranking pairs на одно
обновление. Размеры графов могут отличаться: приложение обрабатывает одну запись
за раз, выполняя backward от `L_i/B`. Для одной ranking pair нужны два её графа.
Список графов всех B записей не хранится. После накопления n записей, где
`1 ≤ n ≤ B`, градиенты умножаются на `B/n`:

```text
g = (1/n) Σ(i=1..n) ∇L_i.
```

Затем применяется `gradient_clip_norm`, один `optimizer.step` и очистка
градиентов. Это даёт среднюю ошибку и для последнего неполного пакета. Записи
без доступного loss не входят в n. Такой порядок накопления и отсечения следует
[контракту PyTorch](https://docs.pytorch.org/docs/2.8/notes/amp_examples.html#gradient-accumulation);
AMP и масштабирование gradients здесь не включены.

`max_training_steps` ограничивает **число записей с loss за эпоху**, несмотря
на историческое имя поля. При M таких записях выполняется `ceil(M/B)` обновлений.
`max_validation_steps` также считает записи; validation не меняет веса.
В истории сохраняются `samples`, `batch_size`, `optimizer_steps`, средний
взвешенный `loss` и диагностические ошибки отдельных выходов. Policy NLL и
BCE/MSE в `heads` показываются без весов; `ranking_nll` — сумма с весами.

Увеличение B не умножает память графов на B, но меняет траекторию оптимизации.
Оно не уменьшает память весов, состояния optimizer или самой крупной записи.
Для них действуют `max_parameters`, `episode_budget` и
[ресурсы задания](../../deployment/COMPUTE_BUDGETS.md). При ошибке или отмене
неполный пакет очищается. Checkpoint фиксируется на границе завершённой эпохи;
при resume незавершённая эпоха повторяется от последнего checkpoint.
[Формат commit и порядок восстановления](STAGES.md) не требуют повторно загружать
выбранные веса ради их metadata.

## Оптимизаторы

Алгоритмы предоставляет установленный PyTorch, через его
[общий интерфейс optim](https://docs.pytorch.org/docs/2.8/optim.html).
JSON не выбирает произвольный импорт Python.

| Поле | AdamW | SGD |
| --- | --- | --- |
| `optimizer.name` | `adamw` (default) | `sgd` |
| `learning_rate` | Положительный шаг | Положительный шаг |
| `weight_decay` | Отдельное затухание весов | Добавка L2 к градиенту |
| Дополнительные настройки | `betas=[0.9,0.999]`, `eps=1e-8`, `amsgrad=false` | `momentum=0`, `dampening=0`, `nesterov=false` |
| `optimizer.foreach` | `false` по умолчанию | `false` по умолчанию |

У AdamW оба beta лежат в `[0,1)`, eps положителен. У SGD momentum и dampening
неотрицательны; Nesterov требует momentum > 0 и dampening = 0. Значения и смысл
параметров следуют [AdamW](https://docs.pytorch.org/docs/2.8/generated/torch.optim.AdamW.html)
и [SGD](https://docs.pytorch.org/docs/2.8/generated/torch.optim.SGD.html).
Из-за различий weight decay перенос одинакового числа между алгоритмами не
сохраняет траекторию обучения. `foreach=true` разрешён явно: промежуточные списки
tensors могут добавить память порядка размера параметров, как указано в этих
контрактах PyTorch. Выбор оптимизатора не отменяет лимит памяти задания.

## Что проверено

`test_training_optimization.py` проверяет валидацию и hash настроек, передачу
параметров в подставной upstream optimizer, арифметику полных/неполных пакетов,
clipping, отмену, счётчики и подключение к потоку эпохи. Производные заданы
вручную для одного scalar; optimizer только фиксирует полученный градиент.
`test_training_loss_contract.py` сравнивает взвешенные ошибки с аналитическими
значениями на постоянных tensors. `test_training_provenance.py` проверяет MSB
журнал, сохранение и перенос настроек с подставным trainer.

Эти проверки не запускают обучение сети, native моделирование, генерацию набора
или нагрузку. Качество, сходимость и производительность реального обучения
проверяются отдельно на вычислительном сервере. Остальные группы конфигураций
Training §47 сопоставлены в [единой таблице настроек](CONFIGURATION.md).
