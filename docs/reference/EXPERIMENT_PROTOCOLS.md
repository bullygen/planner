# Зафиксированные протоколы и публикационные файлы

Протокол `experiment-protocol-1.0` связывает гипотезу, снимки входов,
методы, baseline, единицы и критерии, выборки, бюджеты, правила уточнения
и форматы результата. Это данные плагина в обычном `DataProduct`.
Схема поставляется в wheel; новые классы MSB или HTTP endpoints не нужны.

## Жизненный цикл

Вызовы выполняются на существующем `MissionPlanner` проекта:

```python
frozen = planner.run_task(planner.project,
    task="freeze_experiment_protocol", protocol=protocol_data)
revised = planner.run_task(frozen, task="revise_experiment_protocol",
    changes={"hypothesis": "Новая, отдельно проверяемая гипотеза"})
analysis = planner.run_task(frozen, task="analyze_experiment",
    run_names=[baseline_run_name, candidate_run_name])
summary = planner.run_task(analysis, task="experiment_analysis_view")
publication = planner.run_task(analysis, task="export_experiment")
```

`protocol_data` — полный JSON по схеме
`plugins/experiment/experiment/experiment-protocol-1.0.schema.json`, а имена запусков относятся
к сохранённым `experiment-run-1.0` данного проекта. Новые вычислительные
шаги используют обычную worker очередь; просмотр read-only.

Повтор замораживания идентичного протокола возвращает прежний объект.
Другие данные с теми же `protocol_id` и `revision` дают
`EXPERIMENT_REVISION_CONFLICT`. Изменение через revise создаёт следующую
версию с `parent_protocol_hash`; исходный объект не меняется. Timestamp
регистрации относится к проекту и сам по себе не доказывает, что автор
ещё не видел результаты внешних экспериментов.

Открытие `experiment_analysis_view` возвращает сохранённую статистику.
Экспорт не вызывает оцениватель или модель: он читает именно выбранные
раньше records, сверяет их hashes и строит файлы. Изменённый источник
вызывает ошибку, а не обновление прежнего вывода. Повторное скачивание
артефакта выполняется обычной границей ProjectStore.

## Что проверяется

- Методы, метрики, cases и seeds имеют уникальные ID; baseline входит в методы.
- Семейство относится ровно к одному split: train, validation, test,
  ood_test или hidden_benchmark. Один и тот же snapshot нельзя назвать
  независимыми families. Семантическое родство разных snapshots этим не доказано.
- Вход case и весь протокол имеют hashes; параметры сохраняют собственные
  паспорта. Размерности метрик и порогов уточнения сверяются конвертером единиц.
- Страты без обоснованных priors имеют `probability: null`. Заданное
  распределение должно быть полным, нормированным и иметь ссылки на источники.
- Для каждого результата сохраняются исходное значение/единица, нормализованное
  значение, источник, идентифицируемость, признак prediction, проверки,
  фактические ресурсы и provenance. Prediction не становится measurement.
- Нет источника, нужного вида проверки или необходимой идентифицируемости —
  метрика UNKNOWN с `value: null`. Отсутствующий resource receipt также UNKNOWN.
  Превышенный измеренный бюджет — INVALID. Недоступность не становится нулём.

В семействе `intent_evaluation` завершение процесса и `evaluation.feasible`
не заменяют статус научной оценки. Явный `ScienceEvaluation.inference.status`
сохраняется в проверке `science`: UNKNOWN, INVALID и NOT_AVAILABLE не
повышаются до VALID. Неопознанный объявленный статус даёт UNKNOWN;
для прежних оценивателей без этого поля продолжают действовать проверки
fidelity и идентифицируемости. Конечный диагностический счётчик при неизвестном
отклике прибора сохраняется в записи, но не делает запуск допустимой парой
для научного сравнения. Общий VALID требует подтверждённых structural,
dynamics и science проверок и допустимого результата pipeline.

`run_record` нормализует **предоставленный** исход; он не запускает физику
и не удостоверяет истинность произвольного `source_ref`. Исполнение и связь
с RunManifest обеспечивает следующий маршрут. Literal fixtures проверяют
нормализатор/экспорт отдельно и не являются результатами P1–P8.

