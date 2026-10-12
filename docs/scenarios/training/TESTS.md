# Обязательные проверки обучения

[Раздел обучения](README.md) · [Аудит](../../audit/REQUIREMENTS_AUDIT.md)

Матрица охватывает все 18 пунктов §48
[сценария](../../../scenarios/vision_training.md). «Контракт проверен» означает
проверку поведения на небольшом заданном примере; это не научная приёмка
обученной модели и не подтверждение численной физики SOAP.

## Датасет

| Требование | Проверка и фактическое утверждение | Статус |
| --- | --- | --- |
| Один seed воспроизводит instance | `test_training_instance_contract.py::test_seed_reproduces_instance_bytes_and_parameter_draws_without_solver`: два буквальных template, повтор даёт те же records/hashes, иной seed меняет их, вход не мутирует | Контракт проверен; фабрики реальных миссий здесь не запускаются |
| Episode → prefix без потерь/дубликатов | `test_training_episode_contract.py::test_prefix_index_contains_only_identity_step_and_split`: точное мультимножество `(episode_id, step_index, split)`; `test_training_partitions.py::test_prefixes_and_ranking_inherit_episode_split_and_holdouts_do_not_change_normalization`: все три шага каждого заданного эпизода | Контракт проверен |
| Family не пересекает splits | `test_training_partitions.py::test_family_or_physical_input_cannot_cross_any_holdout`: один family или одинаковая физическая задача отклоняются при пересечении train/validation/test/OOD | Контракт проверен; семантически переименованные задачи требуют корректных family ID генератора |
| Failed SOAP не исчезает | `test_training_episode_contract.py::test_unavailable_failed_and_successful_simulation_remain_distinct`: failure, success и отсутствие запуска различаются, состояние/violations сохранены | Контракт сохранения проверен с заданным результатом L3, без настоящего SOAP |
| Данные меняют manifest hashes | `test_dataset_manifest.py::test_changed_episode_changes_manifest_identity_and_keeps_original`: изменённый план/label меняет episode index и dataset ID, instance index и исходная revision сохранены | Контракт проверен |

## SOAP

