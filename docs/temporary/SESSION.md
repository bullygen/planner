# Текущая работа APS

20.11.2026. Полная Goal `goal/TZ_FULL.md` активна. G0/G1 приняты в исторических
срезах; G2/G3 частичны. Матрица 0/45; T/P/S/D независимы. Коммит завершения —
после итоговых проверок всей цели, сейчас не создаётся.

## Исходная линия и сохранённые правки

HEAD `b6891db` (полный commit в inventory). Четыре исходные пользовательские
правки сохранены: project-context.ts, project-context-view.tsx, context.test.ts,
docs/app/architecture/REFERENCE.md. Их diff — `app/g3/forms/checkout` внутри
build/verification. Последующие рабочие правки продолжают ту же Goal.
Срезы forms/submission имеют собственные inventory/baselines, а не старые числа.
Текущее продолжение fields начинается с собственного `fields/checkout`.

В src только planner и app. MissionPlanner/MSB/physics/storage/replay остаются
в planner; app потребляет установленный wheel. Tests/scripts/docs разделены
по владельцам. Сценарный runtime не возвращать; nominal L4 не является наукой.

## G3: текущие предметные формы

Протоколы — `build/verification/app/g3/fields`. Воспроизведены 84 ложные ошибки
в векторах полного spacecraft InputForm: исходная схема 2020-12 работала,
а прежний draft-07 precompiler неверно понимал prefixItems/items. forms.py
теперь переводит поддержанные assertions, сохраняя исходный digest и literal
const/default/enum/payload. Неподдержанные assertions не игнорируются;
рекурсивные общие схемы остаются JSON. Format assertions отключены так же,
как в структурном Draft202012Validator planner без FormatChecker. Серверные
предметные проверки не менялись. Три полных входа прошли обе схемы.

Собраны 109 валидаторов: пять InputForm, 99 parameter schemas, пять режимов
оптимизатора. Семь общих рекурсивных схем пока не компилируются. CSP сохраняется,
unsafe-eval нет. Новые domain-fields используют RJSF и pure helpers прежних
input_form.js/module_selector.js; эти файлы теперь входят в build source hashes.

Работают ссылки внутри формы/проекта, выбор подготовленных входов и их объектов,
источников состояния/полей/единиц, вариантных условий, численных путей L1,
режимов/параметров модулей. Mapping учитывает x-key-name при переименовании,
не подставляет ноль неизвестным числам. Boolean имеет отдельное «Не задано».
Служебные неописанные metadata/schema поля сохраняются в JSON, но не выводятся
как автоматически придуманные поля предметной формы.

input-description вызывает существующий read-only inspect_system_input на
отдельной копии одного разрешённого входа. Требуется полное чтение объекта;
revision/read scopes входят в кэш клиента. Identity и путь реализации не
выдаются. Ответ ограничен 200 объектами; вход свыше 4 MiB не материализуется
в API. Это не проверка физики/науки и не новый исполнитель.

«Новая версия» создаёт черновую копию inline-конфигурации с новым именем и
provenance.derived_from. Оригинал не изменяется. Нужны полный read и write по
пути новой конфигурации. Частичное редактирование ACL и копии payload_refs
этот путь не реализует. Переключение форм сохраняет предыдущие в черновиках
вкладки. При переполнении sessionStorage показывается ошибка, память редактора
не очищается. JSON выбранной InputForm получает input_form даже после вставки
внешнего JSON; отдельный режим «JSON объекта» сохраняет обычный MSB configure.

Проверки до итогового установленного прогона: 18 server/source, четыре прежних
interface, 13 TS; full-input parity. Browser-physical-first: полный аппарат,
копия с seed=73 и неизменным оригиналом, антенна, переименование Goals и ссылка;
exit 0, 15.528 s/321.05 MiB. Browser-system-fourth: ссылки на модели, состояния,
переключение threshold→formula, единицы, путь параметра и режим L1; exit 0,
13.520 s/303.51 MiB. Это локальные fixtures, не P/S/D или нормативный performance.

Ошибки исходной схемы, HTTP-кода отсутствующего объекта, selector и setup-race
сохранены. Устаревший base_revision дал ожидаемый 409: тестовый вход теперь
готовится до открытия редактора, защита конфликта не ослаблена. Создание проекта
ожидает конкретного HTTP acknowledgement, а не условного UI-текста.

Финальные wheel, установленные проверки/браузерные повторы, hashes и ограничения
записываются в `fields/acceptance.json`. Актуальный consumer после финальной
проверки — `fields/final/venv`, app wheel — `fields/final/wheels`. До появления
acceptance.json это незавершённый срез; последний принятый — submission/final.
Core не менялся: wheel из `test-split/planner-consumer/wheels`. Scientific
зависимости consumers переиспользуются из .venv через .pth; это не новая
чистая установка всех extras.

## Уже проверенные части G3

- Knowledge: книги planner/app, полные туториалы/исходники установленного
  planner, поиск, контекст разрешённых объектов/полей/движков/запусков, SSE.
  Git-статьи: private drafts, conflict, local commit, обычный push, outbox.
