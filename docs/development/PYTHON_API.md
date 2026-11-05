# Python API и композиция модулей

Антенный каталог и кандидаты: `import_icrf3`, `generate_antenna_candidates`.
Окна программы: `allocate_antenna_windows`, затем `refine_mission` на назначении
или сохранённом `MissionProgress`. Полный автоматический цикл использует
профиль scheduler `antenna_windows`. [Контракты и параметры](../scenarios/antenna/ANTENNAARRAY.md),
`tutorials/antenna/22_antenna_catalogue.py`. Эти операции не требуют модели ресурсов КА.
Правила повторных посещений через ConstraintSpec и native repair: [ANTENNA_VISITS.md](../scenarios/antenna/ANTENNA_VISITS.md).
Оценка восстановления через `planner.assess(..., configuration={"mode": "antenna_recovery", ...})`: [ANTENNA_RECOVERY.md](../scenarios/antenna/ANTENNA_RECOVERY.md).
Именованные `fault_strata[].failures` и отдельный реестр `failure_catalogue()`: [ANTENNA_FAILURES.md](../scenarios/antenna/ANTENNA_FAILURES.md).
Участие станций и покрытие: [ANTENNA_QUALITY.md](../scenarios/antenna/ANTENNA_QUALITY.md),
`tutorials/antenna/26_antenna_quality.py` создаёт новую конфигурацию без расчёта сценария.

Отдельные примеры: [блоки и иерархия](../planning/HIERARCHY.md),
[отказы и F0–F4](../reference/UNCERTAINTY.md), [обучение](../scenarios/training/TRAINING.md).
Контракт цепочки КРСДБ и native пример `tutorials/14_svlbi_service_chain.py`:
[обслуживание и калибровки](../scenarios/svlbi/SVLBI_SEQUENCE.md).
Выбор калибратора КРСДБ с native перенаведением показан в
`tutorials/18_svlbi_calibrator_selection.py` и
[SVLBI_CALIBRATION.md](../scenarios/svlbi/SVLBI_CALIBRATION.md).
Явная загрузка новой версии flux без изменения рассчитанных планов:
[ALMA_FLUX.md](../scenarios/svlbi/ALMA_FLUX.md), `tutorials/astrometry/20_alma_flux_snapshot.py`.
Применение сохранённого ответа без сети: `planner.run_task(obj, task="apply_calibration_flux", ...)`,
затем `planner.run_task(obj, task="apply_calibration_catalogue", ...)`; отдельные даты качества сохраняются.
Поиск эпохи и переносимая OEM: `planner.run_task(obj, task="search_orbit_windows", ...)`,
`planner.run_task(obj, task="materialize_orbit_window", ...)`, `planner.run_task(obj, task="compare_orbit_windows", ...)`,
[ORBIT_WINDOWS.md](../scenarios/svlbi/ORBIT_WINDOWS.md), `tutorials/21_orbit_window_workflow.py`.
Профиль `svlbi_windows`, пошаговый `MissionProgress` и трёхсуточный пример:
[SVLBI_SESSION.md](../scenarios/svlbi/SVLBI_SESSION.md), `tutorials/19_svlbi_multiday_session.py`.
Native расход двигателей и ресурсный след: `tutorials/spacecraft/15_native_propulsion.py`,
[контракт топлива и импульса](../scenarios/spacecraft/PROPULSION.md).
Измеренный импульс → длительность стабилизации → GDS repair:
`tutorials/spacecraft/16_dump_stabilization.py`, [разгрузка и восстановление](../scenarios/spacecraft/DUMP_STABILIZATION.md).
Автоматическая вставка по native насыщению и ранняя разгрузка из L1:
`tutorials/spacecraft/17_automatic_momentum_dump.py`. Пример включает реальный GDS/SOAP,
MSB evaluation, два поколения NSGA-II и экспорт переносимого проекта.

Все вычисления web/CLI выполняются через `MissionPlanner`, наследующий public
API MSB 3.1.2. Domain objects сериализуются через `to_dict()/from_dict()`;
сохраняемые имена результатов определяются содержимым. Ручная правка создаёт
новую версию, а hash проверки связан с конкретными действиями и контекстом.

## Минимальный научный workflow

