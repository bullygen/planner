# Результаты серии, сравнение и экспорт

Результат опыта должен хранить и число, и условия, при которых это число
получено. Поэтому запись отдельной ячейки содержит ссылки на вход, метод,
seed, проверки, физические показатели и измеренные затраты. Неизвестная
величина остаётся неизвестной даже тогда, когда процесс завершился без ошибки.

[Протокол и запуск](README.md) определяют матрицу заранее. Эта глава
описывает дальнейшее чтение и сравнение уже сохранённых исходов.

## `collect_experiment_run` — завершённый процесс и его запись

```python
record = planner.run_task(frozen_protocol, task='collect_experiment_run', job_id=job_id)
```

Сборщик принимает завершённое задание того же проекта и протокола.
Поддерживаются состояния процесса `COMPLETE`, `FAILED`, `CANCELLED`.
`PAUSED` ещё не является окончательным исходом. Кроме состояния очереди
нужна сохранённая запись завершения процесса с измеренными ресурсами.
Сверяются исходный запрос, вход проекта, паспорт запуска и результат.

Выход — `DataProduct` формата `experiment-run-1.0`. Его статус пригодности
не совпадает автоматически со статусом процесса:

| Статус записи | Смысл |
| --- | --- |
| `VALID` | Требуемые значения и проверки доступны в заявленной области |
| `INVALID` | Зафиксировано нарушение или превышение бюджета |
| `UNKNOWN` | Не хватает подтверждения, измерения или полной информации о ресурсах |
| `NOT_AVAILABLE` | Заявленный результат недоступен |

Неудачные случаи сохраняются. Успешное завершение Python-функции не делает
неопределимую научную величину измеренной и не отменяет нарушения L3.
Если одна из обязательных проверок отсутствует, исход не повышается до `VALID`.

## `run_record` — нормировка и проверка предоставленных данных

`run_record(protocol, ..., metrics, verified_scopes, checks, resource_usage,
provenance)` используется исполнителем и сборщиком. Функция не запускает
физику: она проверяет, что предоставленная запись относится к разрешённой
ячейке и тому же входу.

Каждая метрика имеет исходное значение и единицу, нормированное значение
в единице протокола, источник, статус и причину недоступности. Совместимые
единицы приводятся друг к другу; неправильная размерность не скрывается
за отсутствием подтверждения. Прогноз с `predicted=True` не считается
подтверждённым измерением. Если требуется определимость параметра, нужен
явный `identifiable=True`.

В `resource_usage` перечислены `wall_time_s`, `cpu_time_s`, `peak_rss_bytes`,
`peak_gpu_vram_bytes`, `simulator_calls`, `disk_bytes`. Неизвестное измерение
обозначается `None`. Ноль допустим, когда он известен, а не как замена
отсутствующего счётчика. Полнота ресурсов и превышение пределов входят
в проверку `compute_budget`.

<!-- example: runnable experiment_unverified_measurement -->
```python
from runpy import run_path
from mission_planner.plugins.experiment.experiments import ExperimentProtocol
from mission_planner.plugins.experiment.experiment_results import run_record

helper = run_path('scripts/antenna/reproduce_tiny_study.py')
protocol = ExperimentProtocol.from_dict(helper['protocol_definition']())
case = protocol.to_dict()['inputs']['cases'][0]
usage = dict.fromkeys(('wall_time_s', 'cpu_time_s', 'peak_rss_bytes',
                      'peak_gpu_vram_bytes', 'simulator_calls', 'disk_bytes'))
# Число приведено только для проверки API; никакого исполнения здесь не было.
record = run_record(protocol, case_id=case['case_id'], method_id='reference', seed=42,
    observed_input_hash=case['input_hash'], status='VALID',
    metrics={'objective:scheduled_time': {'value': 1000., 'unit': 'ms', 'source_ref': 'format-example'}},
    verified_scopes=[], checks={}, resource_usage=usage,
    provenance={'purpose': 'unverified-format-example'})
measurement = record['metrics']['objective:scheduled_time']
assert measurement['value'] is None and measurement['status'] == 'UNKNOWN'
assert measurement['source_value'] == 1000. and measurement['source_unit'] == 'ms'
assert record['status'] == 'UNKNOWN'
```

Такое число сохраняется как неподтверждённый вход, но не выдаётся за
реальное время наблюдения. Для настоящего результата применяется путь
через очередь и `collect_experiment_run`.

