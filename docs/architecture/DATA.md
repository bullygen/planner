# Объекты опыта: входы, исполнение и научные результаты

Один расчёт проходит через несколько представлений одной задачи. Сначала
задаются цели и физические условия, затем появляются времена действий,
после исполнения — фактические состояния и пригодные наблюдения, после
обработки — оценки параметров. Разделение объектов позволяет вернуться
к нужной стадии и понять, какое утверждение подтверждает каждый результат.

Объекты находятся в `mission_planner.domain`. Они используют общие правила
сохранения MSB; содержимое физических параметров определяют предметные
модули. Создание корректного объекта данных не запускает симулятор.

| Объект | Вопрос, на который он отвечает |
| --- | --- |
| `ScenarioSnapshot` | При каких физических условиях и с какими моделями выполняется опыт? |
| `ObservationGoal`, `Goals` | Что нужно наблюдать или выполнить? |
| `ExperimentIntent` | Какой набор целей и решений подаётся на планирование? |
| `Action`, `ScheduleCandidate` | Какие действия размещены во времени и что известно об их допустимости? |
| `TwinRunResult` | Что исполнила выбранная модель и какие состояния получила? |
| `SyntheticDataset` | Какие измерения доступны для научного оценивания? |
| `ScienceEvaluation` | Какие величины оценены, с какой точностью и при каких допущениях? |
| `PlanEvaluation` | Каков общий результат одного варианта по выбранным критериям? |
| `DataProduct` | Какие входные или производные данные определённого формата сохранены? |
| `ArtifactRef` | Где лежит вынесенный файл и как проверить его целостность? |

## Время и `TimeWindow`

Внутри сценария время отсчитывается в SI-секундах от `epoch_utc`. Эпоха
записывается строкой ISO с явным UTC (`Z` или `+00:00`). `horizon_s` задаёт
длительность всего расчёта, `time_quantum_s` — шаг сетки планирования.
Их согласованность проверяется условием

$$
0<\Delta t_{\mathrm{grid}}\leq T_{\mathrm{horizon}}<\infty.
$$

Квант планирования не обязательно совпадает с шагом физического интегратора
или шагом выходной телеметрии. Их задают соответствующие модели. Для
преобразования календарной эпохи в научные шкалы времени используются
[функции времени и координат](../physics/astrometry/coordinates.md).

`TimeWindow(name=..., start_s=..., end_s=...)` — полуоткрытое окно:

$$
0\leq t_{\mathrm{start}}<t_{\mathrm{end}},\qquad
 t\in[t_{\mathrm{start}},t_{\mathrm{end}}).
$$

Пустое окно запрещено. У действия длительность положительна, а
`Action.get_end_s()` возвращает сумму начала и длительности. Два действия
могут касаться границами без временного пересечения; возможность выполнить
физический переход между ними проверяется отдельно.

<!-- example: runnable observation_goal_and_action -->
```python
from mission_planner.domain import Action, Goals, ObservationGoal, TimeWindow

window = TimeWindow(name='allowed-time', start_s=10, end_s=50)
goal = ObservationGoal(name='observe-source', target_id='source-1',
    kind='science_scan', duration_s=10, windows=[window],
    resources=['station-a', 'station-b'], priority=1, optional=False)
goals = Goals(name='requested-observations')
goals.add(goal)
action = Action(name='scan-1', goal_id=goal.name, kind=goal.kind,
    target_id=goal.target_id, start_s=20, duration_s=10,
    resources=list(goal.resources))
assert goals.get('observe-source').duration_s == 10
assert action.get_end_s() == 30
```

Это пример описания цели и размещения. Он не объявляет, что источник виден
или станции успели навестись: для таких утверждений нужен сценарий с
физическими входами и его проверка L2/L3.

## `ScenarioSnapshot` и `EngineProfile`

Снимок содержит `scenario`, `epoch_utc`, `horizon_s`, `time_quantum_s`,
`profile` и `config`. `scenario` — имя поддерживаемого семейства задач,
например `antennaarray`. `config` хранит каталог, приборные параметры,
начальные состояния, ограничения и определения критериев. Наличие
произвольного ключа в `config` не означает, что выбранная модель его читает.

`frame` обозначает систему координат, `time_scale` в этом общем формате
равен `UTC`, `seed` задаёт воспроизводимое случайное зерно. Поле
`sandbox=True` допускает исследовательские входы. Значение `False`
включает дополнительные проверки; само по себе оно не удостоверяет данные.