## Реальные ячейки через существующую очередь

`ApplicationPlugin.experiment_families` регистрирует доверенные исполнители.
Протокол выбирает имя семейства, но не Python module/callable. Штатное
`intent_evaluation` принимает `case.snapshot = {"intent": <полный ExperimentIntent>}`.
Сценарий каждого intent должен совпадать с `scenario_id` протокола.
Метод содержит `scheduler`, `repair_limit`, необязательные `gds` options.
Метод не может задавать отдельный `gds.seed`: seed матрицы назначается
одновременно intent, scenario и GDS. Цели и L3/L4 профиль не подменяются.

Имена метрик в этом семействе имеют префикс источника: `science:sigma_xp_rad`,
`twin:<имя>`, `objective:<имя>`, `compute:wall_time_s`, `compute:cpu_time_s`,
`compute:peak_rss_bytes`, `compute:peak_gpu_vram_bytes`, `compute:simulator_calls`,
`compute:disk_bytes`. Единицу научной метрики предоставляет фактический producer;
для вычислительных полей действует фиксированный контракт receipt.

```python
matrix = planner.run_task(frozen, task="experiment_matrix")
store.save(planner.project.name, planner.project)
fingerprint = planner.project.fingerprint()
submitted = [jobs.enqueue(planner.project.name,
    row["operation"], row["object_name"], row["attributes"],
    owner="local-operator", expected_fingerprint=fingerprint)
    for row in matrix["requests"]]
# Обычная служба worker/trainer выполняет задания.
# После завершения процессов открыть сохранённый проект:
planner = MissionPlanner(store.open(project_id), artifact_store=store)
records = [planner.run_task(planner.project.get_item(frozen.name),
    task="collect_experiment_run", job_id=job["id"]) for job in submitted]
analysis = planner.run_task(planner.project.get_item(frozen.name),
    task="analyze_experiment", run_names=[record.name for record in records])
```

`experiment_matrix` — read-only список enqueue requests; чтение ничего не
запускает. Все ячейки следует поставить из одного исходного snapshot до
исполнения первой, чтобы результаты ранних jobs не увеличивали последующие
input projects. Один job выполняет одну ячейку. Владельцем
L2→L3→repair→L4 остаётся прежний `evaluate`.

`ScenarioTask.submission_budget` читает фиксированные пределы при enqueue
под project lock; конфликтующий override даёт `TASK_BUDGET_CONFLICT`.
CPU affinity, BLAS threads, wall/CPU/RSS и native counter связаны с этим
запросом. `simulator_calls=0` принудительно запрещает native вызов, включая
validation. Обычные задачи сохраняют прежние defaults. Для CPU-протокола
supervisor задаёт `CUDA_VISIBLE_DEVICES=""` до импорта библиотек.
GPU-протоколы пока отклоняются `GPU_ADMISSION_UNAVAILABLE`: GPU admission
и VRAM collector остаются частью W12; очередь trainer не доказывает наличие GPU.

Исполнитель сохраняет `experiment-case-outcome-1.0`, пока ещё без утверждения
о конечных ресурсах. После выхода child supervisor закрепляет
`execution-receipt.json`: hashes запроса, input project и RunManifest,
измерения, статус процесса и фактические CPU/BLAS настройки.
`collect_experiment_run` требует терминальный job и завершённый receipt,
сверяет выход с RunManifest и создаёт `experiment-run-1.0`. Повторный сбор
возвращает тот же immutable результат. PAUSED не считается завершением
или научным отказом. FAILED/CANCELLED сохраняются с причиной; превышенный
измеренный бюджет переводит запись в INVALID.

Scope ресурсов явный: wall time включает весь worker process и прежние
попытки; CPU/RSS измеряются периодически по дереву процессов, это не точный
kernel peak. CUDA VRAM=0 подтверждается отключением CUDA supervisor.
Disk — сохранённые job files и уникальные CAS payload результата, включая
повторно используемые blobs; это не peak physical allocation и пока не
отдельная runtime disk quota. Supervisor читает компактный список ссылок,
не материализует большой output project. Эти данные не удостоверяют
научную независимость families, manuscript readiness или hardware certification.

