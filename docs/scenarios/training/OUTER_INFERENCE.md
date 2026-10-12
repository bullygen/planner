# Публичный запрос L1: отбор кандидатов

[Обучение](README.md) · [Запрос плана L2](INFERENCE.md) · [Допуск L1](L1_BENCHMARK.md)

Протокол `outer-planner-inference-1.0` реализует режим **value/ranking** из
§§29/36 сценария обучения. Внешний оптимизатор формирует кандидатов через
`ask`; модель выбирает `n_proposals` кандидатов для дальнейшего расчёта.
Ответ содержит векторы решений, прогнозы objectives и допустимости.
Он не является рассчитанным фронтом Парето: каждый выбранный кандидат должен
пройти обычные L2 и требуемые L3/L4, прежде чем его оценка попадёт в `tell`.

## Состав запроса

| Поле | Смысл |
| --- | --- |
| `schema_version` | `outer-planner-inference-1.0` |
| `model_id` | `ModelContract.model_id` ровно одной записи реестра проекта |
| `instance.intent` | Полный `ExperimentIntent.to_dict()`: snapshot, цели, seed, decisions, blocks |
| `instance.goal_order` | Явный массив IDs целей в исходном порядке; сортировка ключей JSON не меняет graph |
| `instance.variables` | Порядок координат, `kind`, `bounds`, необязательный `type=float/int` и ссылки на изменяемое поле |
| `instance.configuration` | `offspring_multiplier`, `exploration_fraction`, `ood_range_tolerance`; необязательный `use_pareto_archive` |
| `instance.budgets` | Обязательные целые положительные `max_candidates`, `max_archive_points`, `max_nodes`, `max_parameters`, `max_weight_bytes` |
| `instance.generation` | Индекс поколения от нуля |
| `instance.generation_budget` | Полный бюджет поколений поиска, строго больше текущего индекса |
| `population` | Список объектов `{"decision_vector": [...]}` — pool кандидатов внешнего оптимизатора |
| `pareto_archive` | Список объектов с `decision_vector` и `evaluation_ref`, полученных `save_outer_observation` |
| `objective_preferences` | `null` либо словарь неотрицательных весов по именам objectives, хотя бы один положительный |
| `n_proposals` | Число различных кандидатов, не больше размера population |

Pool не может превышать ни `max_candidates`, ни
`n_proposals × offspring_multiplier`. Все координаты конечны и лежат в bounds;
для `type=int` дробное значение отклоняется. Молчаливого clipping или округления
нет. Дубли векторов и несовпадающий порядок/набор целей отклоняются.

Границы, единицы и смысл переменных берутся из общего `DecisionCodec`.
Текущий learned head поддерживает `preferred_start` и `duration` в секундах;
другие корректные виды решений используют fallback. Расширение прибора
подключает граф и структурного учителя через учебный адаптер, без новой
MSB-операции и без изменений общего интерфейса.

Схемы запроса и ответа поставляются внутри пакета:
`plugins/training/schemas/outer-planner-inference-1.0.json` и
`outer-planner-inference-response-1.0.json`.

## Вызов из Python и GUI

Ниже `planner`, `intent` и `entry` — уже открытый проект, выбранная задача и
запись модели. Четыре старта — пример формата для короткой задачи; для реального
прибора используйте разрешённый диапазон и кандидатов своего внешнего поиска.
Квоты памяти весов и размеров графа задаются по паспорту выбранной модели.

```python
from mission_planner.plugins.training.inference_request import infer_request
from mission_planner.plugins.training.outer_request import outer_response

goal_ids = [goal.name for goal in intent.goals.get_items()]
variables = [{"kind": "preferred_start", "goal_id": goal_ids[0],
              "bounds": [0.0, 3.0], "type": "float"}]
request = {
    "schema_version": "outer-planner-inference-1.0",
    "model_id": entry.contract["model_id"],
    "instance": {
        "intent": intent.to_dict(), "goal_order": goal_ids,
        "variables": variables,
        "configuration": {"offspring_multiplier": 4,
                          "exploration_fraction": 0.0,
                          "ood_range_tolerance": 0.0},
        "budgets": {"max_candidates": 4, "max_archive_points": 16,
                    "max_nodes": 128, "max_parameters": 1_000_000,
                    "max_weight_bytes": 16 * 1024**2},
        "generation": 0, "generation_budget": 2,
    },
    "population": [{"decision_vector": [value]} for value in (0.0, 1.0, 2.0, 3.0)],
    "pareto_archive": [], "objective_preferences": None, "n_proposals": 1,
}

# Выберите один вход: JSON→JSON либо сохраняемую операцию MSB.
response = infer_request(planner, request)
# product = planner.propose(intent, request=request)
# response = outer_response(planner, product)
```

В GUI выберите `ExperimentIntent`, операцию `propose` и поле `request`.
Передайте этот JSON без альтернативных `model_entry/configuration` верхнего
уровня. Вложенный `instance.intent` обязан совпасть с выбранным объектом.
Тот же вызов разрешён в обычном MSB pipeline; отдельная сценарная процедура
не нужна. У полей запроса есть описание в общем редакторе.

Чистый `infer_request` возвращает JSON, не добавляя объект в проект.
`propose` сохраняет общий `DataProduct` с форматом
`outer-planner-inference-response-1.0` и CAS-ссылками на запрос, ответ и архив.
`outer_response` проверяет хеши и принадлежность ответа запросу. Сохранение,
экспорт и импорт проекта переносят эти данные вместе.

