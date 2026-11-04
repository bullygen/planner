# Инвентаризация реализации: ревизия 26 октября 2026

Основание — [полное ТЗ](../TZ_FULL.md). Проверяемая исходная ревизия:
`2cc89dc49e55a4107ec33eb424588a900f6108de` (`main`). Инвентаризация начата до
изменений программного кода. Это рабочая матрица W00, а не акт приёмки.

Статусы относятся только к указанной области: `existing_verified` — поведение
проверено в этой ревизии; `existing_unverified` — реализация прочитана, но
достаточный прогон не выполнен; `partial` — требуется перечисленная доработка;
`missing` — необходимый маршрут не найден после проверки реестра и исходников.
Прохождение контрактного теста не делает научный сценарий верифицированным.

## Исходное состояние и сохраняемые контракты

- До работы неотслеживаемыми были `docs/TZ_FULL.md` и
  `src/mission_planner/plugins/twin/soap_adapter.zip`. Архив не распакован,
  не подменяет действующий adapter и не включается в программную поставку.
  При следующей проверке рабочего дерева архив уже отсутствовал; агент его
  не изменял и не удалял. Это внешнее изменение исходного состояния.
- `pyproject.toml`: APS `0.1.0`, `msb_arch==3.1.2`, GDS `0.2.0`.
  Эти версии также подтверждены локальной read-only introspection. NumPy
  `2.3.3`, SciPy `1.16.2`, Astropy `7.1.1`, PyERFA `2.0.1.5`,
  astropy-iers-data `0.2026.10.5.1.0.7`. Версия пакета IERS не удостоверяет
  временное покрытие конкретных входов SOAP.
- `external/dependency_manifests/sources.lock.json`: SOAP `v0.2.0`, commit
  `34eda75ac1a18e5ab63a90b88aa619a2bc740a15`;
  GDS `7841700dd96c18b2e03ce7fabc1948ce13c3e7e5`.
  Совпадение server binary/assets с lock ещё не проверено.
- `scenarios/builtin.py` регистрирует antennaarray, spacecraft, svlbi и
  training. SOAP twin обслуживает spacecraft/svlbi. Антенная механика независима.
  У пустого `MissionPlanner` фактически получены 18 engine descriptors,
  30 tasks и четыре example templates; полный JSON сохранён в
  `build/certification/research-w00/capabilities.json`. Ни один task не исполнялся.
- Общие шаги: `ports.tasks.ScenarioTask`, `run_task`,
  `INPUT_FORMATS`, `READ_ONLY`, `EXECUTION_KIND=worker|trainer`.
  Новые научные сценарии не требуют предметных MSB-операций или HTTP routes.
- `app/job_manager.py` сохраняет очередь в отдельной SQLite-таблице
  `job_execution`, восстанавливая её для старых записей `jobs`. Назначенная роль
  не должна меняться при resume или обновлении plugin declaration.
- Состояния очереди, состояния структурного плана, статусы native SOAP и
  достоверность научного результата — разные контракты. Нельзя переименовывать
  существующие enum для совпадения с терминологией нового ТЗ.
- `DataProduct` с версионированными `format_id`, `data_schema`, `artifacts` и
  `provenance` уже обеспечивает безопасный путь для протоколов и паспортов.
  `SyntheticDataset` / `ScienceEvaluation` уже описывают L4; перед добавлением
  новых классов нужно проверить возможность композиции этих контрактов.
- Python/MSB, read-only tasks и UI используют общую систему расширений.
  `WebExtension` и `ApplicationPlugin.data_views` позволяют добавлять формы и
  результаты без ветвления главной страницы по имени миссии.
- Время: UTC epoch + SI секунды; quaternion wxyz; текущие источники
  `TIME_CONTRACT.md` / `COORDINATE_CONTRACT.md` остаются обязательными.