- Graph: React Flow/Dockview, PipelineDefinition, save/queue/worker/result;
  основные obj/result ports и COMPATIBLE/INCOMPATIBLE/UNKNOWN без преобразований.
- Submission: реальная политика бюджета, approved environment revision,
  localStorage pending requests с неизменным body/key; reopen делает GET receipt,
  retry не создаёт дубликат. Logout очищает локальные записи, не отменяя jobs.
- Оператор с run без edit открывает принятый graph и задаёт bindings; правка
  графа запрещена. Переключение сохраняет локальные graph drafts и node IDs.

Протоколы: app/g3/{route,knowledge,typed,reference,forms,submission}.
В submission/final подтверждены два потерянных ответа, повтор/reload, отдельный
оператор, прямой configure→403 и неизменность исходной ревизии; финальный
browser 37.949 s/610.97 MiB. Это прежний срез, не новый повтор всех проверок.

## Серверная основа и прежние доказательства

G2: Database/Alembic, QueueStore, stable accounts/scoped tokens,
membership/partial ACL, immutable revisions/fork/drafts/conflicts,
HTTP/RemotePlanner, receipts/outbox/SSE, pinned environments, offline process,
collector/fencing/recovery, staging heartbeat и CPU/RAM reservations.
Signed Podman launcher имеет ledger/gate, но не связан с queue/collector
и не принят настоящим контейнером. Процессный worker не является изоляцией
враждебного Python разных пользователей.

Исторические протоколы в build/verification: app/g0, app/g1/acceptance.json;
test-split/acceptance.json, docs-split/acceptance.json;
app/g2/{resume,identity,remote,catalogue,offline,resources,staging,launcher}.
Не засчитывать старые протоколы как текущую регрессию или научную приёмку.

## Продолжение

Прямое уточнение владельца 20.11: краевые окна должны раскрываться, а не
постоянно занимать место графа; компактные меню без множества вложенных рамок,
более плотный шрифт и толстые границы. Добавлены edge-panels поверх основного
Dockview, сохранение состояния при закрытии, Esc/focus, Inter 5.3.0 локально
с OFL-1.1 и плоские формы. Проверка UI этого изменения ещё выполняется;
первый проход выявил сжатые flex-элементы RJSF, их ширина исправлена.

Следующее прямое уточнение: нужны полосы/механика окон как в VS Code вместо
отдельных плавающих кнопок, убрать звёздочки полей; конструктор должен показывать
подробный мир и связи L2/L3. Добавлены activity strip, вкладки, resize/pin/hide,
отдельная панель запуска; обязательная валидация сохранена без звёздочек.
Начата world-board над components/mounts/connections/model_bindings существующего
experiment-system DataProduct. Добавляются реальные компоненты/привязки и
редактируемая цепочка bind → compile → schedule → simulate в PipelineDefinition.
Новой физики мира/исполнителя нет. TypeScript и 16 TS-проверок проходят;
браузер/очередь нового мира и окончательная поставка пока проверяются.

Дальше — остальные typed links и G4: декларативный graph↔code/SourceMap,
code-server, bounded RunScript и MCP. Открыты G2/G3 partial-ACL editing,
рекурсивные схемы, большие payload/списки, полное управление jobs в UI.
G2 также требует queue↔launcher/collector, foreign runtime, disk/GPU,
checkpoint transfer и целевую изоляцию. Затем календарь/GDS/научные виды,
девять направлений и G7. Ни один из этих пунктов не заменять fixture-проходом.

Прежний, не повторённый здесь preflight: Podman отсутствовал в PATH,
generic unshare probe получил EPERM; Podman-specific probe не запускался.
Нужны обнаружение/установка без sudo и реальные probes без изменения host policy.
Целевой сервер/GPU и живой агент не приняты; внешний стенд в этой сессии
не задан. Сначала закончить независимый локальный объём.

Проверки/поиски последовательны через local_check: 1 GiB RAM, swap 0,
1 CPU, 128 tasks, 60 s; 600 s только для tutorials. Не повышать лимиты,
не считать неподтверждённый фон завершённым и не смешивать T/P/S/D.

## Последнее уточнение и проверенный маршрут мира

Полоса панелей заменяет плавающие кнопки: «Объекты», «Настройки», «Запуск»,
«Выполнение». Есть изменение размера мышью/клавиатурой, pin/hide и сохранение
раскладки вкладки. Звёздочки скрыты, required/серверная проверка действуют.
Inter поставляется локально; формы плоские, границы усилены.

Доска «Мир и модели» теперь редактирует components/model_bindings/mounts/
connections существующего DataProduct; обычная PipelineDefinition отображается
отдельно и вместе с привязанным миром. Новые объекты имеют разные стабильные ID;
неизвестная геометрия не заполняется нулями. Привязка к модели требует явного
object_id. Типовые шаги bind/compile/schedule/simulate — видимый обычный граф,
не сценарный исполнитель. При внешнем общем симуляторе возможности объектов
определяет его настоящий SystemInputAdapter, не картинка в приложении.

