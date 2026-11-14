# Проверить научный этап до разработки его содержания

Сначала бывает нужно проверить, что опыт целиком проходит через программу:
наблюдения превращаются в расписание, двойник выдаёт исполнение, следующий
модуль получает эти данные, а результат сохраняется и повторно открывается.
Для этой проверки не требуется придумывать модель сигнала или оценку точности.

Встроенный номинальный L4 выполняет именно такую служебную работу. Он переносит
в набор данных сведения об исполненных действиях и считает число записей.
Его можно включить в обычный расчёт, общую программу нескольких моделей или
серию запусков. Сохранённые данные и результаты имеют обычные типы планировщика,
поэтому работают те же операции Python, очередь и хранение проекта.

## Что выбрать

| Роль | ID модуля | Что делает |
| --- | --- | --- |
| Генератор L4 | `workflow_observation` | Создаёт служебные записи из исполненных действий |
| Номинальный интерфейс ARIADNA | `ariadna_nominal` | Создаёт те же записи и отмечает номинальное обращение к ARIADNA; библиотеку не вызывает |
| Обработчик L4 | `workflow_science` | Принимает обозначенный служебный набор и возвращает число записей |

Это явный выбор заглушки, а не автоматическая замена отсутствующей библиотеки.
Номинальный режим не требует эфемериды и таблицы ПВЗ. В нём нет расчёта задержек,
видностей, SNR или точности восстановления. Их место в результате остаётся
неизвестным: `scientific_values=None`, `physical_science=False`.

## Обычный расчёт из Python

Ниже геометрию и движение антенн рассчитывают действующие L2/L3, а научный
этап проверяет только передачу записей. Входы антенн явно учебные.

<!-- example: runnable nominal_science_evaluation -->
```python
from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import MissionProject
from mission_planner.scenarios.antenna.antennaarray import demo_intent

intent = demo_intent(scan_count=1)
intent.scenario.profile.observation = 'ariadna_nominal'
intent.scenario.profile.science = 'workflow_science'
project = MissionProject(name='nominal-science')
project.add_item(intent)
planner = MissionPlanner(project)
result = planner.evaluate(intent)

assert result.feasible and result.twin.success
assert result.science.inference['workflow_status'] == 'COMPLETE'
assert result.science.inference['status'] == 'NOT_AVAILABLE'
assert result.science.provenance['external_model_called'] is False
print(result.science.metrics)  # {'processed_records': 1}
```

`processed_records` — служебный счётчик в единицах `1`. Он не определяет
качество наблюдения. Значение `COMPLETE` означает завершение шага программы,
а `NOT_AVAILABLE` сообщает об отсутствии научной оценки. Поэтому успешный
проход заглушки не получает подтверждение `science_evaluated` в отчёте опыта.

## Добавить этап после результата конструктора

В форме это делается без записи шагов вручную. Создайте вход **«Обработка
результата опыта»**, задайте имя версии и выберите пары «Получение данных» /
«Обработка данных». Затем в составе эксперимента выберите сохранённую версию
в поле **«Обработка результата»**. Обычный запуск опыта выполнит её после L2/L3.
На экране результата появятся переходы к сохранённым данным обработки.

В Python ту же последовательность создаёт `analysis_workflow`:

<!-- example: runnable saved_nominal_workflow -->
```python
from mission_planner.scenarios.composition import analysis_workflow

workflow = analysis_workflow('nominal-processing', [
    {'channel_id': 'Основной', 'observation': 'ariadna_nominal', 'science': 'workflow_science'},
])
assert workflow.steps['analysis']['obj'] == '@execution'
```

Добавьте `workflow` в проект и передайте его имя в `workflow_ref` функции
`compose_experiment`. Без отдельного `seed` научный шаг использует зерно опыта.
При закреплении входов сохраняется копия последовательности. Поздняя правка
одноимённого объекта не меняет уже закреплённый опыт. L1 также использует эту
копию; выбор варианта восстанавливает именно её.

Результат запуска остаётся `PlanEvaluation` с исходными критериями расписания.
Ссылки на дополнительные результаты находятся в `provenance['system_workflow']`.
Такая обработка не добавляет автоматически новых критериев L1. Если L3 не был
получен, её статус — `NOT_RUN`, а не фиктивный успех.

Для собственной последовательности создайте обычный `PipelineDefinition`.
Его шаги получают `@execution` либо предыдущие результаты и используют
`inspect`, `synthesize`, `infer` и установленные `run_task` очереди worker.
Обучение запускается отдельно через trainer. Профиль физических моделей
сохраняется в исходных входах; последовательность описывает последующие шаги.

Операция `analyze_execution_channels` принимает как `TwinRunResult`, так и
`PlanEvaluation` с сохранённым исполнением. Она не запускает двойник повторно.
Поэтому результат `evaluate_experiment_system` можно передать непосредственно
следующему шагу обычного `planner.pipeline`:

```python
run = planner.pipeline({
    'execution': {'operation': 'run_task', 'obj': system,
                  'task': 'evaluate_experiment_system'},
    'analysis': {'operation': 'run_task', 'obj': '@execution',
                 'task': 'analyze_execution_channels', 'seed': 7,
                 'channels': [{'channel_id': 'nominal-delay',
                               'observation': 'ariadna_nominal',
                               'science': 'workflow_science'}]},
})
```

Здесь `system` — сохранённый общий состав опыта. Полный самостоятельный пример
[12_science_workflow.py](../../tutorials/scenarios/12_science_workflow.py)
создаёт физические входы, состав и программу в одном файле. Он выполняет три
прохода с seed 7, 8 и 7, сохраняет сводку и проверяет чтение результатов из
повторно открытого проекта. Никакой другой туториал запускать заранее не нужно.

Для обработки уже сохранённого результата через HTTP используется обычный
`POST /api/projects/<project>/operations/run_task`: в `object_name` передаётся
имя `PlanEvaluation` или `TwinRunResult`, в `attributes` — `task`, `channels`
и `seed` из примера. Как и другие вычисления, запрос ставится в очередь.
Исходный результат L3 при этом сохраняется; новый отчёт ссылается на него.

## Содержимое и ограничения интерфейса

`generate(execution, seed=42)` возвращает `SyntheticDataset` с точным
`schedule_hash`, копией сценария и строкой на каждое исполненное действие.
В строке сохраняются ID действия и цели, вид операции, источник, начало,
длительность и ресурсы. Научных значений в строке нет. Служебное происхождение
содержит seed, идентичность исполнения и признак `external_model_called=False`.

`infer(dataset)` принимает только набор с `fidelity='workflow_placeholder'`
и форматом `workflow-observations-1.0`. Необозначенный набор отклоняется с
`WORKFLOW_DATA_REQUIRED`, чтобы реальные измерения не попали в этот обработчик
по случайности. Результат — обычный `ScienceEvaluation` с единицами счётчика,
статусом завершения шага и отдельным статусом недоступной науки.

Отчёт каналов имеет `workflow_status='COMPLETE'`. У номинального канала научный
статус `NOT_AVAILABLE`, у общей научной сводки — `UNKNOWN`. Отсутствие L3
в переданном `PlanEvaluation` даёт `SCIENCE_EXECUTION_REQUIRED`. Повторная
обработка одного сохранённого исполнения с тем же seed воспроизводит его
служебный результат; другой seed сохраняется как отдельный вариант.

Реализация: [workflow.py](../../src/mission_planner/plugins/science/workflow.py).
Физический интерфейс библиотеки описан отдельно в [ARIADNA](../external_modules/ARIADNA.md).