```python
from mission_planner.app.manipulator import MissionPlanner
from mission_planner.scenarios.antenna.antennaarray import demo_intent
from mission_planner.storage.local_project_store import ProjectStore

store = ProjectStore("data")
project = store.create("python-session")
intent = demo_intent(scan_count=4)
project.add_item(intent)
run_directory = store.project_path(project.name) / "runs" / "python-example"
run_directory.mkdir(parents=True, exist_ok=True)
planner = MissionPlanner(project, artifact_store=store,
                         run_directory=run_directory,
                         journal_path=run_directory / "journal.json")

result = planner.evaluate(intent)
print(result.feasible, result.objectives)
store.save(project.name, project)
```

Это synthetic antennaarray: он не удостоверяет реальные станции. Один вызов
`evaluate` исполняет schedule → simulate → synthesize → infer с проверкой
feasibility на границах. Частичный/неуспешный план не получает выдуманный score.

Отдельные операции той же цепочки:

```python
plan = planner.schedule(intent)
execution = planner.simulate(plan)
data = planner.synthesize(execution)
science = planner.infer(data)
```

Для собственного pipeline используйте механизм MSB, а не второй controller:

```python
result = planner.pipeline({
    "plan": {"operation": "schedule", "obj": intent},
    "execution": {"operation": "simulate", "obj": "@plan"},
    "data": {"operation": "synthesize", "obj": "@execution"},
    "science": {"operation": "infer", "obj": "@data"},
})
print(result.output.metrics)
```

Ссылки `@step`, journal/replay, propagation errors и introspection принадлежат
MSB. Полные массивы могут храниться в `ArtifactRef`. Когда конкретному модулю
нужны данные, вызывайте `planner.materialize(entity)`, а не считайте пустой
вынесенный список отсутствием вычислений.

## Правка и повторная проверка

```python
edited = planner.edit(plan, changes=[{
    "action_id": plan.actions[-1].name,
    "patch": {"start_s": plan.actions[-1].start_s + 5.0},
}])
checked = planner.check(edited)
if checked.status != "FEASIBLE":
    repaired = planner.repair(checked)
```

`check` пересчитывает причинные состояния. `repair` передаёт GDS исходное
приближение, feedback и locked reservations. Пользовательский JSON не может
самостоятельно присвоить новому расписанию действующий checked hash через
разрешённую операцию configure.

## Карта API по модулям

| Модуль | Вход → результат | Применение |
|---|---|---|
| `domain.models` | JSON ↔ MSB entities | Контракты, сериализация, единицы/времена |
| `domain.plans`, `hierarchy` | schedule/node → новая версия | Правки, block modes, envelope guards, rolling past |
| `plugins.scheduler.gds_adapter` | ExperimentIntent → ScheduleCandidate | Построение/repair через установленный GDS |
| `plugins.twin.antennaarray` | checked schedule → TwinRunResult | Только механика наземных станций |
| `plugins.twin.spacecraft.soap` | checked schedule → TwinRunResult | Native SOAP, геометрия, ресурсы КА |
| `plugins.twin.soap_adapter` | payload/actions → native outputs | Версии/сертификация установки, validate/run/sequence |
| `plugins.science.antennaarray` | execution → delays → ScienceEvaluation | EOP и full covariance |
| `plugins.science.spacecraft` | execution → exposure → ScienceEvaluation | Single Dish completion proxy |
| `plugins.science.spacecraft_mission` | mission execution → раздельные SD/SVLBI datasets | Фиксированные сеансы с сохранёнными L4 профилями |
| `plugins.science.svlbi` | execution → visibility → ScienceEvaluation | Image inference и её метрики |
| `plugins.outer` | intents/evaluations → Pareto/extrema/sensitivity | L1 с checkpoint и реальными L2–L4 оценками |
| `plugins.uncertainty` | checked schedule + stochastic config → samples/CI/CVaR | Коррелированные perturbations и fault strata |
| `training` | families → dataset → model → benchmark | Три стадии обучения, masks, OOD, promotion |
| `storage` | MSB graph + artifacts ↔ project directory | Atomic writes, SHA256, lazy data, export/import |
| `app.job_manager`, `worker` | immutable request → durable job | Изоляция, бюджеты, пауза и отмена |
| `app.scenario_runner` | scenario + typed input → project/run receipts | Общая очередь; типы входов и шаги — `ApplicationPlugin.scenario_workflows` |

Ресурсный C++ модуль относится только к `plugins.twin.spacecraft`. Новый plugin
объявляет `SCENARIOS`; несовместимые профили отвергает registry. Правила
расширения: [PLUGINS.md](PLUGINS.md). Физика и область применимости:
[PHYSICS.md](../reference/PHYSICS.md).

## Туториалы и справочник

