# Пересмотр тестов приложения

Срез 240301a1a2ec5d9274e31cdca0c08bf1f06f73f4. Пути ниже относительно `tests/app`, если явно не указан корень репозитория. Это статическое исследование. Проверял дерево Git, обращения к файлам, входы исполнителей, тела Python через AST и повторяющиеся участки кода, выборочно прослеживал потребителей до приложения и учебных программ. Тестовые наборы и браузеры не запускал.

## Что удалить в первую очередь

В текущем дереве отсутствуют целевые модули старых панелей и встроенная оболочка с `/ui/extensions.js`. Из рабочих тестов, скриптов и поставки к следующим семи файлам нет внешних обращений. Внутренние ссылки между ними надо снять вместе. Это отдельные сценарии GJS и Firefox, исключение которых не уменьшит число функций pytest и не ускорит обычный прогон.

| Файл и проверка | Строк | Почему снять и где проверять результат |
|---|---:|---|
| `antenna/antenna_plots_ui.js`, верхний уровень, `view.plots`, `view.defaultPlot` | 10 | GJS читает отсутствующий `src/planner/plugins/experiment/antenna/ui/antenna.js`. Убрать выбор восьми графиков через этот объект. Сохранить `antenna/test_antenna_science_plots.py`, особенно `test_new_plots_render_only_saved_data` и `test_targeted_http_hydration_never_loads_ensemble_samples_or_twin_telemetry`. |
| `interface/failure_comparison_ui.js`, `run` | 53 | Нет штатного `plugins/twin/ui/failure-comparison.js`. Снять имитацию DOM и lifecycle расширения. В `interface/test_failure_comparison.py::test_http_reader_and_externalized_samples_never_load_blobs_or_start_engines` оставить проверку прав, известной потери 2.5, отсутствия чтения образцов, вычислений и выдачи фрагментов. |
| `spacecraft/downlink_ui.js`, `run` | 50 | Удалён `plugins/experiment/spacecraft/ui/downlink.js`. Привязка старых кнопок не работает. В `spacecraft/test_spacecraft_link_views.py` оставить `test_nested_geometry_keeps_identity_units_unknown_and_input`, `test_windows_keep_interval_boundaries_channels_and_sample_status`, `test_authenticated_archived_plot_reads_twin_without_science_or_engines`. |
| `spacecraft/downlink_browser.py` и `spacecraft/downlink_browser.html` | 4 + 48 | Импортируют общий запуск Firefox, подключают два удалённых модуля и проверяют их старые идентификаторы DOM. Оставить проверки данных выше и текущий браузерный маршрут `web/manual-results.mjs`. |
| `training/ui/training_dashboard_browser.py::main` и `training/ui/training_dashboard_browser.html` | 82 + 42 | Даже для страницы downlink запуск требует `plugins/training/core/ui/training.js` до старта Firefox. Проверки действующего представления весов, привязки шага, размера файла и ревизии в `web/published-weights.mjs`, этапов S06/S07 в `web/manual-results.mjs`, неизменности модели в `training/graph_transformer/workflow/test_training_result.py::test_http_report_request_runs_existing_task_without_model_state_change`. |

Сумма 289 строк. Оставить `interface/test_presentation_boundaries.py::test_default_application_has_one_shell_and_no_copied_builtin_web_fragments` с проверками перенаправления в Workbench и закрытого доступа к старому ресурсу, а также `test_web_extension_serves_only_declared_installed_assets_after_login`. Возможность установить внешнее расширение сохраняется.

Перечисленные замены не доказывают полного совпадения двух интерфейсов. Старые подстановки DOM, размер страницы эпох ровно 100, названия кнопок и автоматическое переключение старого графика можно снять с удалённым интерфейсом. Из независимых свойств перенести в действующие проверки сохранённых результатов ноль против неизвестного значения, последнюю страницу с сохранением фильтра метрики, строку с `<img>` как текст без элемента, отрицательную экономию и провал оценки без повышения статуса модели. Для этого расширить HTTP-тест сравнения отказов и `web/manual-results.mjs` или `web/published-weights.mjs` там, где есть соответствующее отображение. Для отсутствующего представления проверять исходные значения в данных, без создания панели ради теста. Резерв 20–35 строк на точечные проверки на готовых данных, экономия 254–269. Потребность в отдельной фикстуре для браузера увеличит резерв.

### Данные без потребителя

