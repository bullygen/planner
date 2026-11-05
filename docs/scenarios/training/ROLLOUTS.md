# Сохранение вложенных расчётов robustness

[Обучение](README.md) · [Стадии L3/L4](EVALUATION.md) · [Неопределённости](../../reference/UNCERTAINTY.md)

Если в задаче задана `scenario.config.robustness`, учебная операция
`run_science_generator` сохраняет отдельный паспорт каждого полного L3/L4:
номинального F1, случайной выборки, парного reference и исполнения после repair.
Сводная статистика рассчитывается прежним выбранным assessment-плагином.
Сам механизм записи не меняет распределение, seed, физику или метрики.

## Где находятся данные

В label `robustness_rollouts_ref` указывает на JSONL индекс CAS. Каждая строка
индекса содержит `reference` на один паспорт `training-assessment-rollout-1.0`.
В отчёте `robustness_ref` тот же индекс доступен как `rollouts_ref`, вместе с
`recorded_rollout_count`. У отдельных `samples` есть `rollout_ref`; у парного
сравнения — `reference_rollout_ref`; у F1 и recovery baseline —
`nominal_rollout_ref` на верхнем уровне отчёта.

Неизменённая номинальная выборка может служить собственным reference: две ссылки
тогда совпадают, второго вызова нет. При повышении точности F2→F3→F4 ранее
рассчитанные samples сохраняют прежние ссылки. Счётчик записанных вызовов L3
сопоставляется с `twin_calls`; расхождение отклоняется как ошибка контракта.

Прочитать паспорта из открытого Python-проекта можно без запуска моделей:

```python
from mission_planner.plugins.training.storage import iter_records, read_json

label = read_json(planner, selected_row["evaluation_ref"])
for row in iter_records(planner, label["robustness_rollouts_ref"]):
    record = read_json(planner, row["reference"])
    print(record["rollout_id"], record["context"], record["status"])
```

`selected_row` — выбранная строка `plans-index` результата учебной стадии.
GUI запускает ту же операцию кнопкой «Рассчитать научные метрики L4»;
дополнительная MSB операция для отдельного сценария не требуется.

## Содержимое паспорта

