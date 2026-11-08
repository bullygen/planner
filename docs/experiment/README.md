# Серии вычислительных экспериментов

Один расчёт отвечает, что получилось при заданных условиях. Серия нужна,
чтобы сравнить методы на одинаковых условиях, сохранить отрицательные
исходы и отделить изменение физического результата от изменения времени
вычисления. Для этого перед запуском задаётся протокол: входные случаи,
методы, случайные зерна, показатели и допустимые затраты.

Протокол, результат отдельного случая, сравнительная сводка и пакет экспорта
являются разными объектами. Открытие сводки или рисунка не должно незаметно
запускать физическую модель заново. [Сравнение и экспорт](RESULTS.md)
используют сохранённые результаты. Для предметных постановок см.
[девять заготовок сценариев](scenarios/README.md), включая
[группировку с downlink](scenarios/constellation.md) и
[РСДБ космос–космос](scenarios/space_space_vlbi.md).
Объекты одного составного опыта и их связи описаны отдельно в
[общем составе эксперимента](COMPOSITION.md).

## Своя задача, готовый сценарий и протокол — разные вещи

Пользовательский `ExperimentIntent` содержит собственные наблюдения,
цели, временные окна и ограничения вместе с физическими входами.
Готовые функции в `src/mission_planner/scenarios` создают примеры таких
входов и предоставляют удобные маршруты запуска. Для каждого нового
набора наблюдений отдельный Python-файл в этой папке не требуется.

Поле `scenario` физического снимка задаёт совместимость с установленными
моделями, а не свободное название исследования. Собственное имя задачи
находится в `ExperimentIntent.name`. Через Python можно создать полную
постановку и последовательность существующих операций MSB. В текущем
браузерном редакторе базовую антенную постановку и общий состав можно
создать из пустого проекта через объявленные формы. Другие предметные
входы создаются через API, импорт или копию существующей задачи.
Сохранение правки создаёт новую версию.

Экспериментальный протокол добавляет к этим входам правила сравнения.
Например, одна и та же программа антенной сети может быть рассчитана
двумя алгоритмами планирования с одинаковыми случайными зернами.
Протокол не заменяет описание физики и сам её не исполняет.

## `ExperimentProtocol.from_dict(value)` — определение опыта

Метод проверяет JSON-совместимый словарь и возвращает неизменяемое
представление. Числовые поля должны быть конечными. Контрольные идентификаторы
содержания рассчитываются автоматически; их не нужно вводить вручную.

| Раздел | Что задаёт исследователь |
| --- | --- |
| `protocol_id`, `revision` | Понятное имя протокола и номер версии |
| `hypothesis`, `scientific_goal` | Проверяемое предположение и смысл сравнения |
| `experiment_family`, `scenario_id` | Установленный исполнитель опыта и тип физической задачи |
| `methods`, `baseline_methods` | Методы с настройками и выбранные базовые методы |
| `inputs.cases` | Конкретные случаи с `case_id`, `family_id`, `split` и полным `snapshot` |
| `parameter_registry`, `decision_variables`, `constraints` | Паспорта величин, переменные и ограничения постановки |
| `uncertainty` | Seeds, семейства, интервалы входов, случаи отказов и предположение о независимости |
| `metrics` | Смысл показателей, единицы, направление сравнения и требуемая область проверки |
| `fidelity_policy` | Объявленные уровни моделей и необходимые проверки |
| `partitions` | Принадлежность семейств к train, validation, test, OOD или скрытой контрольной части |
| `compute_budget` | Предельные ресурсы одного запуска |
| `resume_policy` | Правило продолжения, поддерживаемое выбранным исполнителем |
| `aggregation`, `artifact_policy` | Пары методов, правила сравнения и состав сохраняемого экспорта |

Совпадающие снимки входа нельзя объявить разными независимыми семействами.
Одно семейство не может принадлежать нескольким выборкам. Это необходимые
проверки структуры, но разные идентификаторы сами по себе не доказывают
физическую или статистическую независимость случаев.

В `failure_strata` вероятности могут оставаться неизвестными. Если задана
вероятностная модель, требуются все вероятности, их сумма должна равняться
единице, а источники должны быть указаны. Одни лишь интервалы параметров
не означают распределение вероятности ошибок. Их применение и создание
случаев определяет исполнитель семейства; `intent_evaluation` работает
с уже заданными снимками и не генерирует новые входы из списка интервалов.

## `MetricDefinition` — что именно измеряется