Профиль выбирает зарегистрированные модели по идентификаторам:

| Поле `EngineProfile` | Роль |
| --- | --- |
| `outer` | Поиск параметров опыта, L1 |
| `scheduler` | Построение расписания, L2 |
| `twin` | Модель физического исполнения, L3 |
| `observation` | Получение измерений из исполнения, L4 |
| `science` | Оценивание по измерениям, L4 |
| `config` | Дополнительные настройки профиля |

Профиль не содержит путь к произвольному Python-коду. Поддержку сочетания
сценария и моделей проверяет реестр установленного приложения. Поэтому
удобнее начинать с фабрики нужного сценария, а не копировать профиль
космического аппарата в наземную сеть.

`EngineSpec` описывает уже зарегистрированную реализацию: роль, ID,
версию, поддерживаемые сценарии и `capabilities`. Список доступных реализаций
возвращает `planner.get_catalogue()['engines']`. Отсутствующая возможность
не считается поддерживаемой по умолчанию.

## Цели и `ExperimentIntent`

У `ObservationGoal` есть отдельные имена: `name` идентифицирует цель
планирования, `target_id` — объект наблюдения в каталоге. Две цели могут
ссылаться на один источник, например для повторных посещений.

`duration_s` задаёт требуемую длительность, `windows` — допустимые окна,
`resources` — имена используемых ресурсов. `optional=True` позволяет
планировщику пропустить цель. `priority` — неотрицательный приоритет
планирования; он не является потоком, отношением сигнал/шум или научной
информацией. Физические настройки находятся в `parameters` и проверяются
предметным модулем.

`Goals` — именованная коллекция. Для добавления используется `add(goal)`,
для чтения по имени — `get(name)`, для перебора — `get_items()`.

`ExperimentIntent` объединяет снимок сценария и `goals`. Его `decisions`
хранит решения внешнего поиска, `initial_schedule` — начальное приближение
расписания, `blocks` — размещения составных блоков. Исходное приближение
не является доказательством допустимости. Локальные времена вложенного
`PlanNode` отсчитываются от начала узла; `BlockPlacement` переводит их
в общую ось времени и сохраняет соответствие имён целей и действий.

## Сохранить, восстановить и создать независимую копию

У общих объектов есть `to_dict()`, `from_dict()`, `clone()` и `fingerprint()`.
`to_dict()` содержит сведения о типах вложенных объектов. Для записи в
обычный JSON используйте стандартные `json.dumps` и `json.loads`, затем
вызовите `from_dict` нужного класса. Не удаляйте служебные поля из сохранённого
словаря вручную.

<!-- example: runnable intent_json_roundtrip -->
```python
import json
from mission_planner.domain import ExperimentIntent
from mission_planner.scenarios.antenna.antennaarray import demo_intent

original = demo_intent(scan_count=1)
saved = json.dumps(original.to_dict(), ensure_ascii=False)
restored = ExperimentIntent.from_dict(json.loads(saved))
assert restored.to_dict() == original.to_dict()

changed = restored.clone()
changed.goals.get_items()[0].priority = 2
assert original.goals.get_items()[0].priority == 1
assert changed.fingerprint() != original.fingerprint()
```

`fingerprint()` нужен программам для сравнения содержимого и происхождения.
Для чтения руководства не требуется разбирать его значение. Совпадение
отпечатков подтверждает совпадение данных в принятом формате, а не физическую
правильность этих данных.

## `ScheduleCandidate` — расписание и его проверка

`actions` содержит размещённые действия, `scenario` и `goals` — исходные
условия и цели. Каждое `Action.goal_id` связывает действие с целью, а
`Action.name` позволяет редактировать конкретное размещение. `locked`
защищает запись от обычной правки и перепланирования.

| `status` | Как интерпретировать |
| --- | --- |
| `DRAFT` | Непроверенный вариант, в том числе после редактирования |
| `FEASIBLE` | Допустимость подтверждена выполненной проверкой; её уровень нужно читать в `diagnostics` |
| `INFEASIBLE` | Проверка обнаружила нарушения |
| `PARTIAL` | Частичный результат; не равнозначен полному выполнению программы |
| `TIMEOUT` | Расчёт завершился по времени; не доказана неразрешимость задачи |

`violations` хранит причины, `diagnostics` — сведения о поиске и уровне
проверки, `state_trace` — рассчитанную последовательность состояний.
`repaired_decisions` содержит решения, фактически реализованные после
построения или исправления расписания.