| Требование | Текущее свидетельство | Остаток |
| --- | --- | --- |
| Upstream reference `test.json` проходит validate | Exact Git blob, размер и SHA-256 закреплены; `test_regression_certificates.py` проверяет точные bytes и все девять ошибок validation | Требование не выполнено: недопустимая инерция ротора и старые поля восьми двигателей. Отрицательный контроль не считается успешной validation. Нужны корректные исходные характеристики; [описание для разработчика](../../development/upstream/soap/SOAP_UPSTREAM_ISSUES.md#upstream-testjson) |
| Одинаковый payload численно воспроизводим | Серверный `certify_regressions` вызывает run/rerun двух коротких certified fixtures, сверяет физические inputs, binary/assets и все строки при atol=rtol=0. Контракты сравнения и отказов проверены на заданных строках | Код приёмки реализован. Нужен реальный парный native результат на сервере; fake outputs не доказывают численную воспроизводимость физики |
| Outputs разных workers изолированы | `SimulatorHistoryTests::test_parallel_fake_workers_never_share_output_paths` в `tests/adapters/soap/test_simulator_history.py`: два fake процесса, разные каталоги, пользовательский output-файл не тронут | Контракт проверен; это не нагрузка и не физический расчёт |
| Exact build provenance | `SimulatorHistoryTests::test_actual_run_passport_records_override_files_parser_and_upstream`: commit/release, hash исполняемого файла, inputs и adapter; изменения связанного файла меняют provenance | Контракт проверен на подставной установке. Сборку целевого сервера проверяют по реальным checkout/build receipts |
| Console-vs-adapter regression | Стадия сборки запускает независимый console subprocess и публичный adapter, сравнивает ephemeris/telemetry/OutputInfo; проверены различие чисел/сетки/колонок/длины, повреждения, изменение inputs и ошибки/timeout | Механизм проверен на подставной программе. Настоящее парное сравнение на сервере ещё не выполнено; [критерии и отчёты](../../development/upstream/soap/CERTIFICATION.md) |

Локальные проверки не вызывают lifecycle-сборку или native dynamics.
Инструкция для разработчика SOAP —
[SOAP_UPSTREAM_ISSUES.md](../../development/upstream/soap/SOAP_UPSTREAM_ISSUES.md).

## Модель

| Требование | Проверка и фактическое утверждение | Статус |
| --- | --- | --- |
| Masked probability строго нулевая | `test_training_network_contract.py::test_hierarchical_policy_normalizes_groups_and_excludes_actions_and_eos` и `test_forbidden_extreme_logit_has_zero_probability`: нормировка, группы/EOS, запрещённый очень большой logit | Проверен малый forward без градиентов/optimizer |
| Неизвестный action type не превращается в другой token | `test_unknown_action_type_fails_before_tensor_allocation` в том же файле: `MODEL_TYPE_OOD` до tensor allocation | Контракт отказа проверен |
| ModelContract согласован со schemas | `test_model_contract.py`: обязательные поля, размеры/версии, metadata, регистрация, повреждения, immutable promotion | Контракт проверен; веса в fixture — непрозрачные байты, не обученная модель |
| OOD вызывает заданный fallback | `test_training_runtime_contract.py::test_unknown_instrument_ood_uses_baseline_without_proposal_or_teacher`: один baseline, без neural proposal/teacher | Dispatch проверен; отсутствующие OOD detectors перечислены в [ADMISSION.md](ADMISSION.md) и аудите §37 |
| Repair возвращает FEASIBLE либо явный отказ | `test_training_v1_contract.py::test_neural_proposal_cannot_certify_itself_or_bypass_external_repair`: все три режима вызывают внешний repair, неудача приводит к fallback | Локально проверена граница на заданном solver. Реальный GDS/learned integration находится в `test_training_pipeline.py`, здесь не запускался |

## Полная цепочка

| Требование | Проверка и текущая реализация | Остаток |
| --- | --- | --- |
| Одна MSB pipeline до обучения, benchmark и регистрации | `training_pipeline` задаёт dataset → train → benchmark → register. `test_complete_pipeline_passes_produced_dataset_to_benchmark` проверяет настоящий DAG/dispatch и регистрацию для L1/L2: успешные критерии, провал критериев и исключение расчёта. До benchmark записи реестра нет; DatasetManifest/BenchmarkRun передаются объектами через @references | Программный контракт проверен. Расчётные стадии подставлены; настоящий учебный/физический расчёт выполняется на сервере |
| Replay на том же snapshot | Публичный MSB journal воспроизводит полный DAG, включая train/benchmark/register обеих ролей; итоговый snapshot совпадает. Проверка использует неизменные CAS артефакты и подставные расчётные стадии. Runtime seconds остаются в исходном журнале, не меняют identity копии запросов модели | Контракт replay проверен; численная воспроизводимость настоящего обучения/SOAP проверяется отдельно на сервере |
| Отключение production модели с возвратом к GDS | `test_training_disable.py`: переключение L1/L2 отдельно и вместе через configure/schedule/optimize, три штатных профиля и неизвестный прибор, сохранение и переоткрытие. Физические поля, ссылки и registry status неизменны; в отдельном процессе запрещены импорты Torch/inference/network. GUI показывает изменения только двух ID движков | Контракт проверен. L2/evaluator заданы, L1 — одно поколение из четырёх вариантов; это не сравнение реального планирования |

§48 остаётся частичным: исходный upstream reference невалиден; парная native
приёмка и научное воспроизведение обучения не выполнены. Серверные сценарии
SOAP уже подключены к сборке и имеют критерии отказа. Локальное свидетельство
`build/certification/soap-regressions/final.json` подтверждает программный
механизм на заданных outputs, а не выполнение расчёта SOAP.

Тематическое свидетельство: `build/certification/source-training-tests/final.json`.
71 короткая проверка выполнена из wheel с точной сверкой его файлов с `src`;
два SOAP workers выводят только по две заданные строки. Peak RAM тестовой
cgroup — 353775616 byte, swap/OOM — 0. Нагрузка, обучение, настоящая миссия,
живые каталоги и расчёт ПВЗ не запускались.

Для регистрации и порядка стадий —
`build/certification/training-registration/final.json`: 240 коротких проверок
из установленного wheel, включая целостность evidence, независимость ролей,
отказы до публикации записи, полный replay и CLI без автоматической
регистрации. Проверены справка аргументов и доступность benchmark для
TrainingRun в GUI. Веса — непрозрачные fixture bytes, benchmark исходы
заданы; обучение, native SOAP и реальный scientific benchmark не запускались.

Ручное отключение: `build/certification/training-disable/final.json`,
10 проверок из установленного wheel и проверка GUI. Переключение требует
только двух полей EngineProfile; [инструкция](ADMISSION.md#отключить-learned-l1-или-l2)
и Python-пример используют существующий общий configure.