Побайтово совпадают с файлами по тому же относительному пути в `tests/planner` следующие пять файлов, суммарно 10 482 байта.

- `antenna/fixtures/icrf3/{README.md,sx-three-sources.txt}`. Читатель в `tests/planner/antenna/test_antenna_catalogue.py`.
- `astrometry/fixtures/alma/{README.md,flux-2026.08.01.xml}`. Читатели в `tests/planner/astrometry/test_alma_flux.py` и `test_calibration_updates.py`.
- `spacecraft/soap/fixtures/upstream-test.json`. Читатель в `tests/planner/spacecraft/soap/test_regression_certificates.py`.

Пути потребителей вычисляются от файлов planner. Удалять только копии app, затем проверить перечисленные тесты из чистой копии. Дополнительно убрать по одной строке в `__init__.py` пустых после очистки каталогов `astrometry`, `training/ui`, `training/graph_transformer/data`, `training/graph_transformer/model`. Внешнего импорта этих тестовых пакетов не найдено. Проверить сбор тестов. Итого 293 строки с семью файлами выше, после переноса свойств 258–273.

Девять `fixtures/benchmarks/S0N.json.gz` оставить. Это независимый эталон для `server/test_program_declaration.py::test_each_tutorial_graph_can_be_drawn_and_reopened_as_python`, `server/test_world_source.py`, `server/test_source_parameters.py`, `web/{authoring.test.ts,block-fields.test.ts,manual-physics-recipe.py}`. Подмена чтением текущих `world.py` сделает ожидаемый и наблюдаемый результаты зависимыми от одной реализации.

## Что объединять без удаления проверяемых условий

1. В `server/test_scenario_templates.py` объединить `test_all_nine_inputs_match_the_accepted_python_graph` (22), `test_distributed_sources_are_the_accepted_scenario_files` (15) и `test_nine_physical_projects_are_built_from_only_the_installed_python` (9) в одну параметризацию с ID S01–S09. Производитель `src/app/backend/projects/inputs/scenarios.py::load` берёт из ReferenceBook два текста и статически строит входы. Из 46 строк оставить ориентировочно 35–38. Очистить кэш до пробы, запретить вызов `scenarios.files` для базовых уроков, один раз вызвать load для данного ID. Сверить хэш всей папки с variants, точный набор из трёх файлов, манифест, полное побайтовое равенство пары main/world, результат независимого `load_world_project`, ссылки, пустые исходные окна и отсутствие назначенного расписания. Из точного равенства уже следует отдельное присутствие world.py в source, повторное равенство набора двух имён и расширение .py. Выборка каталога отдельно проверена в `test_template_catalogue_and_private_editable_project`. Не обещать тройного ускорения, load кэшируется. Экономия 8–11.
2. В `server` пять стартовых версий SQLite имеют одинаковый жизненный цикл, но разные данные и условия. Конкретные функции и их объёмы приведены ниже. На 69 строк можно оставить 54–61, сосредоточив в одном модуле общие импорты и создание БД с `migrate=False`, выбор начальной версии, миграцию и закрытие. Отдельная временная БД на каждый случай, сохранить проверку схемы до вставки и целиком прежней строки, не заменять пять входов одним обновлением самой ранней базы. Если для абстракции потребуются обёртки и SQL в строковых таблицах, оставить как есть. Оценка 8–15 только при сохранении читаемости.

| Откуда | Файл и проверка | Строк | Наблюдаемое свойство |
|---|---|---:|---|
| 0010 | `test_pool_executor_migration.py::test_old_pool_defaults_to_process_without_rewriting_policy` | 13 | executor и исходная политика |
| 0011 | `test_revision_receipts.py::test_migration_retains_previous_branch_and_draft` | 13 | ветка и текст конфликтующего черновика |
| 0012 | `test_ide_access.py::test_migration_preserves_independent_token_rows` | 13 | аудитория, эпоха и отсутствие родительской сессии |
| 0013 | `test_prepared_migration.py::test_existing_revision_row_keeps_its_bytes_on_prepared_origin_migration` | 13 | исходные ссылки и отпечаток |
| 0014 | `test_workspace_selection.py::test_previous_workspace_keeps_git_head_and_has_no_inferred_selection` | 17 | прежний Git HEAD без выдуманного выбора |