Подтверждение `checked_hash` связано с содержимым сценария, целей, действий
и блоков. Присваивание `status='FEASIBLE'` вручную не создаёт подтверждения.
После правки используйте `planner.check(...)`; для изменения сохранённого
плана — `planner.edit(...)`, который создаёт новый черновик.
`require_checked(schedule)` отклоняет неподтверждённое или изменённое
расписание с `PLAN_RECHECK_REQUIRED`.

## `TwinRunResult` — результат физического исполнения

Объект содержит конкретное расписание, `success`, `executed_actions`,
`telemetry`, `telemetry_units`, `final_state` и `feedback`.
При неудаче полезный выполненный фрагмент может сохраняться. Научный модуль
должен использовать пригодные выполненные действия, а не весь исходный
список желаемых наблюдений.

`telemetry` — строки с временами и измеренными полями; их формат зависит
от модели. Единицы объявляет `telemetry_units`. `metrics` и `metric_units`
аналогично описывают сводные показатели. Не выводите единицу по имени
столбца, если её не объявила модель.

`final_state` — итоговое доступное состояние, а не произвольная точка
внутренней памяти симулятора, из которой гарантированно можно продолжить
интегрирование. `feedback` имеет тип `DynamicConstraintFeedback` и содержит
нарушения, фактические длительности, ресурсные профили и предложения для
повторного планирования.

Каждый `Violation` содержит `code`, `message`, затронутые `activity_ids`,
при необходимости `time_range`, `observed` и `limit`. `severity='unknown'`
означает недостаток подтверждения; это не то же самое, что выполненное
ограничение с нулевым запасом.

Следующий пример получает настоящее исполнение небольшого сценария
наземной сети и читает вложенные объекты результата:

<!-- example: runnable evaluation_data_layers -->
```python
from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import MissionProject
from mission_planner.scenarios.antenna.antennaarray import demo_intent

intent = demo_intent(scan_count=1)
project = MissionProject(name='data-layers')
project.add_item(intent)
result = MissionPlanner(project).evaluate(intent)
assert result.feasible
assert result.schedule.status == 'FEASIBLE'
assert result.twin.success
print('Запланировано действий:', len(result.schedule.actions))
print('Выполнено действий:', len(result.twin.executed_actions))
print('Поля телеметрии с единицами:', result.twin.telemetry_units)
print('Критерии и единицы:', result.objectives, result.objective_units)
```

## `SyntheticDataset` и `ScienceEvaluation`

В `SyntheticDataset.records` находятся записи измерений, в `arrays` —
матрицы чувствительности, ковариации и другие массивы выбранного генератора.
`scenario` фиксирует научные настройки, `schedule_hash` связывает набор с
расписанием. Для журналов доставки этот же общий тип хранит продукты и
поступления: предметный смысл определяется форматом модуля.

`SyntheticDataset` не проверяет физические уравнения по одному наличию
полей. Согласованность размерностей, единиц и происхождения повторно
проверяет соответствующий научный потребитель.

`ScienceEvaluation.metrics` содержит показатели, `metric_units` — их
единицы, `inference` — оценённые параметры, ковариации, изображения или
подробную диагностику. `fidelity`, `applicability` и `provenance` описывают
модель, ограничения и происхождение результата. Метка точной модели сама
по себе не меняет вычислительный метод.

Неизвестная точность представляется `None` или отсутствующим показателем
с диагностикой модуля. Нулевая дисперсия означала бы точное знание параметра
и потому не подходит для обозначения отсутствующих данных. В частности,
обязательно различайте конечную апостериорную ошибку с явным prior и
определимость по одним наблюдениям — [пример ПВЗ](../L4_science/astrometry/eop.md).

## `PlanEvaluation` — общий результат варианта

`schedule` обязателен; `twin` и `science` могут быть `None`, если соответствующая
стадия не дала результата или не выполнялась. `feasible` относится к
проверенной цепочке с её уровнем физической модели. Дополнительные
границы подтверждения остаются во вложенных объектах.

`objectives` — вектор явно выбранных критериев, `objective_units` —
единицы каждого критерия. Отдельные показатели не складываются автоматически
в один «балл качества». `objective_uncertainty` и `robustness` содержат
неопределённость или проверки устойчивости только когда они действительно
рассчитаны. Пустой словарь не означает нулевую неопределённость или
подтверждённую надёжность.