- Старый запрет развивать научные модели отменён новым ТЗ. Локальные лимиты
  сохранены: `scripts/local_check.py`, 1 GiB RAM, swap 0, CPU 1, 60 s,
  последовательное исполнение. Реальные SOAP, обучение, большие миссии и
  загрузка каталогов/EOP на рабочей машине не запускаются.
- Целевой deployment: существующий Ubuntu-контейнер, две команды
  `deploy/container-install.sh` / `deploy/container-start.sh`, foreground tmux.
  `auth=none` только для согласованного профиля; Host/Origin/CSRF сохраняются.
  Настройки мониторинга и других контейнеров не меняются.

## Матрица P1–P8

Все import paths ниже имеют префикс `mission_planner.`. Указаны существующие
модули, а не предлагаемые замены. CLI в этой таблице — существующая точка
входа, **не команда, подтверждённая текущим научным прогоном**.

Эти матрицы фиксируют **исходный аудит W00 до реализации**. Текущие изменения
и receipts ведутся в [реестре выполнения](IMPLEMENTATION_LEDGER.md): после
этого снимка добавлены паспорта, публичный переход, ресурсный ledger,
протоколы/экспорт и радиометрический L4. Начальный статус «не найдено»
не описывает сегодняшнее наличие этих модулей.

| P / зависимости | Реальные компоненты и entrypoint | Вход → выход / источник чисел | Проверки и текущий статус | Обязательный остаток |
| --- | --- | --- | --- | --- |
| P1 КРСДБ; W01–W07, W12 | `scenarios.svlbi`, `scenarios.svlbi_session`; `plugins.science.svlbi.VisibilityObservationEngine.generate`, `VisibilityScienceEngine.infer`; CLI `python -m scenarios.svlbi` | L3 executed actions + positions, sky model, SEFD, band/coherence, covariance → visibilities, image, rank, residual, NRMSE/SSIM. Sky/аппаратные числа из snapshot; sandbox synthetic | `tests/test_svlbi_science.py` найден, прогон и полный assertions audit ещё не выполнены. **partial** | Протокол, held-out sky, одинаковые бюджеты baseline, полный categorical L1, ограничения памяти dense imaging, повторы/CI и серверный native e2e |
| P2 Single Dish; W01–W07, W12 | `scenarios.spacecraft`; `plugins.science.spacecraft.SingleDishObservationEngine.generate`, `SingleDishScienceEngine.infer`; CLI `python -m scenarios.spacecraft` | Исполненные пригодные экспозиции → completion proxy. Код явно возвращает `predicted_snr=None`, `fisher_information=None`; приоритет не является физической информацией | Ресурсная часть: 24 малых thermal проверок в общем receipt; это не научная приёмка P2. **partial** | Radiometer/измерительный L4 с заданными приборными параметрами, uncertainty/ranking reversals, baseline и SOAP e2e |
| P3 ПВЗ; W01, W04–W07, W12 | `plugins.science.antennaarray.EopObservationEngine.generate`, `FisherScienceEngine.infer`; `physics.geometry`, `physics.atmosphere`; CLI `python -m scenarios.antennaarray` | Successful scans → geometric delays, correlated clock/wet covariance, scaled design → GLS/Schur, covariance xp/yp/UT1. Шумы и priors явно из scenario | Код генератора и estimator прочитан. Текущий новый прогон ПВЗ отсутствует. **partial** | Независимая аналитическая/GLS проверка, distinction data rank vs prior, измеренные ensembles/CI, latency без нулевой подстановки, frozen baseline |
| P4 Солнце; W01–W07, W12 | Общие `SoapTwin`, ресурсы и tasks переиспользуемы; solar scenario/evaluator в реестре не найден | Нужны отдельные основной аппарат и ОАИМ, event snapshot, detector response, delivery timestamps → coverage/detection/latency/AoI | Поиск `solar_events`, `solar_monitor`, проверка `scenarios/builtin.py`; **missing** | Две независимые ветки данных/связи, typed detection UNKNOWN, аналитический cadence benchmark, полный протокол |
| P5 Группировка; W01–W07, W12 | `plugins.twin.spacecraft_resources`, `spacecraft_links` дают ресурсы одного КА; fleet orchestration не найдена | N independent states + shared stations + unique chunks → delivery/deadlines/AoI | Поиск `fleet`, реестр штатных сценариев; **missing** как сквозной сценарий | Общие station capacity constraints, per-spacecraft balances, provenance/retransmission, paired baselines |
| P6 Transformer; W07–W08, P1–P5 | `plugins.training.dataset`, `pipelines`, `network.PlannerNetwork`, `benchmark`; `plugins.scheduler.learned`, `plugins.outer.learned`; CLI `python -m scenarios.training` | Verified teacher episodes/graphs/masks → sparse graph attention + GRU/pointer, value/ranking heads, checkpoint и benchmark | Сеть и pipeline entrypoints прочитаны. Обучение не запускалось. **partial** | Проверенные научные datasets, настоящие conditional transformer experiments, L1 heads/labels, OOD, GPU receipt, latency/VRAM и fixed-budget comparison |
| P7 Decision model; W07–W09, P6 | Текущий learned runtime может быть consumer; return-conditioned Decision Transformer implementation в checkout не найдена | Нужны state/action/return sequences и происхождение architecture/checkpoint → scratch/frozen/fine-tuned comparisons | Поиск `DecisionTransformer` и реестр; PDF Decision Transformer присутствует локально. **missing** | Проверенный публичный источник/лицензия, совместимые форматы, адаптация, independent legality/repair, held-out/OOD |
| P8 Экран; W01–W04, W07, W10, W12 | SOAP adapter и polygon boundary существуют; inverse-design scenario/codec не найдены | Mesh + optical coefficients + fixed programs → SRP torque, per-wheel margins, thermal/science constraints, Pareto meshes | Контракт SOAP прочитан; native roundtrip не выполнялся. **missing** как исследовательский маршрут | Проверка conventions native SRP, plate analytical tests, bounded geometry parameterization, native polygons, held-out programs, uncertainty |