```python
from mission_planner.plugins.experiment.experiments import MetricDefinition

metric = MetricDefinition(
    metric_id='objective:scheduled_time', label='Время наблюдений',
    definition='Сумма длительностей размещённых научных сканов после проверки L2/L3',
    unit='s', direction='max', scope='model_feasible', kind='engineering',
)
```

`metric_id` выбирает показатель, `definition` объясняет его физический смысл.
`direction` задаёт минимизацию или максимизацию. `kind` различает научную,
инженерную, вычислительную и диагностическую величину. `required=True`
означает, что отсутствие пригодного значения не позволяет считать исход
полностью подтверждённым. `requires_identifiable=True` требует явного
подтверждения определимости оцениваемой величины.

| `scope` | Требуемый вид подтверждения |
| --- | --- |
| `structural` | Проверка структуры и правил размещения |
| `model_feasible` | Допустимое исполнение выбранной моделью |
| `SOAP_dynamic` | Подтверждённый расчёт динамики SOAP |
| `science_evaluated` | Полученный результат научного оценивания |

Эти отметки не являются сертификатом реальной аппаратуры. Число из прогноза
нейросети также не становится научным измерением только из-за совпадения
имени поля. Показатель должен иметь единицу, источник и требуемую область
подтверждения.

## Семейство `intent_evaluation`

Этот установленный исполнитель принимает `snapshot={'intent': ...}` и
вызывает обычный `planner.evaluate`. Входы физической модели и цели опыта
приходят из снимка, метод выбирает планировщик и настройки поиска.

| Поле `method.configuration` | Назначение |
| --- | --- |
| `scheduler` | Имя установленного L2 |
| `repair_limit` | Число допустимых циклов исправления, целое от 0 до 100 |
| `gds` | Необязательные настройки GDS; seed задаётся общей матрицей |

Имена показателей имеют префиксы `objective:`, `science:`, `twin:` или
`compute:`. Они выбирают соответственно критерий общей оценки, показатель
L4, показатель L3 или измерение вычислительных затрат. Если научная часть
не включена и не требуется протоколом, её отсутствие не запрещает сравнение
инженерных результатов расписания. Научные показатели при этом не создаются.

Семейство поддерживает `resume_policy='restart_case'`: незавершённый случай
повторяется от сохранённого исходного снимка. Это не загрузка физического
состояния из середины произвольного интегратора. Для других типов опыта
установленный пакет может объявить собственный исполнитель через
`ApplicationPlugin.experiment_families`; JSON выбирает его имя, а не путь
для импорта Python-кода.

## Малый протокол из существующего примера

Самостоятельный файл [reproduce_tiny_study.py](../../scripts/antenna/reproduce_tiny_study.py)
содержит полное определение и команды выполнения. Он сравнивает два значения
`repair_limit` для одной программы из четырёх антенных сканов. Наука выключена,
а физическая проверка антенной модели остаётся включённой. Этот опыт показывает
работу API и сохранение результатов; одно семейство не даёт исследовательского
вывода о преимуществе алгоритма.

Следующие блоки выполняются из корня репозитория с установленным пакетом.
Загрузка функций файла сама по себе не ставит задания в очередь.

<!-- example: runnable experiment_protocol_definition -->
```python
from runpy import run_path
from mission_planner.plugins.experiment.experiments import ExperimentProtocol

helper = run_path('scripts/antenna/reproduce_tiny_study.py')
protocol = ExperimentProtocol.from_dict(helper['protocol_definition']())
definition = protocol.to_dict()
assert len(definition['inputs']['cases']) == 1
assert len(definition['methods']) == 2
assert definition['uncertainty']['seeds'] == [42]
assert {metric.unit for metric in protocol.metrics} == {'s'}
```

`to_dict()` возвращает независимую копию. `protocol.metrics` предоставляет
проверенные определения величин. `protocol_product(protocol)` оформляет
протокол как `DataProduct`, а `read_protocol(product)` повторно проверяет
содержание сохранённого объекта и его идентичность.

## Фиксация и изменение версии

Операция `freeze_experiment_protocol` сохраняет первую версию в проекте.
Повтор того же определения возвращает уже существующую запись. Попытка
через эту операцию изменить смысл той же версии вызывает конфликт.

<!-- example: runnable experiment_frozen_matrix -->
```python
from runpy import run_path
from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import MissionProject

helper = run_path('scripts/antenna/reproduce_tiny_study.py')
project = MissionProject(name='experiment-definition-example')
planner = MissionPlanner(project)
frozen = planner.run_task(project, task='freeze_experiment_protocol',
                          protocol=helper['protocol_definition']())
before = project.fingerprint()
matrix = planner.run_task(frozen, task='experiment_matrix')
assert len(matrix['requests']) == 2
assert project.fingerprint() == before
assert all(row['operation'] == 'run_task' for row in matrix['requests'])
```

