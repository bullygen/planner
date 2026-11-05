# Расширение плагинов: уровни и сценарии

Исследовательские повторы подключаются через `ApplicationPlugin.experiment_families`:
доверенный объект объявляет `execution_kind`, `validate(protocol)` и
`run_case(planner, protocol, case, method, seed)`. Общие ScenarioTask формируют
матрицу, исполняют ячейку и связывают результат с RunManifest/ресурсным receipt.
Новые MSB операции или HTTP routes не нужны.
[Полный контракт и маршрут очереди](../reference/EXPERIMENT_PROTOCOLS.md#реальные-ячейки-через-существующую-очередь).
Необязательные `ScenarioTask.submission_budget` и `execution_requirements`
фиксируются при enqueue под project lock; обычные шаги сохраняют прежнее поведение.

Для функций пригодности, зависящих от текущего расписания и состояния
прибора, используйте [динамические связи GDS](upstream/gds/DYNAMIC_WEIGHTS.md).
Точка расширения `GdsScheduler.network_weight_provider` находится в L2;
физические расчёты выполняет подключённая модель L3.

Новый эксперимент добавляется в `plugins` (четыре уровня и обучение),
`scenarios` (композиция) и `physics` (модели). Сценарные директории внутри
плагинов и изменения общих MSB операций для нового прибора не допускаются.
Текущее соответствие этому правилу отмечено в [аудите](../audit/IMPLEMENTATION.md).

## Подключение эксперимента

Реестр движков выбирает установленную реализацию по `kind`/`plugin_id` и
проверяет `SCENARIOS`. Общий контракт `ApplicationPlugin` принимает фабрику
движков, шаги `ScenarioTask`, представления, измерительные scope и специальные
протоколы оценки. Сборка штатных компонентов находится в `scenarios/builtin.py`.
Внешний установленный пакет объявляет фабрику через entry point
`mission_planner.plugins`; JSON проекта никогда не содержит импортируемый путь.

Шаг реализует `run_<тип входного объекта>(obj, attributes)`. Его вызывает
`planner.run_task(obj, task="зарегистрированное-имя", ...)`. Нового метода
Manipulator и HTTP-маршрута не возникает. `READ_ONLY=True` разрешает получение
сохранённого представления общим GET API; вычислительные шаги выполняются worker.
Для изолированного состава `EngineRegistry(plugins=())` отключает штатную
композицию; можно передать собственный набор установленных расширений.

### Очередь и бюджет шага

Вычислительный `ScenarioTask` объявляет `EXECUTION_KIND = "worker"` (по
умолчанию) либо `"trainer"`. Это выбор службы и её бюджета, а не новая
операция MSB или физическая модель. Например, в `plugins/training`:

```python
from mission_planner.ports.tasks import ScenarioTask


class PrepareInstrumentInputs(ScenarioTask):
    TASK = "prepare_instrument_inputs"
    EXECUTION_KIND = "trainer"

    def run_dataproduct(self, obj, attributes):
        # Здесь вызывается реализация вашего модуля, затем self.keep(result).
        ...
```

Композиция в `scenarios` передаёт класс в
`ApplicationPlugin(name="my_instrument", tasks=(PrepareInstrumentInputs,))`.
Менять `JobManager`, список HTTP операций, CLI или JavaScript для нового шага
не требуется. Каталог tasks содержит `execution_kind`; `/api/resources`
публикует `task_kinds`, по которому общая форма выбирает бюджет worker/trainer.
При изолированном составе передавайте тот же `plugins` в `JobManager(store,
plugins=...)` и `MissionPlanner`; web adapter делает это автоматически.
Отдельный worker использует плагины, установленные в его runtime image.

Очередь определяется по установленному классу при enqueue и сохраняется
как `execution_kind` вместе с заданием и в `request.json`. Параметр операции
не может переопределить её. Claim, resume, supervisor и CLI `--wait` используют
сохранённое значение; последующая смена декларации плагина действует только
на новые задания. Паспорт результата содержит `provenance.execution_kind`.
`READ_ONLY=True` означает просмотр через GET API: такой шаг нельзя поставить
в вычислительную очередь. Неизвестный шаг и неверное объявление очереди
отклоняются до создания run snapshot. [Бюджеты](../deployment/COMPUTE_BUDGETS.md).

Для обучения новый прибор объявляет `ApplicationPlugin.training_domains`:
адаптер исходного состояния/ресурсов, graph encoder, decoder features, внешние
маски действий, выбор учителя и структурный checker. Его реализация остаётся в `plugins/training`, регистрация —
в `scenarios`. Формат и пример: [канонический учебный вход](../scenarios/training/INSTANCES.md).
Inference и benchmark используют `runtime_scheduler`/`native_calls` того же
адаптера; поддерживаемые сценарии learned engines определяются составом
проекта. Структурный поиск L1/L2 вызывает объявленный teacher.
Выбор solver, паспорт и кэш описаны в [контракте учителя](../scenarios/training/TEACHERS.md).
L3/L4 используют отдельные экземпляры engines из этих же plugins; сохранённая
граница и необязательные preflight/output hooks адаптера описаны в
[учебном исполнении](../scenarios/training/EVALUATION.md).
Имена сценариев не перечисляются в общей схеме входа; неподдерживаемый
graph/action contract отвергается до подготовки тензоров.

Пример сценарной проекции общей сущности —
[контракт наблюдений КА](../scenarios/spacecraft/OBSERVATIONS.md): `ScenarioTask`
читает `ObservationGoal` и подтверждения уровней, а клиент из `scenarios/ui`
показывает результат. Предметные группы и статусы не добавляются в `domain`.

Общие [ёмкости и совместимость действий](../planning/CONCURRENT_ACTIONS.md)
описаны без типов приборов в `domain/concurrent_resources.py`. Адаптер GDS
лежит в `plugins/scheduler/concurrent_resources.py`; размещение бортовой
аппаратуры относительно команд корпуса — в `plugins/scheduler/spacecraft/spacecraft_parallel.py`.
Два БРТК создаются в `scenarios/spacecraft/spacecraft_downlink.py`, учёт копий данных
находится в `plugins/twin/spacecraft/spacecraft_downlink.py`. Новый прибор добавляет
свою модель в эти разрешённые зоны, используя существующие MSB цели/действия.

L3 возвращает типизированные снимки. В `TwinRunResult.executed_actions`
передавайте независимые `action.clone()`, если те же действия входят в
`schedule.actions`: закреплённый MSB помечает повторные объектные ссылки
как `<cyclic reference>`, такой JSON нельзя восстановить как `list[Action]`.
Это правило относится и к тестовым twin. Числовые поля telemetry требуют
`telemetry_units`; отсутствие единицы запрещает использовать поле как objective.

Скалярные сводки исполнения возвращаются в `TwinRunResult.metrics` с
`metric_units`. Общий L1 читает эти поля по `source=execution`, не импортируя
модели отдельных приборов. Собственный twin заполняет их в своём плагине;
неизвестные значения оставляет `None`. Антенный twin использует
`outer/antenna/minimum_slew.py`, twin КА — `outer/spacecraft/spacecraft_metrics.py`.
См. [определения метрик КА](../scenarios/spacecraft/OBJECTIVES.md).
Новый показатель не требует MSB entity, routine или ветки в общем workflow.

Для обучения L3 объявляет происхождение физических меток внутри своего
плагина. Общий сборщик не превращает все числа `final_state` в targets:

```python
from mission_planner.plugins.twin.label_sources import empty_sources, origin, state_field

labels = empty_sources()
state_field(labels['state'], result.final_state, ['detector', 'dose'],
            origin('my_instrument.detector', 'absorbed_dose', 'Gy', 'calibrated_model'))
labels['telemetry']['dose'] = origin('my_instrument.detector', 'absorbed_dose', 'Gy', 'calibrated_model')
result.provenance['label_sources'] = labels
```

В `execution` аналогично объявляются поля `result.metrics`; единицы обязаны
совпадать с `metric_units`/`telemetry_units`. `state` содержит точные JSON пути,
producer, quantity, unit и fidelity для выбранных числовых компонентов.
Пустой `state` явно исключает diagnostic snapshot из обучения. Для непустого
состояния отсутствие паспорта является ошибкой. Объявление принадлежит
реально вызванному twin, а не общему training adapter сценария, поэтому
другой twin того же прибора может иметь другие источники.
См. [контракт физических меток](../scenarios/training/LABELS.md#источник-каждой-физической-метки-18).

Научный плагин также объявляет семантику своих учебных меток. Например,
внутри `infer(dataset)` после получения `ScienceEvaluation`:

```python
from mission_planner.plugins.science.label_sources import declare

return declare(result, dataset, producer='my_instrument.inference',
               kind='validated_science_outcome', information=('fisher_matrix',),
               quality_metrics=('reconstruction_error',),
               overrides={'geometric_proxy': 'fast_estimate'})
```

Поля перечисляются явно, единицы берутся из `result.metric_units`, fidelity —
из результата. Для целиком приближённого результата задайте `kind='fast_estimate'`.
Упрощённая information-модель внутри другого результата может отдельно задать
`information_kind='fast_estimate'`. Добавьте `label_sources.py` в
`IMPLEMENTATION_FILES` движка, чтобы его версия участвовала в паспорте.
Составной плагин сохраняет descriptors дочерних результатов и уточняет пути
до них, как `science/spacecraft/spacecraft_mission.py`. Новый прибор не дописывает MSB
операции, сущности `domain` или общие HTTP-маршруты.
См. [полный контракт L4](../scenarios/training/LABELS.md#научные-метки-l4-20).

Общие измерения `evaluate` хранят wall time и фактические входы полных L3/L4
методов отдельно от научного графа MSB. Плагин отмечает измеряемый метод
декоратором `ports.execution_measurements.measured_engine_method`; отсутствие
этой границы означает неизвестный счётчик. Специальные счётчики плагина
регистрируются через `measurement_scopes`, без изменений ядра.

## Потоковая ресурсная модель

Необязательный `twin.resource_ledger(**configuration)` возвращает реализацию
`plugins.twin.resource_ledger.ResourceLedger`. Метод `evaluate(schedule,
sample_sink=..., violation_sink=..., control_check=...)` выдаёт строки общей
временной оси и возвращает `ResourceLedgerReport` со статусом, coverage,
единицами, конечным состоянием и ограниченной страницей нарушений.
`control_check` должен вызываться до следующего шага; исключение отмены не
превращается в label физического отказа.

`EvaluateResourceLedger` регистрируется через обычный `ApplicationPlugin.tasks`.
Он сохраняет полные JSONL-потоки в ProjectStore CAS и публикует `DataProduct`.
В generic task нет имён приборов и их ресурсов. Данные новых моделей не
заполняются полями АКБ/SSD; неизвестный лабораторный прибор проверен отдельно.
Ресурсная допустимость относится к объявленной модели и не заменяет L2/L3/L4.
Пример модели КА и границы streaming — [ресурсы](../scenarios/spacecraft/RESOURCES.md#потоковый-ресурсный-контур).

## Имена входных файлов прибора

Файлы модели и её нестандартные JSON-ключи объявляет установленный плагин:

```python
from mission_planner.app.extensions import ApplicationPlugin

plugin = ApplicationPlugin(
    name='laboratory.detector',
    configuration_files=('detector-response.dat',),
    configuration_file_keys=('response_table',),
)
```

Общий HTTP-обработчик принимает объявленные имена в `path`, `filename`,
полях с окончаниями `_path`, `_file`, `_directory` и в дополнительных ключах
плагина. Проверка проходит рекурсивно по словарям/спискам и повторяется для
сохранённого объекта перед исполнением. Пустая композиция плагинов не имеет
разрешённых модельных файлов. Объявления задаются кортежами уникальных имён;
абсолютные пути, разделители каталогов и `.`/`..` в них запрещены.

Объявление разрешает **имя**, но не устанавливает файл, не подтверждает его
содержимое и не публикует его по HTTP. Модель отвечает за разрешение имени в
собственном хранилище, проверку версии/hash и свою структурную валидацию.
Исполняемые команды и рабочие каталоги проекта по-прежнему запрещены.
Ссылки `ArtifactRef` и записанные пути в provenance сохраняют прежний отдельный
контракт. JSON пользователя не расширяет список файлов сервера.

Штатные имена SOAP и ключ `vtk_coeffs` принадлежат
`soap_adapter.payload`; композиция `scenarios/builtin.py`
подключает их через тот же интерфейс. Другой прибор не изменяет `api.py`.
Описание своих файлов в редакторе плагин добавляет через `configuration_entries`.
`test_configuration_files.py` проверяет штатную декларацию, чужой прибор,
запрет произвольных путей и реальные HTTP-запросы без запуска движков.


Уровень определяет контракт входа и выхода; сценарий определяет, какую физику
плагин понимает. Например, `FisherScienceEngine` содержит именно модель ПВЗ,
хотя матрица Фишера как математический объект применяется гораздо шире.
В классе каждого движка есть `SCENARIOS`. Список попадает в `EngineSpec`,
API-каталог, UI-справку и паспорт расчёта. `EngineRegistry.resolve()` отвергает
несовместимый профиль с `ENGINE_SCENARIO_MISMATCH`.

Предметные экспорты также остаются в `scenarios`: `spacecraft_report.py` и
`svlbi_report.py` используют `spacecraft_report_common.py` для общих полей
космического сегмента, сохраняя разные JSON-контракты. Их read-only обработчики
регистрируются как tasks существующего `run_task`. Другой прибор не обязан
использовать ресурсный отчёт КА и не добавляет собственную операцию MSB.

| Уровень / модуль внутри `plugins/` | Сценарии | Физическая ответственность |
|---|---|---|
| L1 `outer/spacecraft/mission.py` | только spacecraft | Назначение целей кампаний через MILP, резервирование внешних сеансов |
| L1/L2 `outer/nsga.py`, `domain/block_decisions.py` | antennaarray, spacecraft, svlbi | [Поиск начала целого блока](../planning/BLOCK_SEARCH.md), сохранение вложенных версий и временной сетки; без модели ресурса или новой научной метрики |
| L2 `scheduler/preferences.py`, `domain/preferences.py` | antennaarray, spacecraft, svlbi | Общие пользовательские [soft constraints](../planning/SOFT_CONSTRAINTS.md), native unary/pair callbacks и независимый отчёт; без физической модели |
| L2 `scheduler/formulas.py`, `domain/formula_constraints.py`, `domain/precedence.py` | antennaarray, spacecraft, svlbi | Общие [hard формулы и разрывы](../planning/HARD_CONSTRAINTS.md), области snapshot/PlanNode и точные секунды; состояния приборов здесь нет |
| L1 `outer/antenna/antenna.py` | только antennaarray | Назначение ScanIntent окнам по явным временным решениям; без оценки науки |
| L1 `outer/antenna/minimum_slew.py` | только antennaarray | Подключаемые через execution objectives время самого медленного перенаведения и суммарный угловой путь из L3; путь не называется механической работой |
| L1 `outer/svlbi.py` | только svlbi | Явное назначение batch окнам фиксированного сеанса; без научной эвристики и SD MILP |
| L1 `outer/learned.py` | antennaarray, spacecraft, svlbi | Экспериментальный value отбор offspring перед настоящими L2–L4; Pareto архив содержит только реальные оценки |
| L1 `outer/nsga.py` | antennaarray, spacecraft, svlbi | Общий поиск по явно выбранным objective metrics; физика вызывается через L2–L4 |
| L3 → L1 `outer/spacecraft/spacecraft_metrics.py` | spacecraft, svlbi | Сводки полного исполнения и явно нормированные ресурсные запасы; [определения](../scenarios/spacecraft/OBJECTIVES.md) |
| Физика L3 `physics/spacecraft/reaction_wheels.py` | spacecraft, svlbi | [Импульс заклинивания ротора](../scenarios/spacecraft/WHEEL_FAILURE.md); самостоятельный переход, native событие SOAP пока не реализовано |
| L1 `outer/antenna/antenna_decisions.py` | только antennaarray | Переменные выбора источника и состава сети, чтение фактического выбора L2 |
| L1 `outer/spacecraft/spacecraft_decisions.py` | spacecraft, svlbi | Roll целей, scan reference и связанных калибровок; protected действия сохраняются |
| L2 `scheduler/mission.py` | antennaarray, spacecraft, svlbi | Общий механизм последовательных окон и воспроизведение prefix; требования SOAP и управление моментом относятся только к КА |
| L2 `scheduler/antenna/antenna_windows.py` | только antennaarray | Автоматический цикл локальных GDS окон с повторной проверкой истории приводов |
| L2 `scheduler/antenna/antenna_visits.py` | только antennaarray | Native callback полного расписания для min/max revisit и серий секторов; общий с checker контракт в `plugins/scheduler/antenna/antenna_visit_rules.py`, без моделей ресурсов КА |
| L2 `scheduler/svlbi_windows.py` | только svlbi | Профиль многосуточного сеанса, локальные сетки и итоговая иерархия batch; [инструкция](../scenarios/svlbi/SVLBI_SESSION.md) |
| L2 `scheduler/spacecraft/calibration.py` | только spacecraft | Выбор Single Dish калибратора из подтверждённого каталога с проверкой полной цепочки |
| L2 `scheduler/svlbi_calibration.py` | только svlbi | Выбор калибратора тройки, его service, качество каталога, станции и реальные перенаведения |
| L2 `scheduler/spacecraft/momentum.py` | spacecraft, svlbi | Вставка разгрузок на явной сетке после native насыщения или по запросу L1; измеренное время стабилизации и полный повторный L3 |
| L2 `scheduler/learned.py` | antennaarray, spacecraft, svlbi | Общий learned policy/value, внешние masks, GDS repair/fallback; model contract ограничивает область применения |
| L2 `scheduler/gds_adapter.py` | antennaarray, spacecraft, svlbi | Общая компиляция окон/целей/ресурсов в GDS и repair |
| L2 `scheduler/antenna/antenna_callbacks.py` | только antennaarray | Видимость и время перемещения наземных антенн |
| L2 `scheduler/spacecraft/spacecraft_callbacks.py` | spacecraft, svlbi | Причинный prefix replay SOAP, бюджет нативных проверок, явные перенаведения |
| L2 `scheduler/checker.py` | общая структура + сценарные dynamic passes | Окна, mutex, обязательные цели, locked state, затем физические ограничения сценария |
| L3 `twin/antenna/antennaarray.py` | только antennaarray | Приводы az/el, wrap, готовность станций и исполнение сканов |
| L3 `twin/spacecraft/soap_twin.py` | spacecraft, svlbi | Ориентация, маховики, исполнение КА через SOAP; transition oracle |
| L3 `twin/spacecraft/spacecraft_resources.py` | spacecraft, svlbi | Ресурсы КА; GP2–5/форматтер/SSD относятся к svlbi hardware profile |
| L3 `twin/label_sources.py` | общий контракт | Явные числовые поля и происхождение; не знает приборов |
| L3 `twin/spacecraft/spacecraft_label_sources.py` | spacecraft, svlbi | Раздельные паспорта SOAP, ресурсов и инженерных ограничений |
| L3 `twin/antenna/antenna_label_sources.py` | только antennaarray | Источники кинематики наземной сети |
| L3 `twin/spacecraft/spacecraft_thermal.py` | spacecraft, svlbi | Входы теплового узла до SOAP; проверка чисел не подтверждает калибровку реального аппарата |
| L3 `twin/spacecraft/spacecraft_propulsion.py` | spacecraft, svlbi | Перенос native расхода топлива, неизвестный хвост, запрет двойного учёта; результат Python SoapAdapter |
| L3 `twin/spacecraft/spacecraft_dump_feedback.py` | spacecraft, svlbi | Измеренные импульс/остаточный момент/скорость; длительность стабилизации и причинный запрет последующей науки |
| L3 `twin/spacecraft/spacecraft_dump_failures.py` | spacecraft, svlbi | Именованное проектное требование 3600 s после выбранных разгрузок; передача длительности в общий recovery, без изменения команд и native измерений |
| L3 `twin/spacecraft/spacecraft_wheels.py` | spacecraft, svlbi | Проверка исходных I_z ω до первого выходного шага SOAP; нарушение в прошлом нельзя исправить будущей разгрузкой |
| L3 `twin/spacecraft/spacecraft_geometry.py` | spacecraft, svlbi | Углы телескопа/экрана и геодезический горизонт связи |
| L3 `twin/spacecraft/native/resource_core.cpp` | spacecraft, svlbi | Численное ядро балансов; не используется антенной сетью |
| L4 `science/astrometry/antennaarray.py` | только antennaarray | Baseline delays, atmosphere/clocks, ПВЗ, GLS/Schur/FIM |
| L4 `science/label_sources.py` | общий контракт | Явные источники научных меток и ссылки на information/inference; без распознавания приборов |
| Training `training/science_labels.py` | общий контракт | Проверка L4, сводка §20 и сохранение CAS; предметную семантику объявляет science-плагин |
| L4 → L1 `science/antenna/antenna_quality.py` | только antennaarray | Участие станций, заданные quality weights, разреженные HEALPix распределения и энтропия; отдельно от точности ПВЗ |
| L4 `science/antenna/antenna_scope.py` | только antennaarray | Сохраняемые моделируемые случайные ошибки, включённые систематики и пока отсутствующие эффекты |
| L2–L4 `physics/antenna/antenna_horizon.py` | antennaarray и наземные станции svlbi | Локальная [маска горизонта](../scenarios/antenna/ANTENNA_HORIZON.md), без ресурсной модели КА |
| L3/L4 `twin/antenna/antenna_failures.py` | только antennaarray | Реестр девяти типов отказов; изменение явных входов; data_link_outage остаётся not_modeled |
| L3 `twin/fault_dispatch.py` | любой установленный twin | Выбор адаптера именованных отказов через `failure_model()`, без списка приборов |
| L3 `twin/parameter_sampling.py` | любой установленный twin | Общий preflight полного условного распределения страты, единицы и PSD |
| L3 `twin/spacecraft/spacecraft_parameter_failures.py` | spacecraft, svlbi | Gaussian covariance только физических входов SOAP; отдельная от общих механических/научных распределений |
| L3 `twin/spacecraft/spacecraft_failures.py` | spacecraft, svlbi | Энергетические входы, отключение аппаратуры и диспетчеризация масок данных; границы в FAILURES.md |
| L3 `twin/spacecraft/spacecraft_hardware.py`, `spacecraft_storage.py` | spacecraft, svlbi | Явная мощность отключённого состояния, запись исправных полос, FIFO и происхождение потерь SSD |
| L3/L4 `twin/spacecraft/spacecraft_links.py` | spacecraft, svlbi | Явные ID бортовых каналов и наземных станций, интервалы приёма/наблюдений и сохранение исправных baseline |
| L4 `science/spacecraft/spacecraft_masks.py` | spacecraft, svlbi | Точные маски по времени и полосам, калибровки и экспозиция без усреднения полос |
| L4 → L1 `science/degradation.py` | любой научный плагин со скалярными метриками | Парные разности в единицах модели, weighted mean/CVaR и явная масса неизвестной науки |
| L4 `science/antenna/antenna_masks.py` | только antennaarray | Потеря пригодных задержек выбранного скана; физическое состояние L3 сохраняется |
| L4 → L1 `science/antenna/antenna_statistics.py` | только antennaarray | Условные bias/std/RMSE/coverage из сохранённых параметров ПВЗ; не запускает ансамбль |
| L4 `science/spacecraft/spacecraft.py` | только spacecraft | Single Dish exposure completion, явно proxy; SNR/Fisher остаются null |
| L4 `science/spacecraft/spacecraft_mission.py` | только spacecraft | Делегирование сохранённым SD/SVLBI профилям, отдельные datasets и изображения фиксированных сеансов |
| L4 `science/svlbi.py` | только svlbi | Visibility, uv, восстановление изображения, SSIM/NRMSE |
| L3/L4 `twin/uncertainty.py` | общий MC; явно отмеченные антенные ветки | CRN, fault strata, CI/CVaR; EOP bias/RMSE только для ПВЗ-контракта |
| L2–L4 → L1 `twin/antenna/antenna_recovery.py`, `antenna_metrics.py` | только antennaarray | Событие → native repair → L3/L4; взвешенные случаи и сохранение науки по [явному контракту](../scenarios/antenna/ANTENNA_RECOVERY.md) |
| L2–L4 → L1 `twin/recovery.py` | общий | Контракт `twin.recovery_model()`, локальный repair, парные скалярные метрики L4; [инструкция](../planning/RECOVERY.md) |
| L2/L3 `twin/spacecraft/spacecraft_recovery.py` | spacecraft/svlbi | Защита прошлого, время доступности, FIFO и проверка данных будущих целей; не нужен другим приборам |

Совместимость интерфейса не равна полной научной валидации сценария.
Именованные отказы требуют явного `spec.capabilities.fault_models` выбранного
движка. Для потери скана observer дополнительно объявляет
`scan_observation_masks=true` и возвращает пригодные `records[].scan_id`.

### Именованные отказы нового прибора

Необязательный метод L3 `failure_model()` возвращает установленный модуль
или объект с тремя методами:

```python
validate_named_failures(scenario, registry, configuration, *, schedule=None)
apply_failures(schedule, failures)
failure_catalogue()
```

Первый проверяет физические входы, поддерживаемые L3/L4 и конфликты с
`changes`/`parameters`; он вызывается до F1 и ансамбля. Идентификаторы
действий можно окончательно проверить при переданном `schedule`.
Второй изменяет только принадлежащую реализации копию плана; третий возвращает
JSON-описание возможностей и границ модели. Новый прибор реализует этот
адаптер в `plugins/twin`, научные эффекты в `plugins/science`, физические
отношения в `physics`, конфигурацию в `scenarios`. Специальная сущность
или операция MSB, изменения `domain` и импорт из входного JSON не нужны.
Включите файл адаптера в `IMPLEMENTATION_FILES` класса twin.

Если именованный отказ описывает случайные параметры, добавьте необязательный
`sampling_override(scenario, stratum)`. Возвращайте `None` для обычного входа
либо `{"distribution": {"parameters": [...], "parameter_covariance": [...]},
"failures": [...]}`. Распределение полностью заменяет общее только в этой
страте. `failures` содержит остальные детерминированные события: случайная
декларация уже потреблена sampler. Не подменяйте её присваиванием среднего
в `apply_failures`; прямой вызов без выборки должен отклоняться.

Общий preflight проверяет форму, существующие пути, единицы и всю covariance
до F1; sampler сохраняет CRN и передаёт конкретные значения в обычный
`fault_variant`. Ошибки native реализации не вызывают повторной выборки.
Сопоставление неопределённости с физическими параметрами, допустимость
сочетаний отказов и запрет переписывания истории принадлежат адаптеру.
Пример отдельного неизвестного прибора — `tests/spacecraft/test_parameter_failures.py`.

Плагин без именованных отказов не обязан реализовывать этот метод. Его
обычные номинальные расчёты и явные случайные параметры остаются доступны.
`test_science_degradation.py` проверяет контракт на произвольном лабораторном
приборе с обычными `ScheduleCandidate`, `TwinRunResult` и `ScienceEvaluation`.
Общий [контракт научных потерь](../reference/UNCERTAINTY.md#потеря-научных-метрик)
не требует изменений ядра для новой скалярной метрики.

## Собственная переменная L1

`OuterOptimizer(decision_handlers={"my_variable": handler})` и
`DecisionCodec(..., handlers={"my_variable": handler})` принимают доверенные
обработчики из установленного кода `plugins/outer`. Общие `config`, `decision`,
`duration`, `preferred_start`, `block_start` остаются зарезервированы.
Обработчик реализует `apply(intent_copy, spec, value)` и
`repaired(spec, evaluation, requested)`. Первый согласованно меняет копию
задачи, второй возвращает фактическую координату допустимого результата L2.
Опциональный `validate(intent, variables)` проверяет весь набор до поиска.
Такой обработчик не добавляет новую сущность, операцию MSB или HTTP-маршрут.
Общий отчёт L1→L2 сравнивает также непрозрачные `goal.parameters` с фактическими
параметрами действий. Ключи и физические единицы прибора в `domain` не перечисляются;
без отдельного контракта единицы в этом diff остаются неопределёнными.

При отсутствии аргумента используется композиция `scenarios/builtin.py`:
антенные choices и [roll КА](../scenarios/spacecraft/ORIENTATION.md).
Пустой словарь оставляет только общие переменные. Новый прибор регистрирует
свой движок с собственным `SCENARIOS` и набором обработчиков через его
`ApplicationPlugin`.

Имя класса, исходник, `IMPLEMENTATION_FILES`, `IMPLEMENTATION_PACKAGES` и
результат необязательного `handler.provenance_inputs()` входят в идентичность
поиска. Файлы указываются относительно модуля конкретного класса; при
наследовании из другого модуля пути нужно объявить для этого расположения.
Если обработчик имеет настройки, влияющие на результат, он обязан вернуть
их через `provenance_inputs()`. Замена обработчика или его настроек отменяет
совместимость checkpoint. Код из JSON проекта не импортируется.
Общий uncertainty workflow применяет этот контракт только по объявленной
возможности; другой пользовательский plugin не обязан иметь такие records.
Контракт `scenarios/svlbi_sequence.py` связывает L2 checker, L3 masks и L4
visibility для КРСДБ, включая fixed sessions внутри spacecraft. Он не
подключается к antennaarray; подробности в [SVLBI_SEQUENCE.md](../scenarios/svlbi/SVLBI_SEQUENCE.md).
`scenarios/svlbi_calibration.py` задаёт отдельный от Single Dish контракт
каталога и сканов; подробности в [SVLBI_CALIBRATION.md](../scenarios/svlbi/SVLBI_CALIBRATION.md).
`scenarios/astrometry/alma_flux.py` и `plugins/calibration/operations.py` загружают явно запрошенную
версию flux для spacecraft/svlbi. Этот сетевой адаптер не вызывается внутри
L2/L3 и не назначает характеристики компактности или стабильности.
`scenarios/spacecraft/spacecraft_propulsion.py` задаёт связанный контракт разгрузки и
стабилизации для КА и КРСДБ; L2 проверяет порядок, L3 — фактическое состояние.
Подробности и native tutorial: [DUMP_STABILIZATION.md](../scenarios/spacecraft/DUMP_STABILIZATION.md).
Фактически проверенные возможности отмечаются в
[IMPLEMENTATION.md](../audit/IMPLEMENTATION.md). Не подключайте ПВЗ science engine к
обычной фотометрии КА только потому, что обе задачи используют covariance.

## Новый модуль

Числовые выходы должны сопровождаться единицами: `TwinRunResult.telemetry_units`, `TwinRunResult.metric_units`,
`ScienceEvaluation.metric_units`, `PlanEvaluation.objective_units`.
См. [контракт, пример и проверку единиц](../reference/METRIC_UNITS.md). Неизвестная единица
не выводится из имени поля или декларации цели пользователя.

Для случайных физических входов реализуйте `configuration_unit(path, scenario)`:
верните единицу числового поля относительно `scenario.config`, либо `None`,
если ваш модуль не использует этот вход. Метод не запускает моделирование.
При совпадении деклараций нескольких выбранных плагинов их числовые единицы
должны совпадать. Таблицу helper-файла включите в `IMPLEMENTATION_FILES`.
Общий assessment переводит mean и полную covariance в эти единицы до выборки;
подробности и формула — [в инструкции ансамблей](../reference/UNCERTAINTY.md).

1. Выберите уровень и существующий сценарий. Специфический код поместите в
   файл или каталог с именем сценария; общий алгоритм явно пометьте общим.
2. Реализуйте контракт из `ports/engines.py`. В class docstring объясните,
   какие физические величины принимает и возвращает модуль и где применим.
3. Объявите `SCENARIOS = ("antennaarray",)` либо другой точный список.
   Создайте `EngineSpec` через `engine_spec(...)` с новым уникальным id.
   Для внешнего кода объявите helper/native файлы и пакеты по
   [контракту версий](PROVENANCE.md#внешний-плагин); основной файл учитывается автоматически.
4. Зарегистрируйте класс через `ApplicationPlugin.register_engines` своего
   сценарного модуля либо передайте готовый `EngineRegistry` в `MissionPlanner`. Project JSON выбирает только id;
   он не содержит импортируемый Python entrypoint.
5. Настройте `EngineProfile` сценария. Проверьте Python workflow, отказ на
   несовместимом сценарии, физические единицы, hard constraints и provenance.
6. Добавьте tutorial и источники инженерных формул. Отсутствующая модель должна
   сообщать об этом; произвольный score не заменяет физическую метрику.

L4 observation plugin явно реализует `exposure_actions(schedule)`: список ID
действий, длительность которых входит в научную экспозицию этого сценария.
Необязательный `observation_assessment(execution, dataset)` возвращает
`{"success": bool | None, "usable_exposure_s": float}`. Секунды должны быть
конечными, неотрицательными и не превышать физически исполненную экспозицию.
Он позволяет прибору определить пригодность данных отдельно от физического
исполнения. Общему ансамблю не нужны имена видов наблюдений или полей прибора.
Смысл экспозиции при нескольких полосах/каналах документирует сам плагин.
Возврат `None` означает отсутствие дополнительной оценки данных: остаётся
физическая экспозиция, а `observation_success` неизвестен. Составной движок
перед именованным отказом проверяет способности каждого выбранного L4 делегата.

`exposure_actions` используется общей [оценкой отказов](../reference/UNCERTAINTY.md) и execution objective;
служебные действия нельзя автоматически считать потерянной экспозицией.

Для нового вида эксперимента задайте новый строковый `ScenarioSnapshot.scenario`
и явный профиль движков в `scenarios`. Общие типы и реестр операций менять
не требуется. Обучение использует модели именно этого физического сценария.

Ссылочные параметры целей объявляются в `ScenarioSnapshot.goal_reference_fields`:
`{"predecessor": "one", "companions": "many"}`. Общий алгоритм
`domain/goal_references.py` перепривязывает только эти поля. Декларации штатных
приборов находятся в `scenarios/goal_references.py`; новая модель не дописывает
туда чужую ветку, а передаёт свою декларацию при сборке snapshot.
Подробнее — [перенос связей](../planning/HIERARCHY.md#связи-при-вставке).

Каталоги и ответы поставщиков используют `DataProduct`, предварительный поиск —
`CandidateSearchResult`. Предметные фабрики и проверки не создают классы MSB.
Формат и полный пример расширения описаны в [DATA_CONTRACTS.md](DATA_CONTRACTS.md).

Антенный workflow не импортирует `twin/spacecraft/spacecraft_resources.py` и его C++
extension. Это проверяется отдельным Python process в тестах. Общие аппаратные
описания, например границы диапазонов, лежат в `physics/instrumentation/instrument_bands.py`.
Общие `MissionAllocation`, `MissionProgress` и хэш назначения находятся в
`domain/mission.py`; каталог ICRF3 — в `scenarios/data_products.py`.
Антенные L4 показатели темпа и накопления точности выделены в
`plugins/science/antenna/antenna_metrics.py`. Они не являются метриками всех сценариев.

Для программы с фиксированными КРСДБ-сеансами сохраняется исходный профиль
Single Dish и профиль каждого сеанса. Композитный L4 выбирает оба из registry,
не создавая обязательной зависимости обычного SD workflow от visibility.
Контракт и пример: [FIXED_SESSIONS.md](../scenarios/spacecraft/FIXED_SESSIONS.md).

## Запись учебных оценок

Для учебных expensive labels собственный `AssessmentMode.run` принимает
`rollout_recorder` и оборачивает каждый полный L3/L4 в `rollout_scope`.
Контракт не содержит полей конкретного прибора; context формирует сам плагин.
Пример, individual passports, ошибки и native hooks:
[вложенные расчёты robustness](../scenarios/training/ROLLOUTS.md).

## Обработчики библиотечных процедур

Полное соответствие видов действий КРСДБ, общих MSB сущностей и команд SOAP
приведено в [контракте действий](../scenarios/svlbi/ACTIONS.md).
Время перенаведений определяется командой `parameters.soap.kind=slew`,
независимо от имени процедуры. Отсутствующая модель криовосстановления
отклоняется встроенным twin до native вызова; новое имя действия само по себе
не добавляет физический эффект.

`plugins/scheduler/antenna/antenna_routines.py` относится к antennaarray;
`plugins/scheduler/spacecraft/spacecraft_routines.py` — к spacecraft/svlbi. Общая фабрика цели
находится в `plugins/scheduler/routine_common.py`, установленный registry — в
`app/routines.py`. Команда `instantiate_routine` связывает сохранённую
`RoutineDefinition` с обычным входом L2, не меняя ядро GDS. Модели ресурсов КА
не подключаются к антенному обработчику. Интерфейс, ограничения прерываний
и порядок расширения описаны в [ROUTINES.md](../planning/ROUTINES.md).

Для повторного использования связанной процедуры в составном эксперименте
компилятор может реализовать `recompile_bound(definition, goal, scenario, *, engines)`.
Метод возвращает проверенную `ObservationGoal` с тем же исполняемым контрактом.
`RoutineRegistry.rebind` проверяет равенство полей, сохраняет исходную привязку
и закрепляет новый исполнительный профиль. Сценарная композиция задаёт
фактический дочерний контекст науки; компилятор проверяет его совместимость
с моделью прибора. Отсутствие поддержки не обходится правкой provenance.
См. `scenarios/spacecraft/spacecraft_session_routines.py` для композиции КА/SVLBI;
код в `domain.routines` остаётся общим и не перечисляет эти сценарии.

## Условия процедур в собственном двойнике

Плагин, исполняющий динамические предусловия и abort_conditions, объявляет
`spec.capabilities["routine_conditions"]=True`. Встроенные фабрики отклоняют
условия при отсутствии этой capability. Область состояния остаётся сценарной:
антенные q/v не требуют модели АКБ/SSD, а источники SOAP и ресурсов доступны
только космическим сценариям. Способы расширения приведены в [ROUTINES.md](../planning/ROUTINES.md).

Общий `domain.routine_conditions.first_termination(schedule, samples)` принимает
поставщик `samples(action, rule, entry_only)` с упорядоченными отсчётами
`time_s`, `values`, `units` и, при необходимости, `resource_id`. Поставщик обязан
дать состояние точно на входе действия. Переменные связываются через
`expression.state_fields`; новые источники состояния реализуются в установленном
плагине. Не подставляйте неизвестные поля или промежуточные состояния из других
времён. Успешный предикат не отменяет физическую проверку модели.

При срабатывании плагин сохраняет фактическое состояние и его временные метки,
прекращает публикацию будущих измерений и возвращает failure feedback. Это
завершение прогноза, не команда аварийного торможения. Если движок пакетный,
учитывается весь фактически выполненный расчёт, даже если опубликован только
его префикс. Не укорачивайте исходный slew ради получения состояния отсечки:
так изменится профиль управления до события.


## Проверка плана и управление исполнением

Общая операция `check` вызывает `SchedulerEngine.check(schedule, twin=...,
revalidate_block_configuration=..., dynamics=True)`. L2 получает выбранный в профиле L3;
общая операция не выбирает проверяющую функцию по имени сценария. Если L2
не реализует независимую проверку, операция возвращает `ENGINE_CAPABILITY_MISSING`.
Для learned-планировщика проверку выполняет его классический L2.
F0 явно передаёт `dynamics=False`; это структурная проверка перед отдельным F1.
`assessment_annotations` содержит функции `(result, scenario)`, дополняющие
номинальный отказ F1 предметными данными; общая политика не импортирует физику
конкретного прибора.

Worker передаёт `RunControl` всем движкам с методом `bind_run_control(control)`.
`control.check()` проверяет бюджет и состояние задания, `control.cancelled()`
предоставляет опрашиваемый сигнал остановки внешнему процессу,
`control.progress(value)` публикует прогресс. Конкретный движок отвечает за
остановку запущенного процесса; общее приложение не обращается к SOAP по ID.

Параметры UI по умолчанию предоставляет `ApplicationPlugin.operation_defaults()`.
`ApplicationPlugin.scenario_workflows` объявляет маршруты общего запускателя.
`ScenarioWorkflow` содержит `input_type`, `prepare` и необязательные
`default_configuration`, `configure_parser`, `prepare_environment`.
`prepare(name, source, operation, attributes, configuration)` возвращает
непустую последовательность `(operation, JSON attributes)`; вычислений эта
функция не выполняет. Тип входа, JSON параметров и конфигурация проверяются
до создания проекта или задания. Каждый следующий шаг получает результат
предыдущего и исполняется в роли worker/trainer, объявленной самой операцией.

Пример доверенного плагина нового прибора:

```python
from mission_planner.app.extensions import ApplicationPlugin, ScenarioWorkflow
from mission_planner.domain import DataProduct

def prepare(name, source, operation, attributes, configuration):
    return [("run_task", {"task": "prepare_instrument", **attributes}),
            ("run_task", {"task": "evaluate_instrument", "configuration": configuration})]

plugin = ApplicationPlugin(name="instrument", tasks=(PrepareInstrument, EvaluateInstrument),
    scenario_workflows={"instrument": ScenarioWorkflow(input_type=DataProduct, prepare=prepare)})
```

Классы задач предоставляет тот же установленный plugin; worker должен иметь
его пакет в своём окружении. Пример для CLI без `--intent` задаётся через
`examples`. Общий JSON настройки передаётся как `--workflow-config`.
Домен обучения дополнительно объявляет `--training-config` и состав
`dataset → train`; домен аппарата — `--soap-root`. Общие MSB/HTTP операции
и `app/scenario_runner.py` для нового прибора не меняются.

Примеры, telemetry/plot providers и клиентские панели описаны в
[контракте веб-расширений](WEB_EXTENSIONS.md).

## Внешние входы оценки

`ApplicationPlugin.evaluation_inputs(intent)` возвращает сериализуемые
идентичности внешних входов конкретной задачи. Общий L1 cache добавляет их
в ключ кандидата и сверяет после вычисления. Провайдер не запускает модель.
Встроенный провайдер фиксирует EOP/JPL/каталоги ARIADNA только при выбранном
научном профиле. На уровне optimizer эти identities также входят в checkpoint.

## Связанные структурные решения L1

Обработчик `DecisionCodec` может объявить `finalize(intent, variables)`:
он вызывается один раз после присвоения всех обычных значений вектора.
Метод `activity(intent, spec)` возвращает `ACTIVE` либо `INACTIVE` с непустой
причиной. Запускатель сохраняет эти записи в `l1_variable_activity`; они
описывают применимость параметра, а не подтверждение физики. Обработчик
КРСДБ использует эти hooks для числа сканов и совместимости с длительностью/паузой.