## Общие вычисления W00–W12

| W | Реальная поверхность / данные | Проверка / статус | Следующее доказательство |
| --- | --- | --- | --- |
| W00 | `domain`, `app.registry`, `scenarios.builtin`, `ports.tasks`, исходный аудит | 81 короткая проверка ниже, фактические capabilities/versions; полный inventory **partial** | Завершить прочтение обязательных документов и ревизию всех сценариев |
| W01 | `domain.parameter_units`, scenario configuration validators, runtime provenance | Отдельных `ParameterRegistry` и Navigator passports не найдено; **partial** | Typed source records, versioned schema/presets, invalid units/conflicts/unknown tests, миграция без потери данных |
| W02 | `plugins.twin.soap_twin.SoapTransitionOracle.probe`, `soap_adapter`; prefix replay, ограничение probe horizon, endpoint quaternion | Код probe прочитан, **partial** | Публичный JSON с start/end state/epoch/margins, hash invalidation, durations/repair, реальные native receipts на сервере |
| W03 | `plugins.twin.spacecraft_resources.spacecraft_resource_trace`, `spacecraft_thermal.validate_thermal`, `native/resource_core.cpp` | Thermal contract **existing_verified** в узкой области ниже; весь ledger **partial** | Полные аналитические conservation tests, единые event boundaries, streaming, adapter-derived attitude provenance |
| W04 | `plugins.outer.nsga.DecisionCodec`, `OuterOptimizer`, `EvaluationCache`; `scenarios.builtin.decision_handlers` | Реестр имеет source/station choice, roll, scan/gap duration; **partial** | Остальные решения, реальное влияние или INACTIVE, diverse multi-fidelity, strong baselines |
| W05 | Существующие `SyntheticDataset`, `ScienceEvaluation`; science eop/image/completion | Прочитаны P1/P2/P3 consumers; **partial** | Single Dish science, solar events/data freshness, common definitions/rank/dof, analytical and independent verification |
| W06 | `plugins.twin.uncertainty.assess_ensemble`, `plugins.science.degradation`, `app.fidelity` | Paired seeds, units, unknown reference и cancellation **existing_verified** в тестовом лабораторном приборе; весь W06 **partial** | Deterministic strata без выдуманной PMF, real scenario repair, ranking reversal/VoI и sensitivity |
| W07 | CAS/DataProduct, manifests, scenario report tasks, `plugins.training.benchmark.family_interval` | Общий frozen `ExperimentProtocol` и publication exporter не найдены; **partial** | Hash/versioned protocol, immutable repeats, failed-run accounting, CSV/Parquet/JSON/TeX/SVG/PDF/PNG, plotting lineage |
| W08 | Training dataset/episode/model contract, queue trainer, network, learned consumers | **partial**, GPU и обучение не выполнялись | Научно допустимый producer, family splits, OOD, measured GPU learner, final L2/L3/L4 gate |
| W09 | Training consumer/model registry; отдельной decision architecture нет | **missing** | License/origin, return-conditioned inputs, reproducible adaptation и сравнения |
| W10 | SOAP polygon input через Python API | **partial** для native boundary, experiment отсутствует | Geometry codec/constraints, exact optical mapping, analytical/native evidence, retained meshes |
| W11 | `ui`, `adapters.web`, `scenarios.web_views`, `ApplicationPlugin`/`WebExtension` | UI inventory и browser acceptance ещё не выполнены; **partial** | P0→P1→P2→P3, все восемь common surfaces, навигация/keyboard/narrow/offline/export |
| W12 | `deploy/container_install.py`, `container_service.py`, `app.resource_policy`, `compute_budget`, `job_manager` | **existing_unverified** для целевого сервера | Доступ в существующий Podman, actual cgroup/GPU/CUDA/assets receipt, aggregate admission, native/GPU/server e2e |

