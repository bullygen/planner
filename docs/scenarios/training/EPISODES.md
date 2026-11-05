# Учебная последовательность и её исходные данные

[Обучение](README.md) · [Паспорт датасета](DATASET_MANIFEST.md) · [Разбиение данных](DATA_PARTITIONS.md)

`planner.build_dataset(teachers, max_pairs_per_instance=64)` создаёт один
`training-episode` на сохранённый план и индексы для обучения. Операция доступна
в составе «Собрать датасет» в Training UI. Выполняйте полный pipeline на
вычислительном сервере. Чтение уже готовых записей не запускает solver или L3/L4:

```python
from mission_planner.plugins.training.storage import by_role, iter_records, read_json
from mission_planner.plugins.training.episode_contract import validate_episode
from mission_planner.plugins.training.episodes import unpack_masks

dataset = planner.project.get_item("имя-сохранённого-датасета")
row = next(iter(iter_records(planner, by_role(dataset, "episodes-index"))))
episode = validate_episode(read_json(planner, row["reference"]))
instance = read_json(planner, episode["instance_ref"])
masks = unpack_masks(episode["valid_action_masks"])
```

## Контракт episode (§11)

Формат — `planner-training-episode-1.0`. Поставляемая JSON Schema находится в
`plugins/training/schemas/training-episode-1.0.json`; дополнительные межполевые
условия проверяет `validate_episode`. Запись проверяется при сборке датасета и
перед преобразованием её данных в тензоры модели.

| Поле | Содержимое |
| --- | --- |
| `episode_id`, `instance_id`, `family_id`, `split` | Идентификаторы плана, исходной задачи и её раздела |
| `instance_ref`, `plan_ref`, `evaluation_ref` | Проверяемые по SHA-256 ссылки на исходные вход, план и дорогие labels; последняя может быть `null` |
| `generator` | `engine_id`, `engine_version`, `seed`, `parameters`, а также сохранённый паспорт `engine` |
| `plan` | Полный список действий, включая служебные переходы, которые не являются pointer targets |
| `initial_state` | Именованные признаки первого состояния decoder; отсутствующие значения — `null` |
| `state_trace_summary` | Значения и missing flags схемы `planning-graph-1.2` для каждого prefix |
| `action_goal_ids` | Порядок goal ID в исходном graph |
| `teacher_actions` | Индексы целей в хронологическом порядке и завершающий EOS |
| `valid_action_masks`, `policy_eligible` | Внешние ограничения на выбор и отдельный допуск teacher target в policy loss |
| `objective_vector_fast` | Сейчас только `duration_s`: максимальное время окончания действия от эпохи плана, в секундах |
| `simulation` | Фактические `success`, `final_state` и ссылка на исходный результат L3, либо `null` |
| `science_evaluation` | Ссылка на поле `science` исходного label, его `fidelity` и источники отдельных метрик, либо `null` |
| `metrics` | Быстрая длительность и только полученные конечные числовые objective/resource labels |
| `violations`, `provenance` | Сохранённые структурные и физические нарушения, область labels, схемы и полнота metadata |

`initial_state` имеет явно записанную область `decoder_features`. Это доступные
сети признаки, а не полная копия конфигурации физического прибора. Исходные
физические входы остаются в `instance_ref → intent.scenario.config`. Нулевой
заполнитель признака с missing flag `0` при чтении именованного состояния
превращается в `null`; он не становится измеренным нулём.

`objective_vector_fast` не включает результаты L4 и не заменяет объявленный
пользователем вектор научных целей. `duration_s` — существующий диагностический
признак, а не введённая скалярная оценка качества. Направления, единицы и
определения научных целей сохраняются отдельно в `objective_directions` и
`objective_definitions`.

Для нового GDS teacher сохраняются версия плагина, restart, `physical_checks`,
настройки GDS и выбранного профиля. Для neural on-policy generator версия
идентифицирует веса через `sha256`; сохраняются параметры collection/search.
Локальное возмущение добавляется в `parameters.perturbation`. Если у архивного
плана не записаны параметры или версия, соответствующее поле равно `null`, а
`provenance.generator_metadata` — `incomplete_archive`. Текущая установка не
используется как доказательство исторической версии.

## Блоки и решения L1