`validate_run(protocol, record)` повторно проверяет готовую запись,
`run_product(protocol, record)` оформляет её как сохраняемый объект,
`read_run(protocol, product)` проверяет и читает этот объект. Изменённый
снимок или значение не должны проходить под прежней идентичностью результата.

## `compare_runs(protocol, records)` — парное сравнение

Функция возвращает словарь анализа. Пары методов задаются в
`aggregation.baseline_pairings`, а сопоставление выполняется по одному
случаю, seed и части выборки. Для сравнимой пары нужны:

- два исхода `VALID` и две пригодные метрики;
- одинаковая идентичность физических моделей;
- для вычислительных показателей — также сопоставимое оборудование.

Если условие не выполнено, пара исключается с явной причиной. Нельзя
подставить ноль вместо отсутствующей научной величины или сравнить два
разных аппаратных ресурса как измерение ускорения алгоритма.

Разность сохраняется в единицах показателя. Знак улучшения учитывает его
направление:

$$
\Delta=f_{\mathrm{candidate}}-f_{\mathrm{baseline}},\qquad
I=\begin{cases}\Delta,&\text{максимизация},\\-\Delta,&\text{минимизация}.\end{cases}
$$

Сначала улучшения усредняются внутри каждого семейства. Интервал строится
по независимым семейным средним, а не по всем перезапускам как независимым
опытам. Предположение о независимости хранится в протоколе; разные имена
семейств сами по себе его не доказывают. При одном семействе среднее
может существовать, но доверительного интервала нет.

| Поле сравнения | Как читать |
| --- | --- |
| `expected_pairs`, `complete_pairs` | Сколько пар ожидалось и сколько пригодно |
| `excluded` | Число исключений по каждой причине |
| `conditional_on_joint_validity` | Сводка построена только по доступному подмножеству пар |
| `improvement.families` | Число независимых единиц, использованных в интервале |
| `improvement.mean`, `interval` | Среднее улучшение и интервал либо `None` |
| `noise_pairing` | Объявленное правило согласования случайности |

Одинаковый seed ещё не означает одинаковые реализации всех шумов у двух
алгоритмов с разным порядком обращений к генератору. Поэтому протокол
сохраняет правило pairing, а не выводит его из равенства целых чисел.

Отсутствующие запуски не исчезают из знаменателя ожидаемых пар. Несколько
записей одной и той же ячейки вызывают `EXPERIMENT_DUPLICATE_RUN`: нельзя
незаметно выбрать лучший результат повторной попытки.

<!-- example: runnable experiment_missing_matrix_cells -->
```python
from runpy import run_path
from mission_planner.plugins.experiment.experiments import ExperimentProtocol
from mission_planner.plugins.experiment.experiment_results import compare_runs

helper = run_path('scripts/antenna/reproduce_tiny_study.py')
protocol = ExperimentProtocol.from_dict(helper['protocol_definition']())
analysis = compare_runs(protocol, [])
assert analysis['expected_runs'] == 2 and analysis['recorded_runs'] == 0
assert analysis['matrix_complete'] is False
assert all(row['complete_pairs'] == 0 for row in analysis['comparisons'])
assert all(row['improvement']['mean'] is None for row in analysis['comparisons'])
assert analysis['research_conclusion_supported'] is False
```

`matrix_complete=True` означает полноту записей, а не успешность всех
запусков и не доказанную гипотезу. В общем анализе поля
`research_conclusion_supported`, `manuscript_ready`, `hardware_certified`
не включаются автоматически от получения численной сводки.

## Сохраняемая сводка и её чтение

```python
analysis = planner.run_task(frozen_protocol, task='analyze_experiment',
                           run_names=[record_a.name, record_b.name])
view = planner.run_task(analysis, task='experiment_analysis_view')
```

`analyze_experiment` принимает имена сохранённых запусков того же протокола
и создаёт `DataProduct` формата `experiment-analysis-1.0`.
Представление `experiment_analysis_view` читает результат без исполнения
научной модели. Функции `analysis_product` и `read_analysis` оформляют
и проверяют такую сводку; ссылки на источники позволяют вернуться к исходам.

## `export_experiment` — пакет из сохранённых результатов

```python
publication = planner.run_task(analysis, task='export_experiment')
```

Состав форматов уже зафиксирован в протоколе. Экспорт сверяет сводку и её
источники, создаёт файлы во временном каталоге и публикует их через хранилище.
Старые результаты не пересчитываются при открытии или скачивании.

