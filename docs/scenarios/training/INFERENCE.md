# Публичный запрос L2

[Обучение](README.md) · [Сеть и признаки](NETWORK.md) · [Допуск модели](ADMISSION.md)

Формат `planner-inference-request-1.0` реализует §35 сценария Training.
Python принимает JSON-совместимый словарь через `infer_request`; существующая
MSB-операция `propose` принимает тот же словарь в аргументе `request` и сохраняет
`ScheduleCandidate`. Новых предметных MSB-сущностей, операций или HTTP-маршрутов
этот протокол не добавляет. В GUI запрос редактируется в JSON параметров `propose`
или соответствующего шага pipeline; поля имеют справку у места редактирования.

## Состав запроса

| Поле | Смысл |
| --- | --- |
| `schema_version` | `planner-inference-request-1.0` |
| `model_id` | `ModelContract.model_id` ровно одной записи реестра. Не имя файла, не выбор latest |
| `scenario` | Полный `ExperimentIntent.to_dict()`: snapshot, цели, decisions, seed и blocks. Один ScenarioSnapshot без целей недостаточен |
| `partial_plan` | Полные Action в порядке `(start_s, name)`, без повторов action/goal ID. Это уже заданный prefix, который нельзя переписать |
| `current_state` | Схема decoder features, context SHA-256 и словарь всех текущих признаков |
| `valid_action_mask` | Схема маски, тот же context SHA-256, порядок goal IDs и boolean-вектор целей плюс EOS |
| `search` | `mode=beam`, обязательные `beam_width`, `top_k` и необязательные явные квоты |
| `fallback` | Точный plugin ID классического solver, `on_ood`, `on_failure` |

JSON Schema запроса и ответа поставляются в wheel внутри
`plugins/training/schemas/planner-inference-request-1.0.json` и
`planner-inference-response-1.0.json`. Валидатор не обращается к сети.
Неизвестные верхние поля/параметры поиска и неконечные числа отклоняются.

## Вызов из Python и MSB

Пример использует уже открытый `planner`, готовый `intent` и установленную
обученную модель. Самостоятельно обучение, получение каталогов или настройку
аппаратуры он не выполняет. `make_context` строит признаки и внешнюю маску;
не загружает веса и не вызывает solver/L3.

```python
from mission_planner.plugins.training.inference_context import make_context
from mission_planner.plugins.training.inference_request import (
    infer_request, inference_response,
)

request = {
    "schema_version": "planner-inference-request-1.0",
    "model_id": "scheduler-v1",
    "scenario": intent.to_dict(),
    **make_context(planner, intent, partial_plan=[]),
    "search": {
        "mode": "beam", "beam_width": 32, "top_k": 8,
        "max_expansions": 4096, "max_repairs": 2,
    },
    "fallback": {"engine": "gds", "on_ood": True, "on_failure": True},
}

# JSON → JSON; не добавляет результат в проект.
response = infer_request(planner, request)

# Альтернативный сохраняемый вызов того же алгоритма:
candidate = planner.propose(intent, request=request)
response = inference_response(candidate)
```

Два последних вызова — альтернативы; выполнять оба для одного расчёта не нужно.
Для собственного прибора `fallback.engine` равен `spec.plugin_id` его
`training_domain.runtime_scheduler`. Несовпадение отклоняется до загрузки весов;
произвольный импорт или незаявленный solver по строке не выбирается.

При MSB-вызове `request.scenario` должен совпадать с объектом `intent`.
Одновременно задавать `request` и старые `model_entry/configuration` нельзя.
Старый интерфейс трёх режимов сохраняется; публичный формат §35 выбирает beam.

## Prefix, состояние и маска

Prefix фиксируется в `locked_actions`; существующая фиксация не перезаписывается.
Время текущего состояния не может предшествовать концу prefix или
`past_until_s`. Все уже зафиксированные действия до этого момента должны быть
включены в prefix. Декодер начинает с его индексов и текущего состояния, а не
строит прежние действия заново. После repair/fallback проверяются все поля
действий prefix и отсутствие добавленных действий в прошлом. Допустима только
служебная отметка solver `locked=true` для уже зафиксированного действия.

`current_state` имеет поля:

```json
{
  "schema_version": "planning-graph-1.2",
  "context_sha256": "SHA-256, сформированный make_context",
  "features": {"elapsed_s": 0, "remaining_s": 3600, "selected_fraction": 0}
}
```

Этот фрагмент сокращён: в действительном `features` нужны **все** `STATE_FEATURES`
схемы. Используйте `make_context`, чтобы получить полный словарь. Единицы
фиксированы схемой: время — s, температура — K, заряд — Ah, память — bytes,
топливо — kg, скорость вращения — rad/s, положение — km, скорость — km/s,
момент — N·m·s, запас elevation — deg; доли и quaternion безразмерны.
Неизвестные физические значения — `null`, из них формируются missing flags.
Время, оставшийся горизонт и доля выбранных целей сверяются с запросом.

Полученные извне значения можно передать как полный словарь
`make_context(..., features=values)`. Они поступают в policy и в value-прогноз
выбранного полного плана в соответствующей точке prefix. Для будущих точек
отсутствующая физика остаётся неизвестной, последнее измерение автоматически
не переносится вперёд. Исходное состояние с более ранним временем тоже не
выдаётся за измерение на новой границе `past_until_s`.