## Выполненная локальная проверка

Команда действительно выполнена в текущем checkout:

```bash
python3 scripts/local_check.py -- .venv/bin/python -m pytest -q \
  tests/test_msb_public_contract.py \
  tests/test_spacecraft_thermal_contract.py \
  tests/test_science_degradation.py \
  --junitxml=build/certification/research-w00/contracts.xml
```

Результат: **58 passed**, 1 upstream DeprecationWarning, pytest **6.58 s**,
guard service **8.220 s**, CPU **7.642 s**, swap peak **0 B**, exit code **0**.
Kernel cgroup подтвердил RAM **1073741824 B**, swap **0**. Отчёт systemd не
заменяет профилирование RSS/VRAM научной задачи. JUnit расположен в игнорируемом
`build/certification/research-w00/contracts.xml`; исходные тесты входят в Git.

Прочитаны fixtures и assertions всех трёх файлов. Native SOAP отсутствует
в этих запусках: thermal использует двухсекундный пустой план и `NoNative`,
ансамбль — скалярный лабораторный прибор, MSB/HTTP — пустой проект.
Проверены атомарность/rollback, публичные импорты, классификация ошибок HTTP,
недопустимые тепловые параметры, явно отсутствующая модель, начальные нарушения,
аналитическое охлаждение без радиации, paired seeds/единицы, сохранение UNKNOWN,
отмена и освобождение payload. Эти проверки не подтверждают P1–P8 научно.

Второй отдельный ограниченный запуск:

```bash
python3 scripts/local_check.py -- .venv/bin/python -m pytest -q \
  tests/test_core.py \
  tests/test_spacecraft_resource_contracts.py::test_l1_sensitivity_passes_area_and_eol_efficiency_to_resource_balance \
  tests/test_spacecraft_resource_contracts.py::test_storage_counts_unique_data_and_reports_downlink_state \
  tests/test_spacecraft_resource_contracts.py::test_explicit_bus_power_profile_and_receiver_load_use_actual_boundaries \
  tests/test_spacecraft_resource_contracts.py::test_interval_generator_yields_only_requested_prefix_and_keeps_events \
  tests/test_training_network_contract.py::test_sparse_attention_matches_analytical_directed_neighbours_and_edge_bias \
  tests/test_training_network_contract.py::test_hierarchical_policy_normalizes_groups_and_excludes_actions_and_eos \
  tests/test_training_network_contract.py::test_unknown_action_type_fails_before_tensor_allocation \
  --junitxml=build/certification/research-w00/layers.xml
```