| Поле | Значение |
| --- | --- |
| `rollout_id` | Уникальный ID конкретного вызова, отдельно от hashes содержимого |
| `source` | Ссылки/hashes исходного учебного instance и плана, исходный seed и сохранённые параметры instance |
| `context` | Фаза, stratum/sample, seed протокола, реализованные изменения/отказы либо конкретный recovery case |
| `context.parameter_sampling` | Для Gaussian samples: состояние `SeedSequence`, BitGenerator, версия NumPy и размер вектора; `null`, если случайных параметров нет |
| `provenance.plan_ref`, `plan_hash` | Сохранённый фактически исполняемый план и его идентичность; может отличаться от исходного |
| `provenance.seed`, `sampled_parameters` | Seed исполнения и реализованный вектор `changes`; это сохранённая выборка, без повторного draw |
| `provenance.training_adapter`, `runtime_engines` | Паспорта фактически использованных компонентов, статусы вызовов и kwargs, включая режим компактного inference |
| `inputs`, `outputs` | CAS-ссылки на входы и результаты twin, observation и science; большие payloads вынесены отдельно |
| `simulation_success` | `true`/`false` при полученном результате L3, `null` при его отсутствии |
| `science_summary` | [Контракт L4 §20](LABELS.md#научные-метки-l4-20) с источниками метрик и ссылками на outputs, либо `null` |
| `status`, `error` | Завершение, физический неуспех или ошибка с типом/кодом/сообщением |

Имена полей приборов находятся внутри сохранённого плана и `context`.
Числовые изменения и именованные отказы не смешиваются: последние записаны
отдельно как `failures` либо `case.event`. Reference имеет пустой вектор
возмущений и seed своей парной выборки. Вход каждого L4 сохраняется перед
вызовом: если промежуточный обработчик изменил данные, это будет отдельный
blob, а не ложная ссылка на ранее полученный результат.

SOAP дополняет паспорт фактическими input/upstream/parser, внешними файлами,
native `run_id` и hashes выходов по правилам [§44](EVALUATION.md#паспорт-расчёта-44).
`physical_summary` хранит [физические outcomes §17](LABELS.md#физическая-сводка-soap-17)
с отдельными native и составными L3 статусами.
`physical_label_sources` содержит проверенное объявление производителей
из реально возвращённого L3; оно сохраняется для каждого варианта assessment.
Если native процесс завершился, а разбор L3 упал, учебный адаптер сохраняет
последний native результат текущего вызова. При начале следующего вызова эта
ссылка сбрасывается: ошибка не присваивает себе результат предыдущего плана.

В общем отчёте ансамбля `samples[].seed` и `parameter_sampling` доступны
также без recorder. Назначенный seed не означает, что модель была вызвана:
структурно недопустимая реализация имеет `twin_called=false`.
[Случайные конфигурации](RANDOMIZATION.md) описывают эти поля, повтор потока
и оставшиеся отличия от публичного JSON требования §19.

## Неуспехи, память и повтор

Возвращённое `success=false` даёт `simulation_failure`; исключение даёт
`error`. Доступные результаты и паспорт остаются в CAS. Частичный L3 может
передаваться в L4 по правилам выбранной оценки. Отмена и изменение входов
пробрасываются вызывающей стадии; они не становятся отрицательными labels
для обучения и не создают успешный checkpoint. Диагностические записи уже
выполненных вложенных вызовов сохраняются.

Индекс записывается последовательно во временный файл отдельного assessment,
затем публикуется атомарно как CAS blob. Recorder хранит ссылки, не массив
результатов; телеметрия, records/arrays и inference вынесены в payloads.
Объекты fault исполнения и наблюдений освобождаются перед reference.
Это проверяется временем жизни малых объектов, без нагрузочного теста.

При повторном L4 проверяются внешние входы всех сохранённых вариантов,
включая файл, который нужен только отказной реализации. Его изменение
отменяет reuse assessment. Сохранённый основной L3 при отдельном L4 остаётся
неизменяемым. Экспорт проекта переносит индекс, паспорта, планы и результаты;
физические внешние assets для нового расчёта нужно предоставить на сервере
с указанными hashes.

## Контракт нового assessment-плагина

Метод `AssessmentMode.run` принимает необязательный `rollout_recorder`.
Каждый полный L3/L4 оборачивается в общий `plugins/twin/rollouts.py::rollout_scope`:

```python
from mission_planner.plugins.twin.rollouts import rollout_scope

row = {}
with rollout_scope(rollout_recorder, plan, seed, context, evidence=row) as run:
    execution = run.call(twin, "simulate_nominal", plan, seed=seed)
    observations = run.call(observation, "generate", execution, seed=seed)
    science = run.call(inference, "infer", observations)
# row["rollout_ref"] содержит опубликованный паспорт, когда recorder включён.
```

На один scope приходится не более одного вызова каждого уровня. Передавайте
явный seed, совпадающий с seed scope, и конечный JSON контекста с реальными
параметрами выборки/события. Для reference создавайте отдельный scope или
явно переиспользуйте ссылку уже исполненной номинальной выборки. Без recorder
этот же код вызывает движки непосредственно. Предметный код остаётся в плагине;
общие `domain`, MSB операции и HTTP-маршруты расширять не требуется.

Для native артефактов учебный адаптер использует `retain_rollout_outputs`
и при необходимости `retain_rollout_failure(planner, twin, label)`.
Второй hook сохраняет результат только текущего вызова и не угадывает его
по последнему файлу в общем каталоге history.

## Проверенная область

`tests/training/test_training_assessment_provenance.py` проверяет ансамбль/reference,
F1–F3 с reuse, generic recovery, MSB L3→L4, кэш, перенос, отмену, время жизни
объектов и native hooks на готовых данных вымышленного прибора. Антенный
recovery проверяется с заменённой физикой/repair/science. Статистические
регрессии `tests/test_science_degradation.py` также используют вымышленный прибор.
Это доказательство программного контракта, не native или научная приёмка.
