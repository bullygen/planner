# Текущая работа APS

Дата: 18.11.2026. Goal активна. G0 и G1 проверены; следующий этап — G2.
Новые три пространства, remote SDK, RunScript, MCP и rootless-поставка ещё не реализованы.
Активных проверочных процессов на момент записи нет. Прежние tool sessions
44287, 69300, 53780, 78298 и последующие короткие проверки завершены; повторно их не запускать.

## Исходная линия

Checkout `4debbdc9`, без нового коммита. Исходные правки владельца сохранены;
полный commit, status/diff, версии и хэши — `build/verification/app/g0/checkout-complete`.
Карта импортов охватывает 905 Python-файлов; old → new с зависимыми файлами —
`g0/package-map.json`. G0 действительно собрал 4576 тестов, выполнил 86 выбранных,
каталог и восемь численных baseline. `g0/state` содержит исходный проект, CAS, export
и журнал для проверки чтения/replay. Старые протоколы MSB не засчитаны вместо новых.

Все пути `g0/` и `g1/` ниже отсчитываются от `build/verification/app/`.

## Что реализовано в G1

- В `src` только `planner` и `app`. `asc-mission-planner` экспортирует
  `from planner import MissionPlanner`; `aps-app` находится в `src/app/backend/aps_app`.
- Локальный runtime, контракты, физика, storage/CAS и replay остались в ядре.
  HTTP/CLI/auth, очередь, worker и веб-ресурсы перенесены в приложение.
  Чистые telemetry/PNG-проекции находятся в `planner.runtime.telemetry` и `plots`;
  пользовательские туториалы не импортируют app.
- Общий бюджет/счётчик отделён от серверной политики и supervisor.
  `MissionPlanner.job_reader` — порт чтения текущего job; без него библиотека
  читает завершающий receipt. Receipt сохраняет error/result_name.
- JobEnvelope сохраняет отдельный executor manifest и общий environment digest;
  worker проверяет импортированные app и planner. Прежние конверты читаются
  без переписи, но изменение среды требует нового запуска либо прежней среды.
- Extra `models` отделён от core. Минимальный пакет показывает disabled/missing
  dependencies и ENGINE_UNAVAILABLE; общий API и Module доступны без GDS.
- Загрузчик читает `planner.plugins` и прежнюю группу `mission_planner.plugins`,
  дедуплицирует совпадающий provider и отвергает конфликт. Старого Python import
  shim нет: такие внешние wheels пересобираются.
- `planner.storage.package_migration`: версионированный dry-run или проверенная
  копия через public ProjectStore. Исходный JSON сохраняется в CAS копии, паспорт
  в files/migrations/package-1.0.json. Числа, units, opaque payload, журнал и
  опубликованные результаты не переписываются; короткие type IDs сохранены.
  `resolve_type_alias` — allowlist зарегистрированных типов, без import по строке.
- Containerfile/container_install.py собирают и устанавливают оба wheel;
  реальная контейнерная сборка и целевой сервер в G1 не проверялись.
- Удалены только созданные нами build/egg-info из src/app. Активные установки
  и научные входы владельца не удалялись.

## Собственные доказательства G1

Сводка — **`g1/acceptance.json`**. Итоговые wheel этого этапа:
`g1/final-consumer/wheels`; `g1/final-package-contents.json` содержит полные hashes.

- **4585/4585 pytest**, без ошибок/пропусков: `test-coverage-final.json`,
  `regression/` и связанные XML. Четыре первоначальных сбоя были в тестовых
  путях/fixtures после переноса: два UI paths, PYTHONPATH двух пакетов для worker
  и подмена публичного MissionPlanner в checkpoint-тесте. История сохранена.
- **65/65 туториалов** из установленного пакета: `tutorials/summary.json`.
  Геометрия получила новый L3 от текущего image tutorial, не старый результат.
  S09 tutorial запускался с --nominal; научной отметки нет.
