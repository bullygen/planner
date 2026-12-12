# Состояние работы

**Прошлая поставка прошла 24 из 24 локальных проверок.** [Протокол этой поставки](tasks/local-acceptance/log.md). Для редакции API с физическими файлами в IDE результаты ведутся отдельно по [пунктам владельца](tasks/2026-12-08-project-physics/log.md#состояние-по-номерам-уточнённой-цели).

**Текущее направление — ручная E2E-проверка на рабочей машине.** Выберите [пользовательский маршрут](goal/CURRENT.md) и при необходимости [предметный опыт](goal/SCENARIOS.md). Для фактического прогона заведите задачу по [шаблону](tasks/TEMPLATE.md). В журнале фиксируйте версию, действие и наблюдение.

## Последние задачи

- [Исследование новых задач APS](tasks/2026-12-12-ricing/task.md) для [общего плана](tasks/2026-12-08-project-physics/plan.md).
- [Физические исходники проекта, конструктор и диагностика](tasks/2026-12-08-project-physics/task.md), [план и проверки](tasks/2026-12-08-project-physics/plan.md).
- [Python API для девяти опытов](tasks/2026-12-08-python-api/task.md).

- [Язык APS, конструктор и расписание по каталогу](tasks/2026-12-08-planner-workbench/task.md).

- [Регистрация, code-server и девять сценариев в Docker](tasks/2026-12-07-workbench/task.md), [Аудит кликов](tasks/2026-12-07-workbench/audit.md), [План на согласование](tasks/2026-12-07-workbench/plan-optimization.md).

- [Первый запуск и остановка локального APS](tasks/2026-12-07-container-launch/task.md), [Проверка контейнера](tasks/2026-12-07-container-launch/log.md).
- [Обновление контейнера APS из GitHub](tasks/2026-12-07-container-update/task.md), [Проверка Docker и PPWMS](tasks/2026-12-07-container-update/log.md).
- [Отбор ручных маршрутов и Red/Green](tasks/2026-12-06-manual-e2e/task.md), [Результаты проверки документов](tasks/2026-12-06-manual-e2e/log.md).
- [Настройка передачи задач между субагентами](tasks/2026-12-06-agent-workflow/task.md), [Журнал проверок](tasks/2026-12-06-agent-workflow/log.md).

Рабочая БД находится в `build/aps/aps.sqlite`, каталоги проектов — в `build/aps/projects/<id>`. Для просмотра результатов обучения доступны сохранённые проекты `s06-graph-transformer` и `s07-decision-transformer`. Изменения выполняйте в личном варианте проекта.