3. В `web` накопилась общая очистка серверной группы. Это `fields.mjs:251–255`, `instruments.mjs:452–456`, `generator-resume.mjs:111–115`, `route.mjs:408–414`, `knowledge.mjs:219–223`, `reference.mjs:227–231`, `project-context.mjs:81–84`. Из 34 значимых строк оставить 22–26 с импортами и вызовами одного помощника для detached-группы. Сохранить таймауты 3/7 секунд, имена журналов, обработку ESRCH и закрытие унаследованных каналов после остановки группы. Проверить и успешный выход, и ошибку до открытия страницы. Экономия 8–12. Не присоединять `agent-access.mjs`, ему нужны удаление секрета из лога и событие close. Не сливать сценарии Knowledge, Reference и Project Context, у них разные операции Git, сверка байтов и просмотр живой ревизии без расчёта.
4. В `web/{project-branches.mjs:14–19,s02-workbench.mjs:32–37,scenario-picker.mjs:18–23}` повторены шесть действий регистрации через UI, 18 строк. Вынести их с уникальными временными учетными данными, сохранить регистрацию именно через кнопки, повторное открытие ранее сохранённой сессии и счётчики действий. Оценка 14–17 с импортами, выигрыш всего 1–4. В `calendar_route.mjs:189–196` и `world-bindings.mjs:11–18` совпадают вход и выбор рабочего проекта. Из двух копий по восемь строк отдельная функция почти ничего не сэкономит, пока её не переиспользуют другие calendar-скрипты. Не учитывать в сумме.
5. В `interface/{program_preferences_ui,system_state_choices_ui,system_design_form_ui}.js` (36, 24 и 45 строк) убрать объект context, пользоваться напрямую импортированным inputModel, убрать два неиспользуемых импорта moduleModel. В третьем оставить вызовы settingsSchema. Экономия 5–7. Это работающие сценарии Node на реальных схемах из `test_program_preferences.py::test_switching_requirement_and_expression_keeps_only_applicable_fields`, `test_system_state_conditions.py::test_state_selectors_read_only_declared_objects_sources_and_units`, `test_system_design_form.py::test_parameter_choices_units_variants_and_external_algorithm_schema`. В отличие от маленьких объектов в `web/domain-fields.test.ts` проверяется связка с генерацией схемы в Python.

Итого по пяти предложениям охват 272 строки (46 + 69 + 34 + 18 + 105), замена 223–242, экономия 30–49. С первой группой охват 565 строк и пять копий данных, замена 243–277, ориентир 288–322 строки чистого уменьшения и 10 482 байта данных. Без условных объединений ориентироваться на первую группу. Это оценка плана, не замер внесённых изменений.

## Весь состав и границы сокращения

В Git под `tests/app` 348 файлов. У 334 кодовых файлов считались непустые строки без полнострочных комментариев, включая самостоятельные программы и вспомогательные файлы. Отдельно учтены 14 файлов данных и пояснений к ним. Во всех Python-файлах 761 определение test_* до параметризации. При сравнении с test_*.py в tests/planner не найдено точных повторов тел тестов по AST с участием app. Это не исключает функционального пересечения. Подготовку и проверку разных реализаций одного контракта нельзя сокращать только по совпадению имён физических величин.

| Каталог | Кодовых файлов | Строк | Что проверяется помимо кандидатов выше |
|---|---:|---:|---|
| корень | 2 | 18 | conftest требует установленный wheel planner |
| antenna | 7 | 196 | счётчики, сохранённый результат, прерывание |
| application | 17 | 1041 | запуск операции, ядро без сервера, повторное исполнение, остановка |
| astrometry | 1 | 1 | пустой пакет после удаления данных |
| data_transport | 2 | 36 | L5 без запуска двигателя аппарата |
| deployment | 17 | 2406 | обновление, откат, политики, контейнерные роли и доступ |
| experiment | 3 | 147 | очередь, протокол бюджета, UNKNOWN для номинальной науки |
| fixtures | 3 | 117 | генераторы и независимая пара миров |
| interface | 24 | 1293 | формы, MSB, права, расширения и календарь |
| interferometry | 2 | 23 | сохранение геометрии и графики |
| mcp | 6 | 941 | самостоятельные клиенты, включая живые внешние службы |
| mechanics | 2 | 35 | лимит до создания MuJoCo и общий бюджет |
| optimization | 3 | 160 | подготовка и фиксация ресурсов при отправке |
| server | 86 | 12099 | 495 определений, включая ревизии, задания, роли, частные рабочие пространства |
| spacecraft | 7 | 397 | окна связи и отчёты без пересчёта |
| telemetry | 2 | 86 | размерности, разделение компонент и отсутствие повторного использования неверной трассы |
| training | 18 | 484 | внешний провайдер, архив, возобновление из контрольной точки, воспроизведение |
| web | 132 | 14889 | 71 mjs, 27 py, 25 ts, 9 cjs |
| **Всего** | **334** | **34369** | |