## `DataProduct` — данные определённого формата

Конструктор принимает `name`, непустой `format_id`, словарь `data`,
необязательные `data_schema`, `artifacts` и `provenance`.
`data_schema` использует JSON Schema Draft 2020-12. Внешние ссылки схемы
не загружаются через сеть. Проверка формы не заменяет физическую проверку
потребляющего модуля: например, схема числового массива ещё не проверяет
положительную определённость ковариации.

<!-- example: runnable scientific_data_product -->
```python
from mission_planner.domain import DataProduct

product = DataProduct(name='laboratory-readings', format_id='laboratory-readings-1.0',
    data={'unit': 'Jy', 'readings': [1.2, 1.5, 1.4]},
    data_schema={
        'type': 'object', 'required': ['unit', 'readings'], 'additionalProperties': False,
        'properties': {
            'unit': {'const': 'Jy'},
            'readings': {'type': 'array', 'items': {'type': 'number'}},
        },
    },
    provenance={'source_kind': 'synthetic', 'source_ref': 'declared-example'})
restored = DataProduct.from_dict(product.to_dict())
assert restored.data == product.data
print(restored.format_id, restored.data['unit'])
```

`format_id` — имя формата, а не имя Python-класса из пользовательского файла.
Новый научный формат можно хранить тем же общим объектом; его обработчик
определяет обязательные поля и дополнительные проверки. Примеры:
[паспорт параметров](../physics/parameters.md), каталог источников или
описание эксперимента.

## Большие поля: `ArtifactRef`, `externalize`, `hydrate`

Большая телеметрия и матрицы могут храниться отдельными файлами внутри
проекта. `ArtifactRef` содержит `relative_path`, служебный отпечаток,
`size_bytes`, `media_type` и `role`. Относительный путь относится к
хранилищу проекта, а не к текущей рабочей папке блокнота. Ссылку обычно
создаёт `ProjectStore.put_artifact` или `put_artifact_file`.

```python
externalize(entity, store, project_id, *, threshold_bytes=256 * 1024)
hydrate(entity, store, project_id)
planner.materialize(entity)
```

`externalize` возвращает облегчённую копию: достаточно большие непустые
поля записываются в проект, а в `payload_refs` появляются ссылки. Среди
предусмотренных полей — `TwinRunResult.telemetry`, `SyntheticDataset.arrays`
и `records`, `ScienceEvaluation.inference`, а также некоторые поля других
результатов. Порог задаётся целым неотрицательным числом байтов сериализованного
поля. Порог ноль удобен для короткого примера.

В собственном структурированном словаре можно объявить `content_fields` —
список выносимых полей. Такие ссылки сохраняются рядом с полями этого
словаря. JSON-схемы обрабатываются как описания, а не как данные для выноса.

`hydrate` восстанавливает копию, проверяя целостность каждого файла.
В обычном приложении используйте `planner.materialize`: он знает хранилище
и имя проекта. Пустое поле при наличии ссылки не означает, что измерений
не было. Сначала необходимо материализовать объект.

<!-- example: runnable externalized_scientific_data -->
```python
from tempfile import TemporaryDirectory
from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import DataProduct
from mission_planner.domain.content import content_identity
from mission_planner.storage.local_project_store import ProjectStore
from mission_planner.storage.payloads import externalize

with TemporaryDirectory() as temporary:
    store = ProjectStore(temporary)
    project = store.create('large-data-example')
    planner = MissionPlanner(project, artifact_store=store)
    original = DataProduct(name='readings', format_id='laboratory-1.0',
        data={'content_fields': ['readings'], 'unit': 'Jy', 'readings': [1.2, 1.5, 1.4]})
    compact = externalize(original, store, project.name, threshold_bytes=0)
    assert compact.data['readings'] == []
    assert 'readings' in compact.data['payload_refs']
    restored = planner.materialize(compact)
    assert restored.data == original.data
    assert content_identity(compact.to_dict()) == content_identity(original.to_dict())
```

Пример использует временный проект и удаляет его после выхода из блока.
Для постоянного проекта порядок создания, сохранения, экспорта и чтения
описан в [главе о хранении](STORAGE.md).

Исходники: [основные объекты](../../src/mission_planner/domain/models.py),
[формат DataProduct](../../src/mission_planner/domain/data.py),
[проверка версии расписания](../../src/mission_planner/domain/plans.py),
[вынесение и чтение больших полей](../../src/mission_planner/storage/payloads.py).