browser-world-release прошёл на установленном wheel: создание/удаление двух
аппаратов и сенсора в черновике, правка компонента, сохранение версии мира,
четыре шага через worker и типизированные результаты L2/L3. Exit 0,
43.971 s/537.70 MiB. Ранее browser-world-fit: 41.512 s/536.68 MiB.
Это короткий технический антенный маршрут, не научная/аппаратная приёмка.
Исправлен viewport padding по актуальному API React Flow: число означает px,
поэтому используется 40, а не прежние 0.15/0.2. Нужные группы не уходят за край.

Финальный артефакт этого продолжения — fields/delivery/wheels, consumer —
fields/delivery/venv; сводка и точные статусы — fields/acceptance.json.
Полная Goal остаётся активной. Следующие незакрытые объёмы не сокращены.

Финал текущего продолжения: fields/acceptance.json записан, delivery wheel
проверен по содержимому/RECORD/runtime/pip check. 23 installed cases и 16 TS
прошли. Browser-world-release: 43.971 s/537.70 MiB; после перехода на полосы
и подробную доску повтор workflow/forms завершился exit 0: 43.946 s/517.86 MiB.
Code/assets release и delivery совпали (443 runtime files), delivery обновляет
встроенную справку. Все старые screenshots/protocols остаются, включая изображение,
которое владелец приложил к уточнению. Удаляются только собственные промежуточные
consumer venv/wheels; использовать fields/delivery/venv для продолжения.
Полная Goal активна, новых ячеек S01–S09 или scientific/target gates нет.

Продолжение G4, 20.11: предыдущий срез дал progress (формы, панели, доска мира
и реальные протоколы), не ожидание внешнего стенда. Свой новый снимок
`build/verification/app/g4/source/checkout`: b6891db, 1133 Python-файла,
65 туториалов. Начата LibCST-проекция literal PipelineDefinition; это не IDE
и не RunScript. Добавлены source sidecars в ревизиях (0009 после 0008_docs),
draft/conflict/ACL, атомарная публикация и code_ref в provenance задания.
Проверки: 30 выбранных source cases прошли; расширение дало 20/21 (ошибка
сигнатуры fixture worker). Исправленный HTTP→код→очередь→worker прошёл отдельно
в http-final.log. Web tsc прошёл. Wheel и браузер этого среза пока не проверены.
Прерванная проверка session 53027 наблюдена до terminal exit 0; не перезапущена.

Новый вопрос владельца: оба холста без фиксированного листа, pan/zoom; отдельно
динамический объект и несколько приборов на нём. Проверен фактический код:
antenna/system_inputs.py выдаёт station с carrier/instrument, отдельный L4
генератор существует. Приборную композицию наземных антенн ещё нужно развить;
не объявлять её готовой по одной картинке. Требование внесено в WORKING_RULES/CURRENT.

Финал source: использовать `app/g4/source/final/venv` и wheel из final/wheels.
24 installed cases прошли, ещё шесть conformance cases — на частном локальном
PostgreSQL в том же guard (6.614 s/149.49 MiB). Browser-final: переход к коду,
выделение SourceMap, возврат к блоку, копия с source_origin и общий worker;
exit 0, 40.513 s/604.48 MiB. Источник графической правки теперь хранится отдельно
от saved-run состояния и сохраняется в черновике. Иначе первая правка сбрасывала
saved и теряла исходник комментариев; это исправлено до финального браузера.
Runtime/RECORD, pip и Ruff прошли. Полная проверка docs нашла старый длинный HEAD
в этой SESSION; сокращён до короткого commit, полный сохранён в inventory.
Проверка миграции/прав остаётся локальной; code-server/RunScript/MCP ещё открыты.

Итоговый `app/g4/source/acceptance.json` записан; все проверки docs и diff
прошли после удаления лишних пустых строк. Собственные delivery/release venv
и wheels удалены; final сохранён. Библиотека planner и четыре исходные правки
владельца сверены с начальным inventory, изменений в них нет. Следующий
предметный шаг — явные приборы наземной антенны с общим динамическим носителем.

Начат этот шаг: `build/verification/planner/antenna-instruments/checkout`
сохраняет текущий commit/правки/импорты, `legacy-baseline.json` — свой реальный
короткий L2/L3 до правок. Добавлены явные system_instruments, общая история
носителя, размещения, интервалы доступности и выбор приборов в общих наблюдениях.
11 source cases прошли (second.log), включая прежние программы и реальный GDS.
Задача synthesize_instrument использует существующий run_science/MSB, без нового
L3 или метрик по умолчанию. Два первых случая измерений прошли; третий остановил
штатный immutable guard раньше ожидаемой проверки. Fixture исправлен на отдельную
копию входа, новый прогон ещё нужен. Формы, открытый туториал, wheels/installed
worker и общий итог этого нового среза пока не готовы. Planner теперь меняется
по прямому требованию владельца; прежние отчёты unchanged относятся к G3/G4 source.