- **151/151 runnable Markdown**: `documentation-examples/summary.json`.
  14 примеров внешних пакетов повторены с установленными providers; исправлен
  импорт серверного resolve_limits в docs/deployment/RESOURCES.md.
- 107 документов и 236 формул настоящего KaTeX: `documentation-final.log`.
  В checker исправлен ложный запрет переноса строки cases перед скобкой;
  сами научные формулы не менялись. Связанная проверка есть в pytest.
- Восемь численных baseline совпали с G0; `baseline-status.tsv`, `baseline/`.
  Каталог публичных операций также совпал: `final-catalogue-verified.log`.
  Verifier теперь сравнивает canonical JSON: tuple defaults и сохранённые lists
  имеют одинаковую wire-семантику; исходный неудачный compare сохранён отдельно.
- Пять независимых provider wheels L1–L5: Python + worker + остановка L3
  по бюджету, `provider-L*-*.json`. Их consumer использует собственные core/app
  wheels и записанный .pth к уже установленным научным зависимостям `.venv`.
  Это не чистая установка всего научного стека.
- Чистый core venv без app/scientific extras: `minimal-complete-smoke.json`;
  граф, сохранение, replay, миграция, type aliases, Module и отсутствующий provider.
  Прежний G0 проект прочитан окончательным wheel: `final-old-state.log`.
- `final-runtime.log`: установленный HTTP/runtime, 476 файлов ядра и 64 app,
  RECORD внешних библиотек. `final-package-contents.json`: все source-owned
  файлы и ресурсы совпали с wheel, native extension присутствует.
- После форматирования импортов финальный wheel изменил только три
  вспомогательных Python-файла и build provenance; вычислительные AST и остальные
  байты, включая native module, идентичны ранее проверенному wheel:
  `final-format-comparison.json`. Связанные тесты повторены (`final-related.xml`),
  минимальный venv и установленный runtime проверены заново.
- `legacy-reference-audit.json`: старых Python-импортов нет; 16 файлов
  совместимости/спецификаций/отрицательных проверок перечислены явно.
  `lint-final.log` — проверка новых вспомогательных файлов.

Все вычисления шли последовательно через local_check: 1 GiB, swap 0,
1 CPU, 128 задач; обычные проверки до 60 s, только туториалы до 600 s.
Подробные wall/RSS/cgroup измерения остаются в соответствующих логах;
они не являются серверным/GPU benchmark или научной приёмкой.

## Следующий этап G2

Прочитать CURRENT, ARCHITECTURE, CONTRACTS, DEPLOYMENT, ACCEPTANCE и реальные
`aps_app.auth`, `jobs`, `adapters.web`, `planner.storage` перед изменением.
Сначала закрепить серверные контракты и короткий маршрут: пользователи/права
проекта и частей конфигурации → неизменяемая ревизия/fork → общая очередь
→ отдельное исполнение → события/результат при исходной ревизии.
Развить существующую очередь через QueueStore (SQLite/PostgreSQL),
lease/fencing/recovery и один conformance suite; не вводить второй bus/очередь.
Затем расширять по G2–G7. Стек и ограничения — в нормативных goal-файлах.

Важно для продолжения:
- G1 wheels 0.1.0 — промежуточный срез, не опубликованный новый релиз.
  Перед итоговой публикацией выбрать однозначную версию нового import API
  и согласовать зависимости app/providers; не полагаться только на старый номер 0.1.0.
- Podman отсутствовал в исходном PATH; его локальная подготовка ещё не исследована.
  Отдельный авторизованный сервер/GPU и живой агентный провайдер пока не заданы.
  Это не блокирует независимую разработку приложения.
- Не перечитывать прежние большие протоколы как новую приёмку. Новые проверки
  хранить в `build/verification/app/g2` и далее, сохраняя полученную линию G1.
- Не объявлять всю цель завершённой: A05–A26, кроме явно принятого среза,
  и все 45 новых клиентских ячеек остаются открытыми. T/P/S/D независимы.
- Коммит завершения — после итоговых проверок всей цели; сейчас его нет.