**23 passed**, pytest **5.36 s**, service **7.403 s**, CPU **6.890 s**,
swap peak **0 B**, exit **0**. Это MSB save/reopen/replay/хранение, четыре
шестисекундных L1 resource sensitivity случая, independent/duplicate/lost
bytes, event boundaries и три проверки аналитически заданных tensors без
обучения. Все выбранные assertions и используемые малые fixtures прочитаны.
Всего в двух непересекающихся наборах **81 passed**, **0 failed / errors /
skipped**. JUnit фиксирует собственные suite durations отдельно от console
pytest/runtime; эти разные измерения не смешиваются.

`build/certification/research-w00/audit-receipt.json` сохраняет SHA-256 JUnit,
ограничения guard, области проверки и наблюдения исходных пользовательских
файлов. `legacy-audit.json` — машинная опись строк старого аудита.

## Источники и оставшаяся ревизия

Файлы `scenarios/vision_*.md` реально присутствуют (пять документов).
`docs/sources/articles` содержит 13 PDF, включая VLBI2010, Decision Transformer,
JWST/SPIKE и техническую спецификацию; `docs/sources/texts` содержит четыре
текста. Они игнорируются Git по исходному решению владельца и сохраняются.
Это проверка наличия, **не отметка о завершённом чтении всех источников**.

Полностью прочитано новое `docs/TZ_FULL.md` (четыре объединённые части),
`docs/GOAL.md`, архитектура, общие data contracts, web extensions, implementation
audit, PLUGINS, README четырёх семейств, `scripts/local_check.py`, source lock;
все шесть обязательных reference документов; SOAP API,
certification, adapter README/PAYLOAD; SERVER, DEPENDENCIES, COMPUTE_BUDGETS.
Прочитан requirements audit, включая 146 строк и пояснения к ним.
Для W01 дополнительно прочитаны исходное общее видение, ресурсный контракт,
переходы/rollout КА, валидаторы единиц, данных и регистрации задач. Выполнен
обзор структуры сценарных руководств. Глубокая сверка их предметных разделов,
deployment-скриптов и статей продолжается перед соответствующими пакетами.

Оставшийся маршрут ревизии: пять `scenarios/vision_*.md`; предметные документы
четырёх `docs/scenarios/` (README уже прочитаны); фактические `deploy/*.py` и
`deploy/*.sh`; доступные локальные статьи/тексты, в первую очередь MSB specification,
VLBI2010, scheduling/SRP и Decision Transformer. Не запускать примеры из этих
документов при чтении. Общий механизм паспортов W01 добавлен после создания
этой исходной матрицы; изменения и проверки — в
[реестре выполнения](IMPLEMENTATION_LEDGER.md#w01-проверенный-общий-механизм-паспортов).

Счёт **146 / 107 / 39** пересчитан из нумерованных строк исходного аудита:
33 антенных, 34 КА, 27 КРСДБ, 52 training. Это проверка содержания документа,
а не заново доказанная приёмка всех разделов. Старые receipts не приписываются
новой ревизии. Способ доступа к целевому контейнеру ещё не установлен;
обязательные W12/native/GPU проверки остаются открытыми.

Все восемь направлений сохраняются в объёме задачи. `experiment_executable`,
`research_conclusion_supported`, `manuscript_ready`, `hardware_certified`
не объявлены для новой исследовательской поставки. Следующая работа — расширить
покрытие W01, реализовать W02–W03/W12, затем научную композицию W04–W07.