В «Справке» веб-интерфейса доступны инструкции по расчётам и установке,
включая таблицы параметров и исходники tutorials. `scripts/build_docs.py`
строит их из поставленных Markdown; relative links преобразуются в локальные
HTML-ссылки. Внешние сайты и файлы проектов при сборке не загружаются.
Ссылки на отсутствующие в поставке файлы показаны как текст с пояснением.
Сборка проверяет наличие файлов и разделов всех локальных HTML-ссылок,
включая переходы внутри страницы. Адреса русских заголовков согласуются
с нормализацией Markdown-рендерера; исходные Markdown-ссылки сохраняются.
Если pdoc не выводит отдельный раздел унаследованного атрибута, его ссылка
ведёт к документированному классу. Другие отсутствующие адреса прерывают сборку
с указанием страницы и ссылки. Сетевой доступ для этой проверки не нужен.

- `tutorials/spacecraft/soap/01_status_and_install.py` — состояние и установка адаптера;
- `tutorials/spacecraft/soap/02_validate_payload.py` — проверка входного JSON;
- `tutorials/spacecraft/soap/03_run_propagation.py` — базовый native rollout;
- `tutorials/spacecraft/soap/04_run_single_action.py`, `05_run_sequence.py` — действие/цепочка;
- `tutorials/training/01_training.py` — MSB dataset/train; с `--benchmark-config` полный benchmark → register pipeline;
- `tutorials/antenna/02_hierarchy.py` — вложенная immutable ссылка, перенос сеанса и защищённое прошлое;
- `tutorials/antenna/03_uncertainty.py` — ансамбли отказов и адаптивные уровни расчёта;
- `tutorials/antenna/04_planning_window.py` — локальный repair с сохранением остальных действий;
- `tutorials/spacecraft/05_spacecraft_catalogue.py` — каталог → GDS → SOAP → L4 completion;
- `tutorials/spacecraft/06_spacecraft_scan_and_slew.py` — native scan и проверяемая длительность slew;
- `tutorials/spacecraft/07_spacecraft_target_event.py` — внеплановая цель и причинный пересчёт;
- `tutorials/spacecraft/08_mission_campaigns.py` — назначения программы и последовательное уточнение окон;
- `tutorials/antenna/09_telemetry_inspector.py` — сигналы, единицы и графики телеметрии;
- `tutorials/spacecraft/10_spacecraft_calibration.py` — выбор и исполнение калибровочной цепочки;
- `tutorials/spacecraft/11_spacecraft_spectral_survey.py` — 24 точки, сравнение рестартов и перенос обзора;
- `tutorials/12_fixed_svlbi_session.py` — [импорт сеанса, общий SOAP и отдельное изображение](../scenarios/spacecraft/FIXED_SESSIONS.md);
- `tutorials/13_svlbi_orbit_window.py` — [фактическая орбита, окна и native grid](../scenarios/svlbi/ORBIT_WINDOWS.md);
- `mission-planner scenario <имя>`, где имя — `antennaarray`, `spacecraft`, `svlbi` или `training`, —
  сохраняемые workflows в тех же worker процессах, что web.

Для генерации документации всех Python модулей:

```bash
python -m pip install -r external/dependency_manifests/requirements-docs.lock
python scripts/build_docs.py
```

Откройте `build/api/index.html` через сервер или используйте ссылку в справке
web-интерфейса. Рядом с полями выбранного объекта открывается его страница API.
На сервере генерация входит в сборку image; HTML находится в
`/opt/aps/docs/api`. Для другого каталога задаётся доверенная администратором
`MISSION_PLANNER_DOCS_ROOT`. Доступ к справочнику требует входа.

[pdoc](https://pdoc.dev/docs/pdoc.html) использует docstring, type annotations
и структуру Python пакетов. Сборщик выносит CSS/JavaScript в локальные файлы:
справочник работает без CDN при той же строгой CSP, что основной интерфейс.
Версия pdoc и её зависимости закреплены в `external/dependency_manifests/requirements-docs.lock`.

Предпочтения `ConstraintSpec(kind="soft")` с явными пригодностями и
отдельная цель L1 `source="planning"` описаны в [SOFT_CONSTRAINTS.md](../planning/SOFT_CONSTRAINTS.md).
Обязательные формулы, разрывы в секундах и области вложенных узлов:
[HARD_CONSTRAINTS.md](../planning/HARD_CONSTRAINTS.md).
Подготовка intent из расписания и `block_start` в L1:
[BLOCK_SEARCH.md](../planning/BLOCK_SEARCH.md).