Под `web` 157 прямых вызовов test и два места регистрации в цикле, ещё девять случаев в `authoring.test.ts` и четыре в `workspace-project.test.cjs`. Не смешивать с числом исполнившихся проверок. Во внешнем дереве tests дополнительных файлов JS/TS тестов не выявлено. Команда `src/app/web/package.json` выбирает только *.test.ts. К `python3 scripts/app/check_web.py test` отдельно добавить запуск закреплённым Node `node --experimental-strip-types --test tests/app/web/*.test.cjs` для L1 и восьми проверочных файлов расширения IDE. Сценарии mjs запускаются отдельно по назначению, среди них есть импортируемые помощники.

### Что ошибочно выглядит устаревшим

- `server/test_program_declaration.py::test_python_project_uses_its_own_declaration_without_json` и `test_project_program_does_not_evaluate_expressions` нужны для пользовательского генератора в `src/app/backend/projects/code/embedded.py`, `docs/app/architecture/SOURCE_PARAMETERS.md`, `fixtures/generators`. Прямое объявление PROJECT_CODE поддерживается вне девяти уроков, в том числе в `tutorials/workflows/09_multistation_delivery.py`. В девяти проектах и при генерации на доске оставить проверки его отсутствия. Для двух миров с общим прибором оставить `test_shared_instrument_is_inferred_from_world_use_without_generator`. Поддержка telescope.py реально есть в `physical_sources.board_program` и `refresh`.
- `server/test_scenario_templates.py::test_fresh_world_rebuild_and_board_roundtrip` дополнительно проверяет три коллекции, правку и обратное восстановление. `server/test_program_declaration.py::test_import_decodes_each_executable_world_only_once` и `test_single_module_parse_per_import` защищают стоимость разных разборов. Сохранить `test_exported_program_runs_with_the_users_local_science_files` для независимого запуска S03 и `test_new_independent_python_files_rebuild_in_blank_workspace_without_a_catalogue` для проекта вне каталога.
- `server/test_workspaces.py::test_legacy_workspace_bindings_survive_new_revision_and_respect_input_acl` проверяет восстановление отсутствующего поля с учётом ACL. `server/test_workflow_sources.py::test_legacy_named_workflow_revision_preserves_comments_and_source_origin` защищает пользовательский текст. Удалять только при явном отказе от чтения сохранённых ревизий. `web/block-actions.test.ts` проверяет implicit input до копирования и отсоединения. `interface/test_registration.py::test_old_environment_and_existing_password_accounts` проверяет, что прежняя переменная окружения не отключает защиту.
- Не заменять локальным вызовом `server/test_installed_modules.py::test_installed_tutorial_job` и `server/test_l1_population.py::test_l1_two_generations_use_existing_queue_and_keep_base_revision`. Проверяются установленные L1–L5 и очередь. Оставить `application/test_job_envelopes.py::test_crash_after_atomic_project_commit_recovers_without_running_provider_again`, `server/test_offline_jobs.py::test_replay_previous_offline_layout_from_canonical_inputs` и `training/graph_transformer/learning/test_training_checkpoints.py::test_worker_pause_resume_uses_same_checkpoint_directory_and_saved_request`. Повтор публикации, запуск по архиву и возобновление обучения покрывают разные состояния.
- Разделить проверку библиотеки графиков и исполнения APS можно организационно. Например, `application/test_metric_units.py`, `interferometry/test_svlbi_geometry.py`, `antenna/test_antenna.py` и `telemetry/test_telemetry_inspector.py` используют planner. Перенос этих 137 строк без сохранения проверки установленного пакета и зависимостей визуализации не рекомендован, чистая экономия нулевая.

После изменений сравнить сбор pytest на установленном planner через `scripts/app/check_tests.py`, запустить затронутые модули, TS, CJS и перечисленные маршруты Workbench на зафиксированных данных, включая неверные значения, смену выбора и завершение после ошибки. Вопрос перед второй группой — оправдывает ли небольшая экономия общую подготовку БД и браузера при самостоятельном запуске каждого сценария.