**Decoder state не является физическим checkpoint.** Физические начальные
условия, аппаратная модель и полная история содержатся в `scenario`/prefix;
произвольный feature-вектор не меняет их. Если изменилось реальное начальное
состояние прибора, нужно сначала создать согласованный intent через его
сценарный модуль. Полную динамику проверяет выбранный L3, в том числе для SOAP,
который не предоставляет произвольное восстановление native checkpoint.

Маска получается от установленного `hard_mask`. Порядок goal IDs, context hash
и все boolean-позиции запроса должны точно совпасть с заново полученной маской.
Порядок goal IDs входит в context hash и восстанавливает порядок целей после
сортировки ключей JSON при HTTP/queue/CAS; порядок ключей объекта не используется
как неявный словарь действий.
Её нельзя расширить нейросетью или использовать для неявного изменения ограничений.
Для нового ограничения измените intent и пересоздайте контекст. EOS разрешается
внешним адаптером; незавершённая ветвь не становится готовым планом.

## Бюджет и fallback

`beam_width`, `top_k`, `max_repairs` — целые от 1 до 256;
`max_nodes`, `max_steps`, `max_expansions` — целые от 1 до 100000.
`max_nodes` по умолчанию 20000, `max_repairs` — 1.
`max_steps` считает новые шаги после prefix, включая EOS; по умолчанию это
число оставшихся целей плюс один. Пропущенный `max_expansions` равен верхней
границе `beam_width × top_k × max_steps`. Если она больше 100000, запрос требует
явной меньшей квоты, а не обрезает её молча. Общий настраиваемый лимит RAM задания
действует независимо от этих квот.

`on_ood=true` разрешает классический fallback при OOD. `on_failure=true`
разрешает его при ошибке модели или отсутствии допустимого предложения после
repair. `false` в соответствующей ветви означает `MODEL_FALLBACK_DISABLED`;
продолжать работу недостоверной моделью нельзя. Ошибки самого solver и отмена
не превращаются в fallback. Допуск PRODUCTION и sandbox проверяются обычным
механизмом learned L2; JSON не обходит регистрацию и benchmark.

## Размер графа и validation

`validation_graph_size` в DatasetManifest и model contract содержит число
уникальных входов и минимальное/максимальное число узлов, рёбер и целей отдельно
по сценариям. Источник — только входы сохранённых validation episodes.
Повторные teacher attempts одного instance учитываются один раз; train,
test, OOD и исключённые episodes диапазон не расширяют. Нормировка признаков
по-прежнему строится только по train. Aggregation с новыми train episodes
сохраняет прежние validation-границы.

Контракт модели получает точную копию диапазона; регистрация сверяет её с
исходным DatasetManifest. В L1 и L2 размеры проверяются до создания NumPy
массивов признаков и вызова encoder/decoder. Границы включительные, допуск
для train features к размерам не применяется.

| Причина | Значение |
| --- | --- |
| `GRAPH_SIZE_INVALID` | Неверные списки узлов/рёбер/целей или несогласованные количества |
| `VALIDATION_GRAPH_SIZE_MISSING` | Нет диапазона для сценария; старый контракт не получает неограниченную область |
| `NODES_COUNT_OUTSIDE_VALIDATION` | Число узлов вне validation-границ |
| `EDGES_COUNT_OUTSIDE_VALIDATION` | Число рёбер вне validation-границ |
| `GOALS_COUNT_OUTSIDE_VALIDATION` | Число целей вне validation-границ |

OOD metadata сохраняет `graph_size.observed`, `graph_size.reference` и причины.
При раннем отказе `features_checked=false`, `score=null`: расстояние признаков
не вычислялось. L2 использует классический baseline, L1 сохраняет причины
`L1_INPUT_OOD`/`L1_CANDIDATE_OOD` и обычный optimizer. Запрет fallback в запросе
сохраняется. Финальная проверка L3 остаётся обязательной.

Это формальная проверка области размеров, а не вероятность отказа или полная
статистическая OOD-модель. Ensemble uncertainty и необычные patterns масок
ещё не реализованы. Контрактные проверки `tests/training/test_graph_size_ood.py`
используют заданные графы и подставные движки, без обучения и физического прогона.

## Ответ и сохранение

Ответ содержит полный `plan`, его `status`, `model_predictions`,
`search_statistics`, `ood`, `repair`, `final_validation_required=true`.
Дополнительно сохраняются schema version, request hash, schedule hash,
model ID и hash весов. Unknown predictions после fallback — пустой словарь;
неизвестный OOD score — `null`. Предсказанная probability или objective не
становится фактическим результатом L3/L4.

В `ScheduleCandidate` действия хранятся один раз. В
`diagnostics.inference_response_metadata` находятся только метаданные;
`inference_response(candidate)` собирает полный JSON при запросе. После ручного
изменения плана/snapshot его hash не совпадает, и функция выдаёт
`INFERENCE_RESPONSE_STALE` вместо старых прогнозов для нового решения.
Метаданные сохраняются и переносятся обычными средствами проекта.

Короткие проверки `test_training_inference_request.py` используют два действия,
буквальную сеть и подставной классический solver. Проверяются передача текущего
состояния, masks, неизменность prefix, fallback, MSB и сохранение. Native SOAP,
реальные миссии и обучение здесь не выполняются. Публичный протокол L1 (§36) описан отдельно: [отбор кандидатов](OUTER_INFERENCE.md).
