# Текущая цель APS

[Задача](tasks/2026-12-08-project-physics/task.md) · [Единый план](tasks/2026-12-08-project-physics/plan.md) · [Сверка с требованиями](tasks/2026-12-08-project-physics/log.md) · [Правила](WORKING_RULES.md)

Завершены [проход по импортам и упрощение planner и backend](tasks/2026-12-08-project-physics/goal-sloc.md#итог-прохода-перед-р1) и [согласование внешних зависимостей](../../external/ARCHITECTURE.md). Идёт этап Р1. После [переноса launcher, веб-клиента, миграций и очереди](tasks/2026-12-08-project-physics/log.md#р1-структура-исходников) осталось упорядочить 22 каталога с сохранением публичного API и загрузки прежних проектов. Сверяться с [исследованием новых требований](tasks/2026-12-08-project-physics/research.md). В ходе правок запускать адресные проверки.

[Открытый случай S08](tasks/2026-12-08-project-physics/log.md#s08-в-code-server) вернётся в работу в конце функциональных изменений. На итоговой поставке провести полный прогон и отдельно обойти меню. Использовать [ручной маршрут](goal/CURRENT.md) и [девять опытов](goal/SCENARIOS.md).

Рабочая БД находится в `build/aps/aps.sqlite`, проекты в `build/aps/projects/<id>`. Для сравнения обучения есть `s06-graph-transformer` и `s07-decision-transformer`. Изменения вносить в личную копию.
