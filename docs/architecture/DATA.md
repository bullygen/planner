# Входы и результаты

| Объект | Содержание |
| --- | --- |
| `ScenarioSnapshot` | Эпоха, горизонт расчёта, выбранные модели и их параметры |
| `ObservationGoal` | Цель, длительность, окна, ресурсы и параметры действия |
| `ExperimentIntent` | Сценарий и набор целей, подаваемые на планирование |
| `ScheduleCandidate` | Размещённые действия, статус и нарушения |
| `TwinRunResult` | Выполненные действия, телеметрия, конечное состояние и обратная связь |
| `SyntheticDataset` | Записи измерений, массивы и происхождение данных |
| `ScienceEvaluation` | Оценённые параметры, показатели и единицы |
| `PlanEvaluation` | Расписание, исполнение и выбранная оценка одного варианта |
| `DataProduct` | Данные заданного формата, например каталог или протокол опыта |

Объекты переводятся в словари через `to_dict()` и восстанавливаются методом
`from_dict()` соответствующего класса. Для больших массивов применяются
ссылки на сохранённые данные. Не заменяйте неизвестную физическую величину
нулём: это меняет математический смысл задачи.

```python
from mission_planner.domain import ExperimentIntent
saved = intent.to_dict()
restored = ExperimentIntent.from_dict(saved)
```

## Python API

| Модуль | Определения в исходном коде |
| --- | --- |
| [domain.models](../../src/mission_planner/domain/models.py) | `Entity`, `TimeWindow`, `ArtifactRef`, `EngineSpec`, `EngineProfile`, `ScenarioSnapshot`, `ObservationGoal`, `Goals`, `ConstraintSpec`, `RoutineDefinition` и другие |
| [domain.data](../../src/mission_planner/domain/data.py) | `DataProduct`, `CandidateSearchResult` |
| [storage.payloads](../../src/mission_planner/storage/payloads.py) | `externalize`, `hydrate` |

Ссылка на модуль открывает исходное определение для сверки реализации.

[Навигация по руководству](../README.md) · [Примеры для блокнота](../TUTORIALS.md).