Дерево блоков, локальные правила и correspondence хранятся в общем planning
instance. `restore_plan` восстанавливает их вместе с действиями и повторяет
структурную проверку. Явное решение `block_starts_s` применяется той же общей
операцией размещения, что и в L2. Ошибка bounds/envelope/зафиксированного
прошлого остаётся отрицательным результатом; запись действий сохраняется.
Neural proposals в runtime и aggregation передают этот же контракт checker
и repair. Поэтому отсутствие поля blocks в записи действий не отменяет
ограничений instance. [Маски и границы физической проверки](NETWORK.md).

## Неизвестные и неудачные результаты

Без фактического результата L3 `simulation` и `simulation_success` равны
`null`. Сохранённый неуспех L3 даёт объект `simulation` с `success: false`.
Отклонение по структуре или ошибка до получения результата L3 сохраняются в
`simulation_summary` и исходном label; они не создают отрицательную физическую
метку. Ошибка L4 после завершённой L3 также не стирает факт выполнения L3.

Без L4 `science_evaluation` равно `null`. При наличии результата covariance,
изображения и подробный inference читаются по ссылке:

```python
from mission_planner.domain import ScienceEvaluation
from mission_planner.storage.payloads import hydrate

source = episode["science_evaluation"]
science = None
if source is not None:
    saved = read_json(planner, source["reference"])[source["field"]]
    science = hydrate(ScienceEvaluation.from_dict(saved), planner.artifact_store, planner.project.name)
```

Builder сверяет SHA-256 исходного instance, план и seed с provenance labels.
Instance ID не считается hash содержимого. Для сохранённых
измеренных states дополнительно требуется `state_goal_ids`: одинакового числа
строк недостаточно, порядок действий должен совпадать. Сборка новых episodes
из старых labels без этой привязки отвергается; нужные labels пересоздаются
на сервере. Уже сохранённые blobs не перезаписываются.

## Хранение prefix и масок (§9)

`label_sources`, `fast_labels`, `expensive_labels` и `robustness_ref` явно
разделяют быстрые оценки и результаты L3/L4. Их согласованность проверяется
до выделения tensors; [источники и правила объединения](LABELS.md) описаны
отдельно. Неизвестный физический исход не даёт ресурсных targets.

Instance и его static graph хранятся один раз. Episode содержит компактную
последовательность states/targets; `prefix-index` содержит только
`episode_id`, `step_index`, `split`. В него не копируются исходная задача,
план, научный результат или телеметрия. Teacher forcing передаёт целую
последовательность в модель за один вызов `episode_forward`.

Маски имеют lossless представление `{"shape": [T, N + 1], "bits": "base64..."}`:
порядок строк, младший бит первым, последний столбец — EOS. Здесь `N` — число
целей, `T` — число teacher actions вместе с EOS. Нулевой padding последнего
байта не является действием. Строки упаковываются последовательно; полная
матрица Python booleans и дополнительная двумерная numpy-копия не собираются.
При распаковке размер и кодировка проверяются **до** выделения массива.

Полная high-rate telemetry не входит в episode. SOAP raw artifacts сохраняются
исходной стадией для test/OOD, неуспехов и настроенной диагностической подвыборки.
Фактический input и паспорт native вызова сохраняются всегда;
поля описаны в [паспорте расчёта](EVALUATION.md#паспорт-расчёта-44).
Конкретное физическое содержание этих данных проверяется отдельно от формата.

## Ошибки и границы проверки

| Ошибка | Причина и действие |
| --- | --- |
| `TRAINING_EPISODE_INVALID` | Неполный JSON, неверные dimensions/EOS, противоречие plan/targets/mask/state/labels. Исправить источник либо пересобрать dataset на сервере |
| `TRAINING_EPISODE_SOURCE_MISMATCH` | Labels или состояния относятся к другой задаче, последовательности, seed или версии плана. Использовать соответствующие источники |
| `TRAINING_MASK_INVALID` | Неверные shape, размер base64, padding или неодинаковая ширина строк. Восстановить запись из исходных внешних масок |

`tests/training/test_training_episode_contract.py` использует готовые планы, состояния и
labels с подставным расчётом. Проверяются обязательные поля, смысл `null/false`,
ссылки и перенос проекта, повреждения масок до allocation, потоковая упаковка,
запись параметров teacher и один вызов модели на episode. Это подтверждает
контракт хранения и передачи, но не качество сети, точность L3 или ускорение
на реальном датасете.

Канонические физические поля planning instance, версии моделей и восстановление
порядка целей описаны в [INSTANCES.md](INSTANCES.md). `initial_state` такого входа
содержит заданные физические величины; одноимённое поле episode — только
именованные decoder features, с явной меткой области в provenance.
