# Текущая цель APS

[Задача](tasks/2026-12-08-project-physics/task.md) · [Единый план](tasks/2026-12-08-project-physics/plan.md) · [Сверка с требованиями](tasks/2026-12-08-project-physics/log.md) · [Правила](WORKING_RULES.md)

После [разбора циклов импортов](tasks/2026-12-08-project-physics/goal-sloc.md#время-отказа-и-описание-прибора) и [согласования внешних зависимостей](../../external/ARCHITECTURE.md) завершить упрощение planner и backend по восьми направлениям goal-sloc. Сверять [замеры и оставшиеся зависимости](tasks/2026-12-08-project-physics/goal-sloc.md) с рабочим деревом. Затем выполнить изменения по [исследованию новых требований](tasks/2026-12-08-project-physics/research.md). В ходе правок запускать адресные проверки.

[Открытый случай S08](tasks/2026-12-08-project-physics/log.md#s08-в-code-server) вернётся в работу в конце функциональных изменений. На итоговой поставке провести полный прогон и отдельно обойти меню. Использовать [ручной маршрут](goal/CURRENT.md) и [девять опытов](goal/SCENARIOS.md).

Рабочая БД находится в `build/aps/aps.sqlite`, проекты в `build/aps/projects/<id>`. Для сравнения обучения есть `s06-graph-transformer` и `s07-decision-transformer`. Изменения вносить в личную копию.
