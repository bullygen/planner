# L2 — построение расписания

Планировщик получает цели с длительностями, временными окнами и требованиями
к ресурсам. GDS размещает действия на временной сетке. Независимая проверка
расписания оценивает обязательные ограничения; для аппарата переходы
проверяются через выбранный физический двойник.

Вход: `ExperimentIntent`. Выход: `ScheduleCandidate` с действиями, статусом
и перечнем нарушений. `check` повторно проверяет план; `repair` строит новую
версию с учётом обратной связи или выбранного окна изменения.

Ограничения предшествования задают минимальный и, при необходимости,
максимальный промежуток между действиями. Мягкие предпочтения влияют на выбор
среди допустимых вариантов и не отменяют обязательные ограничения.

[Подключение GDS](optimization/gds.md) ·
[Замена алгоритма внешним L2](optimization/external.md) ·
[Действия аппарата](spacecraft/observations.md) · [Антенная сеть](antenna/network.md).

Наземная часть космической РСДБ описана отдельно:
[состав массива, интервалы участия и диапазоны станций](antenna/interferometer.md).

## Python API

| Модуль | Определения в исходном коде |
| --- | --- |
| [plugins.scheduler.optimization.gds_adapter](../../src/mission_planner/plugins/scheduler/optimization/gds_adapter.py) | `GdsScheduler` |
| [plugins.scheduler.checker](../../src/mission_planner/plugins/scheduler/checker.py) | `check_schedule` |
| [app.scheduling](../../src/mission_planner/app/scheduling.py) | `scheduler_contract`, `planning_engine`, `selected_scheduler`, `run_scheduler` |
| [domain.scheduling](../../src/mission_planner/domain/scheduling.py) | `checked_schedule_result` |
| [domain.precedence](../../src/mission_planner/domain/precedence.py) | `validate_precedence`, `precedence_satisfied`, `snapshot_precedences`, `block_precedences` |
| [domain.preferences](../../src/mission_planner/domain/preferences.py) | `Preference`, `bind_preference`, `soft_preferences`, `action_suitability`, `pair_suitability`, `preference_report` |

Ссылка на модуль открывает исходное определение для сверки реализации.

[Навигация по руководству](../README.md) · [Примеры для блокнота](../TUTORIALS.md).
