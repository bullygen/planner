# Текущее состояние APS

20.11.2026. Полная [цель «Знания / Конструктор / Код»](../temporary/goal/TZ_FULL.md)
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
- [Справочник и контекст](architecture/REFERENCE.md): книги planner/app,
  полные туториалы, исходники установленного planner, разрешённые объекты,
  поля/блоки/движки и сохранённые запуски. SSE обновляет принятые данные.
- [Формы и связи](architecture/WORKBENCH.md): пять InputForm и схемы параметров
  RJSF/Ajv без генерации кода в браузере. Основные порты показывают metadata;
  серверная проверка различает COMPATIBLE/INCOMPATIBLE/UNKNOWN, читает разрешённую
  ревизию входа, не преобразует единицы и не выполняет модели.
- Запуск: выбор утверждённого окружения и бюджета действующей политики,
  сохранение неподтверждённой заявки, повтор с прежним ключом и восстановление
  по серверному receipt. Оператор запускает принятый граф без edit;
  переключение графов сохраняет несохранённые схемы в черновиках вкладки.
- [Предметные поля](architecture/FORMS.md): ссылки внутри ввода/проекта,
  описания объектов и состояний, единицы, варианты условий, словари Goals,
  пути параметров L1 и режимы модулей. Конфигурация копируется в новую версию
  с происхождением; предыдущие формы сохраняются в черновиках вкладки.
- Полоса панелей в стиле VS Code: объекты, настройки, запуск и выполнение;
  изменение размера, закрепление/скрытие, локальный Inter и плоские формы.
  Звёздочки убраны, обязательная валидация сохранена.
- [Мир и модели на доске](architecture/WORLD_BOARD.md): отдельные компоненты,
  входы двойников, размещения и связи; редактирование через те же DataProduct.
  Видимая цепочка bind/compile/L2/L3 остаётся обычной PipelineDefinition.
- [Декларативный Python](architecture/SOURCE.md): LibCST-проекция графа,
  SourceMap, комментарии и соседний код, CAS sidecar в атомарной ревизии,
  защищённый HTTP-приём с сохранением ошибочного черновика. Исходник связан
  с манифестом запуска. В пространстве «Код» работает просмотр и переход к
  блоку; 21 установленная проверка и браузерный путь через worker прошли.
  Протоколы находятся в `build/verification/app/g4/source`. IDE/RunScript
  и полная приёмка G4 остаются открытыми.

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

Новый срез `app/g3/forms` начат с b6891db: свои commit/diff и карта 1127
Python-файлов, четыре TS baseline и 14 Python baseline случаев. Проверены
104 предварительно собранные схемы без runtime code generation и изменения
данных. Браузер сохранил форму обработки, восстановил черновик, проверил связь
и получил результат из отдельного worker. `browser-second` завершился exit 0:
24.268 s службы, kernel memory.peak 519.70 MiB. Это один локальный fixture.
Сводка с финальными протоколами — `app/g3/forms/acceptance.json`.

Продолжение `app/g3/submission`: восемь TS-проверок, восемь installed случаев
политики/окружений/events и шесть связанных SDK/package случаев. Browser-role
проверил два потерянных ответа, повтор неизменённой заявки после правки UI,
reload/receipt без дубликата, черновики и отдельного оператора без edit.
Exit 0, 37.242 s службы, kernel peak 612.07 MiB. Повтор прежнего browser-forms
также прошёл. Итог — `app/g3/submission/acceptance.json`; это локальные fixtures.

В `app/g3/fields` воспроизведены и исправлены 84 ложные ошибки в векторах
полного spacecraft InputForm: 2020-12 prefixItems переводится для RJSF draft-07,
исходный контракт planner сохранён. Три полных входа проходят обе схемы.
Собраны 109 схем, прошли 13 TS, 18 server/source и четыре прежних interface
случая. Browser physical сохранил аппарат/копию/антенну/Goals; browser system
проверил привязки, состояния/единицы, формулу и настройки L1 без вычислений.
Итоговые артефакты и проверки — `app/g3/fields/acceptance.json`.

Дополнение по прямому уточнению владельца: browser-world-fit проверил
добавление двух разных аппаратов и сенсора в черновик, редактирование мира
и отдельный worker для bind/compile/schedule/simulate. Все четыре шага
завершились с сохранёнными типизированными результатами. Это технический
короткий антенный случай, не научная или аппаратная приёмка.

Последний app wheel — `app/g3/fields/delivery/wheels`; planner dependency —
`test-split/planner-consumer/wheels`. Web assets, locks, build manifest,
dependency inventory и NOTICE включены в app. Node нужен только при сборке.
Полные scientific dependencies consumers переиспользуют `.venv` через `.pth`;
чистый минимальный planner проверен отдельно. Контейнерные images/installer
этим не поставлены. Коммит завершения и итоговый выпуск не созданы.

## Открытая работа

Для G2 остаются интеграция launcher, foreign-runtime admission, disk/GPU
и целевая изоляция. Локально Podman отсутствовал в PATH, generic user namespace
probe получил EPERM; Podman-specific/target-server probes не выполнены.

Для G3–G7 остаются рекурсивные общие схемы (пока JSON), точечная правка
конфигурации с частичным ACL, копии внешних payload, большие списки описаний,
порты остальных параметров, полное управление jobs в UI,
настраиваемые виды/внешний Git workflow, IDE и декларативный graph↔Python, RunScript,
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
