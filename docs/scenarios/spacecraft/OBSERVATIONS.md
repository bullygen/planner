# Контракт и статусы наблюдений КА

Требования [vision_spacecraft §§4–5](../../sources/requirements/vision_spacecraft.md)
представлены через общую `ObservationGoal`, её `parameters`, каталог снимка
и результаты L2–L4. Отдельного класса `ObservationIntent` или операции MSB
для КА нет. Сценарные имена и проекция находятся в
`scenarios/spacecraft/spacecraft_observations.py`, привязка предикатов — в
`scenarios/spacecraft/spacecraft_predicates.py`; L2 проверяет их через GDS/checker.

## Просмотр

В веб-интерфейсе выберите задачу, расписание, результат L3 или полную оценку
КА. На вкладке **Наблюдения** нажмите **Показать наблюдения**. Таблица читает
сохранённую версию; кнопка не запускает расчёт. В каждой строке можно открыть
контракт. Для новой версии повторите проверку L2 и моделирование L3.

Python использует тот же зарегистрированный шаг:

```python
report = planner.run_task(saved_object, task="spacecraft_observations",
                          offset=0, limit=100)
```

Общий авторизованный GET API:
`/api/projects/{project}/objects/{object}/tasks/spacecraft_observations?offset=0&limit=100`.
Формат ответа — `spacecraft-observations-1.0`. Размер страницы от 1 до 100;
`total`, `offset`, `limit` задают переход к следующей странице. Представление
не загружает вынесенные telemetry, изображения или covariance. Полная
траектория наведения остаётся в параметрах цели; строка содержит её имя и
число отсчётов. Отложенный ответ не меняет панель уже выбранного другого объекта.

Учебный Python-пример без симулятора: [37_observation_contracts.py](../../../tutorials/spacecraft/37_observation_contracts.py).

## Поля контракта

| Поле представления | Сохранённый источник |
| --- | --- |
| `id`, `target_id`, `obs_type.name` | Имя, источник и `kind` общей цели |
| `coords.ra/dec/frame` | Запись `scenario.config.sources` либо калибровочного каталога для `target_id`; радианы ICRF |
| `coords.scan.kwargs` | Параметры БКНА или ссылка на `attitude_trajectory` КА |
| `instrument` | `parameters.instrument`, включая заданные частоту, полосу, фильтр и группы приёмников |
| `object.history_ref` | `parameters.object_history_ref` либо `history_ref` источника |
| `resources` | Явные эксклюзивные ресурсы цели |
| `interval` | Требуемая экспозиция, допустимые окна, фактическое размещение и флаги контракта |
| `memory` | Явные `storage_policy` и `estimated_bytes` из контракта |
| `value` | Отдельные `scientific_value`, `urgency`, solver priority и `completion_fraction` из связанного L4 |
| `predicates` | Группы ссылок на `ConstraintSpec` |

Начало/конец задаются в SI-секундах от `epoch_utc`. Поля, для которых входных
данных нет, имеют `null`: интерфейс не придумывает частоту, историю или объём.
`memory.estimated_bytes` — объявленная оценка объёма; фактическую запись и
заполнение памяти рассчитывает ресурсная модель L3 по `recording_streams`.
Флаг `flag_is_slew_needed` сохраняет требование автора контракта; реальный
переход определяется ориентацией и проверяется L3 независимо от этого флага.

## Предикаты и ограничения L2

`contract.predicates` содержит группы `env`, `spacecraft`, `science`,
`obs_other`, `urgency`, `other`. Их элементы — **имена существующих
ConstraintSpec**. Определения находятся в `scenario.config.constraints`
либо `PlanNode.constraints`. Группа не меняет жёсткость правила: её задаёт
`ConstraintSpec.kind`.

Пример явного временного требования и независимого предпочтения:

```python
contract["predicates"] = {"env": ["after-contact"], "science": ["preferred-start"]}
scenario.config["constraints"] = [
    {"name": "after-contact", "kind": "hard", "approval_state": "released",
     "units": {"start": "s", "duration": "s"},
     "expression": {"kind": "formula", "goal_ids": ["observe-source-1"],
                    "source": "start >= 2400"}},
    {"name": "preferred-start", "kind": "soft", "approval_state": "released",
     "units": {"suitability": "1"},
     "expression": {"kind": "formula", "goal_ids": ["observe-source-1"],
                    "source": "start <= 3600", "unsatisfied_suitability": 0.5}},
]
```

Числа в примере — явно выбранные пользователем временные границы и
предпочтение, а не физический закон или автоматически подобранные веса.
Общие контракты [hard constraints](../../planning/HARD_CONSTRAINTS.md) и
[soft constraints](../../planning/SOFT_CONSTRAINTS.md) определяют допустимую
грамматику, единицы и исполнение. Поддержаны `formula`, мягкая `suitability`
и отношения `precedence`. Для каждого имени должен существовать ровно один
применимый к этой цели формальный контракт. Ошибочные группы, неизвестные,
чужие и неоднозначные ссылки отклоняются до выделения native сетки GDS;
ручной план с такой ошибкой также не проходит checker.

В блоке используются local goal IDs; `BlockPlacement.goal_map` связывает
их с целями плана. При переносе шаблона сохраняйте сами определения в
`PlanNode.constraints`: одно имя в `parameters.predicates` не переносит
правило из снимка исходной миссии. Повторные вставки шаблона разрешены,
если имена правил однозначны внутри области соответствующей цели.
В причинном участке `predicate_scope` делит ссылки каждой группы на `active`
и `deferred`: например, soft пара с будущим наблюдением пока не вычисляется.
Её определение и область сохранены, а после включения второй цели правило
снова исполняется L2. Удаление действующего ограничения или расхождение с
сохранённым контекстом отклоняются. `completion_fraction` известна только
при наличии соответствующего результата L4; одна метка L2 её не создаёт.

Физические зависимости от динамического состояния проверяет L3; запись
правила в группу `spacecraft` сама по себе не реализует модель аппарата.

## Вычисляемые статусы

| Статус | Условие |
| --- | --- |
| `PENDING` | Заявка, черновик или расписание с устаревшим подтверждением L2 |
| `FEASIBLE` | Цель размещена, проверка L2 соответствует хешу текущего плана |
| `FEASIBLE_WITH_REPAIR` | То же, с действующим подтверждением вызова repair для этой версии плана |
| `BLOCKED` | План не прошёл проверку либо обязательная цель не размещена |
| `LOCKED` | Действие помечено locked или относится к зафиксированному прошлому |
| `COMPLETED` | L3 подтвердил требуемую экспозицию либо связанный результат L4 подтвердил completion |
| `FAILED` | Размещённая цель не исполнена полностью или L4 не подтвердил completion |
| `SKIPPED` | Допустимая optional цель не размещена |

`checks` отдельно показывает `l2_checked`, `l3_validated`, `locked`,
`repair_applied` и стадию `intent/schedule/execution/science`. `LOCKED`
означает запрет редактирования и может относиться к ещё непроверенному
плану. `FEASIBLE` после структурной проверки не разрешает физическое
исполнение: перед ним нужна L3 validation.

Подтверждение repair относится ко всему результирующему расписанию и не
утверждает, что изменилось каждое наблюдение. После правки и обычного check
старое подтверждение repair не применяется. Сведения L3/L4 должны относиться
к той же версии плана. Неполный прогноз L3 сохраняет уже исполненные цели;
успех одного наблюдения не превращает неуспешный rollout в успешный.
Для Single Dish L4 здесь остаётся явно обозначенным completion proxy;
статус `COMPLETED` не подтверждает неизвестные SNR или Fisher information.