## Измеренный архив

В архив принимаются только сохранённые `PlanEvaluation` с `feasible=true`,
актуальной структурной проверкой, успешным L3 для той же версии расписания и
L4, если объявлены научные objectives. Проверяются snapshot, цели, исходный
decision contract, единицы и фактический вектор после repair.
Дубли ссылок и доминируемые точки отклоняются: вызывающий код передаёт
недоминируемый архив своего поиска.

```python
from mission_planner.plugins.training.outer_observations import save_outer_observation

# evaluation уже получен обычным evaluator для codec.decode(requested_vector).
point = save_outer_observation(planner, intent, variables,
                               requested_vector, evaluation)
request["pareto_archive"] = [point]
request["instance"]["configuration"]["use_pareto_archive"] = True
```

`point.decision_vector` содержит результат L2 repair, который может отличаться
от запрошенного вектора. CAS сохраняет обе версии и готовую оценку; новые
физические расчёты при чтении архива не выполняются. Проверка происхождения
и целостности не является независимой сертификацией физической модели.
Прогноз без сохранённой оценки не может служить точкой архива.

## Отбор и предпочтения

Каждый кандидат последовательно проходит граф/OOD и структурного учителя
подключённого прибора с `physical_checks=false`. Для структурно допустимого
плана вызывается обученный L1 value head. Неподготовленные objectives или
другая декларация их источника/единиц приводят к fallback.

Все coordinates направляются на минимизацию: `y_j=f_j` для min и `y_j=-f_j`
для max. Общий selector использует nondominated sorting и crowding distance
из закреплённого pymoo. Сохранённый архив участвует в определении фронтов и
разреженности, но его строки не возвращаются как новые proposals.
Порядок внутри фронта по умолчанию определяется убывающим crowding distance.
Это механизм отбора, а не новая физическая метрика.
См. [описание NSGA-II](https://pymoo.org/algorithms/moo/nsga2.html) и
[реализацию crowding в pymoo 0.6.1.5](https://github.com/anyoptimization/pymoo/blob/0.6.1.5/pymoo/operators/survival/rank_and_crowding/metrics.py).

Если заданы `objective_preferences`, внутри каждого фронта используется
возрастание `sum(w_j*y_j)`. Веса имеют обратные единицы метрик; отсутствующий
в словаре вес равен нулю. Их задаёт пользователь, автоматической нормировки
или подбора нет. Приоритет недоминируемого фронта сохраняется; эта сумма не
записывается как новая цель L1 и не заменяет отдельные фактические objectives.

Из `n_proposals` мест `ceil(n_proposals × exploration_fraction)` резервируются
под случайное exploration. Если структурно допустимых кандидатов недостаточно,
оставшиеся места также выбираются из ещё не выбранных входных кандидатов.
Они явно сохраняют результат структурной проверки и не получают выдуманных
прогнозов. Локальный RNG использует `intent.seed + generation`.

## Допуск, fallback и ресурсы

В sandbox экспериментальная модель разрешена. Рабочий режим и модель в
состоянии PRODUCTION требуют отдельного допуска роли L1 для текущих версий,
весов, источников objectives, параметров selector и бюджета поиска.
Архив и предпочтения входят в этот контракт: старый benchmark без них не
разрешает новый режим.

Для соответствующего benchmark задайте `learned_outer.use_pareto_archive=true`
и тот же `learned_outer.objective_preferences`, что в запросе. В обычном
optimizer и benchmark работает тот же selector, а архив берётся только из
допустимых фактических оценок предыдущих `tell`. Prediction diagnostics в него
не входят. Для первого поколения архив может быть пустым; явный флаг `true`
сохраняет выбранный режим допуска. Непустой архив подразумевает `true`;
противоречащее ему явное `false` отклоняется.

При OOD, ошибке модели, отсутствии подходящего допуска или неподдерживаемом
learned виде переменных возвращаются первые `n_proposals` исходного pool.
`fallback.used/reason` объясняют отказ от learned отбора; прогнозы этих proposals
равны `null`. Сам запрос не запускает дорогое классическое перепланирование.
Отмена и ошибки структурного solver не скрываются под fallback.
Отозванная модель или неверный запрос отклоняются ошибкой.

Кандидаты передаются лениво; число полных intent/graph/teacher plan в памяти
не растёт с размером pool. Результаты отбора хранятся как малые численные векторы. Архив читается по одной полной
оценке. Общий лимит RAM/CPU задания настраивается в
[параметрах ресурсов](../../deployment/MEMORY_USAGE.md); квоты запроса его не
заменяют. Размер pool, архива и модели следует выбирать под этот бюджет.

В ответе `predictions_are_physical_labels=false` и
`final_validation_required=true`; тот же флаг есть у каждого предложения.
Вероятности могут быть `null`, если соответствующий head не обучен.
`observed_archive` хранит фактические objectives отдельно от
`proposals[].predicted_objectives`. `search_statistics` содержит результаты
структурного screening, OOD, выбранные индексы и exploration count.

Короткие проверки используют неизвестный лабораторный прибор, четыре
заданных вектора, буквальные прогнозы и готовые результаты L3/L4. Проверяются
отбор, бюджеты, отказы, provenance архива, MSB, перенос проекта и точный
контракт допуска. Они не измеряют научную полезность модели и не запускают
обучение, реальные миссии или native SOAP.