| Файл | Содержание |
| --- | --- |
| `protocol.json`, `runs.json`, `analysis.json` | Определение опыта, исходы и сравнительная сводка |
| `measurements.csv`, `measurements.parquet` | Показатели отдельных запусков с единицами, статусами и источниками |
| `comparisons.csv`, `comparisons.tex` | Пары методов, число семейств, улучшения и интервалы |
| `comparison-*.svg`, `.pdf`, `.png` | Рисунки по уже рассчитанной статистике |
| `plotting.py`, `plotting-requirements.txt` | Копия кода построения рисунков и версии необходимых библиотек |
| `manifest.json` | Машинная проверка состава файлов и их связи с исходами |
| `publication.zip` | Архив выдаваемого пакета |

Конкретные таблицы и изображения зависят от `artifact_policy.formats`.
JSON и код построения включаются для воспроизводимости пакета.
Это выдаваемая копия кода рисунков; приложение использует установленный
модуль из `src`, а не запускает её как вычислительный модуль из данных.
Parquet требует дополнительной зависимости `asc-mission-planner[publication]`.
При её отсутствии запрошенный Parquet не заменяется молча другим форматом.

В CSV пустое поле, в JSON `null`, в Parquet `null` означают отсутствие
значения. В таблице TeX для него используется прочерк. На рисунке
отсутствие интервала показывается отдельно; оно не изображается нулевой
погрешностью. Если сравнимых измерений нет, числовая точка не рисуется.

`measurement_rows(record)` и `comparison_rows(analysis)` позволяют читать
плоские строки таблиц из Python, не создавая файлы:

<!-- example: runnable experiment_empty_comparison_table -->
```python
from runpy import run_path
from mission_planner.plugins.experiment.experiments import ExperimentProtocol
from mission_planner.plugins.experiment.experiment_results import compare_runs
from mission_planner.plugins.experiment.experiment_export import comparison_rows

helper = run_path('scripts/antenna/reproduce_tiny_study.py')
protocol = ExperimentProtocol.from_dict(helper['protocol_definition']())
rows = list(comparison_rows(compare_runs(protocol, [])))
assert len(rows) == 2
assert all(row['mean_improvement'] is None and row['ci_lower'] is None for row in rows)
assert all(row['complete_pairs'] == 0 and row['expected_pairs'] == 1 for row in rows)
```

Низкоуровневый `export_saved(protocol, analysis, records, directory)`
однократно потребляет записи и пишет файлы в подготовленный каталог.
`archive_export(directory, destination)` собирает их архив. В обычном приложении
следует использовать `export_experiment`, который дополнительно проверяет
исходные объекты и публикует артефакты через общий `ProjectStore`.

## Повторное построение рисунков

В каталоге выдаваемого пакета можно выполнить:

```bash
python plotting.py --directory . --formats svg pdf png
```

Этот скрипт читает `protocol.json` и `analysis.json`. Он не запускает
планирование, L3 или L4 и не вычисляет заново доверительные интервалы.
Основной Python API — `plot_saved(protocol, analysis, directory, formats)`;
возвращается список созданных файлов. Применяются только явно выбранные
форматы `svg`, `pdf`, `png`, а большие списки сравнений разбиваются на страницы.

На рабочей машине проверки и это построение выполняются через
`python3 scripts/local_check.py -- ...` с установленными ограничениями.
Наличие изображения или архива не является самостоятельной научной приёмкой.

| Код отказа | Что проверить |
| --- | --- |
| `EXPERIMENT_RUN_PENDING` | Завершён ли процесс и опубликованы ли его окончательные измерения ресурсов |
| `EXPERIMENT_CONTEXT_MISMATCH` | Проект, протокол и исходный запрос |
| `EXPERIMENT_RECEIPT_CHANGED` | Целостность записей завершения процесса |
| `EXPERIMENT_DUPLICATE_RUN` | Повтор одной ячейки в переданном наборе |
| `EXPERIMENT_RESULT_CHANGED` | Совпадение сохранённых источников анализа |
| `PUBLICATION_DEPENDENCY_MISSING` | Зависимость запрошенного формата экспорта |

Исходные определения: [записи и сравнение](../../src/mission_planner/plugins/experiment/experiment_results.py),
[сбор завершённого процесса](../../src/mission_planner/plugins/experiment/experiment_execution.py),
[экспорт](../../src/mission_planner/plugins/experiment/experiment_export.py)
и [построение рисунков](../../src/mission_planner/plugins/experiment/experiment_plotting.py).

[Протокол и запуск](README.md) · [Общие API хранения](../architecture/STORAGE.md)
· [Навигация по примерам](../TUTORIALS.md).
