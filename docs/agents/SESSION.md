# Текущая цель APS

[Задача](tasks/2026-12-08-project-physics/task.md) · [Единый план](tasks/2026-12-08-project-physics/plan.md) · [Сверка с требованиями](tasks/2026-12-08-project-physics/log.md) · [Правила](WORKING_RULES.md)

Завершены [проход по импортам и упрощение planner и backend](tasks/2026-12-08-project-physics/goal-sloc.md#итог-прохода-перед-р1) и [согласование внешних зависимостей](../../external/ARCHITECTURE.md). [Структура src](tasks/2026-12-08-project-physics/log.md#р1-итог) проверена. Проверены [локальное перепланирование в подокне «Расписание»](tasks/2026-12-08-project-physics/research-science.md#как-теперь-работать-в-aps) и [условия наблюдений](tasks/2026-12-08-project-physics/research-science.md#и1-где-формируется-пригодность). Проверены [переменные и метрики L1](tasks/2026-12-08-project-physics/research-eda.md#и3-границы-l1). Следующий шаг — Р4. Отделить API мира от моделей приборов. Сверяться с [исследованием новых требований](tasks/2026-12-08-project-physics/research.md). В ходе правок запускать адресные проверки.

[Открытый случай S08](tasks/2026-12-08-project-physics/log.md#s08-в-code-server) вернётся в работу в конце функциональных изменений. На итоговой поставке провести полный прогон и отдельно обойти меню. Использовать [ручной маршрут](goal/CURRENT.md) и [девять опытов](goal/SCENARIOS.md).

Рабочая БД находится в `build/aps/aps.sqlite`, проекты в `build/aps/projects/<id>`. Для сравнения обучения есть `s06-graph-transformer` и `s07-decision-transformer`. Изменения вносить в личную копию.