Просмотр матрицы возвращает готовые описания запросов и ничего не запускает.
Для изменения сохранённой версии используется
`planner.run_task(frozen, task='revise_experiment_protocol', changes={...})`.
На уровне объекта ту же операцию определения выполняет `revised(**changes)`:

<!-- example: runnable experiment_protocol_revision -->
```python
from runpy import run_path
from mission_planner.plugins.experiment.experiments import ExperimentProtocol

helper = run_path('scripts/antenna/reproduce_tiny_study.py')
original = ExperimentProtocol.from_dict(helper['protocol_definition']())
revised = original.revised(hypothesis='Сравнить неизменную программу при двух пределах исправления')
assert original.to_dict()['revision'] == 1
assert revised.to_dict()['revision'] == 2
assert revised.to_dict()['parent_protocol_hash'] == original.content_hash
assert revised.content_hash != original.content_hash
```

Изменённое определение имеет другую идентичность. Результаты прежней версии
не выдаются за расчёты новой постановки.

## Матрица и очереди

Если задано `C` случаев, `M` методов и `S` случайных зерён, матрица содержит

$$
N_{\mathrm{runs}}=C\,M\,S.
$$

Каждая ячейка выбирается полями `case_id`, `method_id`, `seed`.
Не существующую в протоколе комбинацию запустить через этот маршрут нельзя.
`select_cell` проверяет выбор, `family_for` находит единственный установленный
исполнитель. Обычные ячейки используют `run_experiment_case` в очереди worker,
учебные семейства — `run_training_experiment_case` в очереди trainer.

В Python подготовленный запрос ставится через `JobManager.enqueue` с текущим
состоянием проекта. `run_worker(..., once=True, job_id=...)` исполняет конкретное
задание. Прямой вызов вычислительной ячейки через `run_task` без сохранённого
контекста очереди отклоняется: её бюджет и требования должны быть закреплены
до запуска процесса. Подготовка протокола и просмотр матрицы доступны без этого.

`compute_budget` фиксирует wall/CPU-время, RAM, CPU, учтённые вызовы симулятора,
GPU/VRAM, диск и потоки BLAS. При постановке нельзя незаметно заменить бюджет
ячейки другим. Запрошенные ресурсы также проверяются относительно возможностей
среды. Закрытие браузера не является отменой уже запущенного задания.

## Выполнение полного короткого опыта

Для воспроизведения используйте новый пустой каталог. В данной рабочей копии
каждая команда запускается отдельно через установленный ограничитель:

```bash
python3 scripts/local_check.py -- .venv/bin/python -B -I scripts/antenna/reproduce_tiny_study.py prepare --data-root build/verification/my-antenna-study
python3 scripts/local_check.py -- .venv/bin/python -B -I scripts/antenna/reproduce_tiny_study.py run --data-root build/verification/my-antenna-study --index 0
python3 scripts/local_check.py -- .venv/bin/python -B -I scripts/antenna/reproduce_tiny_study.py run --data-root build/verification/my-antenna-study --index 1
python3 scripts/local_check.py -- .venv/bin/python -B -I scripts/antenna/reproduce_tiny_study.py collect --data-root build/verification/my-antenna-study
```

`prepare` фиксирует протокол и создаёт два задания, `run` выполняет выбранное,
`collect` собирает результаты, строит сравнение и экспорт. Существующий
непустой каталог `prepare` не перезаписывает. В `study-index.json` хранятся
ссылки на задания, в `study-result.json` — итог, в `publication` — файлы
экспорта. Формат Parquet требует установленной дополнительной зависимости
`asc-mission-planner[publication]`.

Статус процесса `COMPLETE` и статус пригодности результата `VALID` различаются.
После завершения процесса сборщик проверяет исходный запрос и запись
измеренных ресурсов. `PAUSED` не считается отрицательным научным исходом;
сбор результата ждёт завершения процесса и записи его ресурсных измерений.
Подробности статусов, сравнения и файлов разобраны в [следующей главе](RESULTS.md).

Исходные определения: [протокол и метрики](../../src/mission_planner/plugins/experiment/experiments.py),
[сценарные операции](../../src/mission_planner/plugins/experiment/experiment_tasks.py),
[очередь и сбор](../../src/mission_planner/plugins/experiment/experiment_execution.py)
и [семейство оценки задач](../../src/mission_planner/plugins/experiment/intent_experiment.py).

[Навигация по руководству](../README.md) · [Примеры для блокнота](../TUTORIALS.md).