`intent_evaluation` поддерживает `restart_case`: незавершённая ячейка
повторяется из исходного snapshot с накопленным бюджетом job. Учебные
семейства могут регистрировать исполнителя для `run_training_experiment_case`
в существующей trainer очереди; собственный checkpoint-контракт должен
объявлять соответствующий плагин.

## Смысл сравнения

Парой служит один case и seed у baseline и candidate. Дубли ячейки матрицы
запрещены: нельзя незаметно выбрать лучший повтор. Split анализируется
отдельно. Для сравнения требуются VALID обеих записей и метрики, одинаковый
`model_identity`, а для вычислительных метрик ещё и `hardware_identity`.
Неизвестные, невалидные и несопоставимые пары сохраняются в счётчиках причин.

Положительное improvement означает улучшение candidate с учётом min/max.
Сначала усредняются парные изменения внутри family, затем средние families
получают одинаковый вес. Student CI относится к этим независимым единицам,
а не ко всем слотам/seed одной миссии. С одной family CI отсутствует.
Переполнение численного диапазона даёт явное отсутствие оценки/интервала.
Применимость Student approximation и независимость families задаёт научный
протокол; разные ID не доказывают независимость.

Неполное сравнение явно отмечено `conditional_on_joint_validity`; это
не безусловная оценка качества метода. Сводка никогда автоматически не
выставляет `research_conclusion_supported`, `manuscript_ready` или
`hardware_certified` в true. Статистический анализ пока хранит выбранные
records и парные значения в RAM; большие матрицы требуют дальнейшей
потоковой агрегации в рамках W07, а не увеличения локального memory guard.

## Состав экспорта и воспроизведение графиков

Форматы закреплены в `artifact_policy.formats`. Артефакты сохраняются
по SHA-256 в CAS, также доступен `publication.zip`:

| Файл | Содержимое |
| --- | --- |
| `protocol.json`, `analysis.json` | Зафиксированные входы и уже вычисленная сводка |
| `runs.json` | Все выбранные записи, включая INVALID/UNKNOWN |
| `measurements.csv`, `.parquet` | Строка на запись и метрику, исходные/нормализованные единицы, статусы и lineage |
| `comparisons.csv`, `.tex` | Оценки по families, интервалы, полнота пар; CSV содержит причины исключения |
| `comparison-NNN-NNN.svg`, `.pdf`, `.png` | Одна метрика на график, до 12 сравнений на страницу |
| `plotting.py`, `plotting-requirements.txt` | Самостоятельное повторное построение без APS и без расчёта миссии |
| `manifest.json` | Hash каждого файла, источники records и фактические версии библиотек |

JSON, manifest и plotting code включаются всегда. Пустая ячейка CSV,
JSON null и Parquet null обозначают отсутствие значения. TeX экранирует
специальные символы. Графики содержат число пар/families и предупреждение
об условности выборки; данные исключённых запусков остаются в таблицах.

Для Parquet нужен optional extra `asc-mission-planner[publication]`,
фиксирующий `pyarrow==21.0.0`. Используется порционная запись через
[ParquetWriter](https://arrow.apache.org/docs/21.0/python/generated/pyarrow.parquet.ParquetWriter.html),
без зависимости от pandas. Отсутствие extra вызывает
`PUBLICATION_DEPENDENCY_MISSING` до создания экспорта.

После распаковки bundle, **в каталоге распаковки**, графики строятся так:

```bash
python -m pip install -r plotting-requirements.txt
python plotting.py --directory . --formats svg pdf png
```

В локальной проверке отдельный процесс Python `-I` не импортирует APS,
а bytes SVG/PDF/PNG сравниваются с исходным экспортом. Это проверка
воспроизведения графиков в закреплённой среде, не научного эксперимента
из чистой установки. Для другой версии библиотек/шрифтов побайтовая
идентичность не обещается. Квота, отмена и временные файлы проверяются
до публикации результата; незавершённый экспорт не создаёт DataProduct.
