# Текущее состояние APS

19.11.2026. Полная [цель «Знания / Конструктор / Код»](../temporary/goal/TZ_FULL.md)
остаётся активной. G0/G1 завершены; G2 и G3 реализованы частично.
В новой матрице принято **0/45 предметных клиентских ячеек**.
Научные T/P/S/D и целевая поставка учитываются независимо.

## Что работает

- `src/planner` — отдельно устанавливаемая библиотека. `src/app` — приложение.
  Сохранены MSB, MissionPlanner, PipelineDefinition, ProjectStore/CAS,
  JobEnvelope/RunManifest, операции L1–L5 и replay. Скрытые сценарии не возвращены.
- `docs/planner` содержит техническое руководство/API/примеры; `docs/app` —
  приложение. `tests/planner` и `scripts/planner` отделены от app. Проверки
  приложения используют установленный planner wheel, без checkout библиотеки.
- Сервер: SQLite/PostgreSQL, Alembic, стабильные user IDs, сессии/scoped tokens,
  membership и права частей конфигурации, immutable revisions, fork защищённой
  исходной ветви, личные черновики, конфликты, единая очередь и events/SSE.
  RemotePlanner подаёт закреплённые задания в эту же очередь.
- Worker: закреплённые входы/окружение, отдельный offline process, проверенный
  collector, heartbeat staging, CPU/RAM reservations и release после stop proof.
  Signed Podman launcher имеет ledger, fencing и execution gate; его связь с
  queue/collector и реальная контейнерная изоляция ещё не приняты.
- [Конструктор](architecture/WORKBENCH.md) по `/workbench/`: React Flow, Dockview,
  каталог операций, инспектор, сохранение PipelineDefinition и выполнение через
  отдельный worker. Реальный браузер получил сохранённый результат и восстановил
  черновик. Прежний интерфейс остаётся на `/`.
- [Знания](architecture/KNOWLEDGE.md): Milkdown, Markdown/MathML, поиск,
  read-only контракты, Git-статьи проекта, личные черновики и трёхстороннее
  сравнение. Отдельный sync worker отправляет обычный push в review-ветвь,
  различает сохранение/доставку/ошибку/конфликт и не обходит hooks.
  Браузерный маршрут проверил редактирование, push, конфликт и переход в граф.

## Проверенные артефакты

Все пути в таблице относительны к `build/verification`.
Это собственные выполненные проверки, а не числа из исследовательских архивов.

| Срез | Доказательство |
| --- | --- |
| G0/G1 | `app/g0`, `app/g1/acceptance.json`: исходные commit/правки/импорты, 4585 тестов, 65 туториалов, 151 Markdown-пример, восемь численных baseline и provider wheels L1–L5 |
| Разделение проверок | `test-split/acceptance.json`: все 4694 случая сохранены; 4179 planner и 515 app прошли из отдельных consumers; минимальный venv и 15 private PostgreSQL случаев |
| Сервер G2 | `app/g2/{identity,remote,catalogue,offline,resources,staging,launcher}`: протоколы прав, очереди, закрепления входов, публикации, reservations и launcher |
| Конструктор G3 | `app/g3/route/acceptance.json`: настоящий browser → revision → queue → worker → result; TS/HTTP/runtime/package проверки и screenshots |
| Знания G3 | `app/g3/knowledge`: реальные Git commits/push/protection/outage/conflict, Milkdown/формулы/переход в граф; 14 installed случаев и 8 private PostgreSQL случаев |
| Совместимость новой миграции | `app/g3/knowledge/upgrade.json`: копия прежнего проекта перешла 0007→0008; результат идентичен, 25 предметных файлов не изменились |

Подготовлен API метаданных для следующих форм/связей: Annotated constraints,
defaults/required, типы/форматы/unit/frame/time scale и отдельный исход UNKNOWN.
19 связанных source и 19 installed проверок прошли в `app/g3/typed`.
Подключение этих возможностей к UI, библиотечных руководств/туториалов
к Knowledge и полной live синхронизации трёх пространств продолжается.

Последний app wheel — `app/g3/typed/consumer/wheels`; planner dependency —
`test-split/planner-consumer/wheels`. Web assets, locks, build manifest,
dependency inventory и NOTICE включены в app. Node нужен только при сборке.
Полные scientific dependencies consumers переиспользуют `.venv` через `.pth`;
чистый минимальный planner проверен отдельно. Контейнерные images/installer
этим не поставлены. Коммит завершения и итоговый выпуск не созданы.

## Открытая работа

Для G2 остаются интеграция launcher, foreign-runtime admission, disk/GPU
и целевая изоляция. Локально Podman отсутствовал в PATH, generic user namespace
probe получил EPERM; Podman-specific/target-server probes не выполнены.

Для G3–G7 остаются все предметные формы и типизированные порты, полная база
знаний/виджеты/внешний Git workflow, IDE и декларативный graph↔Python, RunScript,
MCP с реальным агентным клиентом, календарь edit/check/repair, диагностика GDS,
ресурсы/карты/орбиты, девять направлений и rootless local/server поставка.
Нормативные performance, backup/restore, GPU и научные gates не закрыты.

Все научные обязательства, включая космос–космос, внешнюю decision model
и параметризацию экрана, сохраняются. Номинальный проход не является научной
приёмкой. Внешние GDS/SOAP обходными реализациями не заменяются.

Текущая работа и процессы — [SESSION](../temporary/SESSION.md).
Подробные статусы и ограничения — [ACCEPTANCE](../temporary/goal/ACCEPTANCE.md).
[Python API](../planner/architecture/API.md) · [Проверки app](deployment/TESTING.md)
· [Проверки planner](../planner/deployment/TESTING.md).
