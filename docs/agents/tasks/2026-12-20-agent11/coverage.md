# Матрица замены до правки кода

Сверка с 3a864eaf. Адрес исходной функции относительно src/app/backend/adapters/mcp. M01–M85 и R01–R04 обозначают парные прогоны на одинаковых входах с проверкой ответа, изменений и запрета. К каждому праву добавляются аутентификация, read, актуальная область проекта, проверка полей, принадлежности объектов и личной IDE. Все изменения требуют request_id, верхние offset/limit заменены cursor/limit. Для каждого режима сервер получает op с версией через поиск. Идентификаторы объекта входят в ref, остальные поля передаются через args либо одноимённое поле команды. В версиях на запись сохраняются проверки исходной ревизии или коммита.

|Тест|Было|Действие оператора|Команда и режим|Объект|Параметры, включая идентификаторы|Право|
|---|---|---|---|---|---|---|
|M01|operator_guide (server.py 157)|Активная программа и доступные режимы|get_context · branch|project|branch_id|read|
|M02|list_project_branches (server.py 172)|Ветви выбранного проекта|search · branches|project|after|read|
|M03|revision_history (server.py 177)|История ревизий ветви|read · revisions|project|revision|read|
|M04|compare_revisions (server.py 182)|Сравнение двух ревизий|query · revision_diff|project|before, after|read|
|M05|inspect_catalogue (server.py 187)|Установленные контракты операций|search · catalogue|project|query|read|
|M06|search_docs (server.py 200)|Справка, исходники, уроки и статьи проекта|search · docs|project|query, source|read|
|M07|read_document (server.py 213)|Точное содержимое по источнику и версии|read · document|project|identifier, source, revision|read|
|M08|article_history (server.py 227)|История статьи|read · article_history|project|path, revision|read|
|M09|save_project_article (server.py 234)|Сохранить статью с проверкой Git head|write · article|project|path, base_commit, markdown, subject|docs.edit|
|M10|read_article_draft (server.py 243)|Личное трёхстороннее сравнение статьи|read · article_draft|project|draft_id, part, expected_current_commit|read|
|M11|open_workspace (server.py 258)|Открыть или создать личную область Git|write · workspace|branch|branch_id, revision, graph_name, prepared_object|edit|
|M12|copy_tutorial (server.py 268)|Копировать урок либо целый проект S01–S09|write · tutorial|workspace|workspace_id, version, identifier, snapshot, path|edit|
|M13|read_workspace_selection (server.py 292)|Переданные строки, хеш и актуальность|read · selection|workspace|workspace_id|read|
|M14|read_workspace_file (server.py 298)|Страница файла, версия и коммит|read · file|file|workspace_id, path, revision|read|
|M15|save_workspace_files (server.py 307)|Сохранить набор файлов атомарно|write · files|workspace|workspace_id, version, changes, message|edit|
|M16|apply_workflow (server.py 315)|Применить программу из IDE к ветви|write · workflow_apply|workspace|workspace_id, version, base_revision, graph_name, bindings|edit|
|M17|apply_script (server.py 324)|Зафиксировать файлы анализа и контракт выхода без запуска|write · script|workspace|workspace_id, version, base_revision, name, configuration|edit|
|M18|submit_script (server.py 332)|Отправить зафиксированный скрипт|submit · script|workspace|workspace_id, version, script_request, budget, environment|run|
|M19|inspect_project (server.py 341)|Доступные объекты ревизии|search · objects|branch|branch_id, revision|read|
|M20|read_published_revision (server.py 355)|Опубликованный снимок с действующими правами на поля|read · snapshot|project|revision|read|
|M21|read_object (server.py 361)|Объект выбранной версии|read · object|branch|branch_id, revision, object_name|read|
|M22|read_workflow_source (server.py 372)|Файл принятой программы по пути внутри снимка|read · source|branch|branch_id, revision, object_name, path, node_id|read|
|M23|fork_project (server.py 398)|Создать ветвь|write · branch|project|revision, branch_id|fork|
|M24|copy_project (server.py 403)|Создать независимую копию проекта|write · project_copy|project|revision, title|fork.project|
|M25|propose_revision (server.py 409)|Передать принятую ревизию владельцу|write · proposal|project|branch, revision, title|edit|
|M26|list_reviews (server.py 414)|Список предложений|search · reviews|project|—|read|
|M27|propose_patch (server.py 419)|Применить декларацию через MSB, сохранить отклонённый черновик|write · configuration|branch|branch_id, base_revision, entity, source_text, source_origin, bindings, json_origin, library_profile|edit|
|M28|validate_revision (server.py 442)|Проверить контракт операции и граф|validate · revision|branch|branch_id, revision, operation, object_name, attributes|read|
|M29|submit_run (server.py 462)|Запустить операцию с заданным окружением|submit · operation|branch|branch_id, revision, operation, object_name, attributes, environment|run|
|M30|get_run (server.py 473)|Статус, результат или окно календаря|monitor · job|job|job_id, result, calendar, step, variant, start_s, end_s|read|
|M31|read_run_value (server.py 491)|Значение из результата|query · value|job|job_id, path, step|read|
|M32|cancel_run (server.py 496)|Отменить задание|cancel · job|job|job_id, expected_version|run|
|M33|compare_runs (server.py 502)|Сравнить ревизии и хеши результатов|query · run_diff|job|left, right|read|
|M34|inspect_workspace (workspace.py 24)|Состояние личной области без создания|read · workspace|workspace|workspace_id|read|
|M35|replace_workspace_text (workspace.py 29)|Заменить один уникальный фрагмент|write · replace|file|workspace_id, version, path, code_commit, before, after|edit|
|M36|workspace_history (workspace.py 46)|История личной IDE|read · workspace_history|workspace|workspace_id, revision|read|
|M37|read_workspace_commit (workspace.py 52)|Содержимое коммита IDE|read · commit|workspace|workspace_id, commit|read|
|M38|read_workspace_draft (workspace.py 58)|Черновик личной области|read · workspace_draft|workspace|workspace_id, request_id|read|
|M39|read_workspace_sketch (workspace.py 64)|Незавершённая схема|read · sketch|workspace|workspace_id|read|
|M40|save_workspace_sketch (workspace.py 70)|Сохранить незавершённую схему отдельно от программы|write · sketch|workspace|workspace_id, version, revision, world, graph, bindings, positions, world_positions|edit|
|M41|validate_workspace (workspace.py 79)|Проверить файлы и привязки без запуска|validate · workspace|workspace|workspace_id, version, base_revision, bindings|read|
|M42|submit_workspace (workspace.py 88)|Запустить принятую версию программы IDE|submit · workspace|workspace|workspace_id, version, bindings, budget, environment|run|
|M43|list_workspace_runs (workspace.py 100)|Задания личной области|monitor · workspace_jobs|workspace|workspace_id|read|
|M44|get_workspace_run (workspace.py 105)|Состояние или сохранённый analysis_report|monitor · workspace_job|workspace|workspace_id, job_id, result|read|
|M45|list_script_inputs (workspace.py 111)|Расчёты и ручные правки с выбором шага и варианта|search · script_inputs|workspace|workspace_id, job_id|read|
|M46|read_analysis_inputs (workspace.py 118)|Подготовить выборку для разрешённого локального анализа|read · analysis_inputs|workspace|workspace_id, inputs, results|edit|
|M47|read_script_output (workspace.py 127)|Постраничный выход скрипта|read · script_output|workspace|workspace_id, job_id, name|read|
|M48|preview_workspace_merge (workspace.py 135)|Создать личное сравнение с принятой программой|write · merge_preview|workspace|workspace_id, version, target_revision, target_graph|edit|
|M49|read_merge_file (workspace.py 142)|Файл выбранной стороны слияния|read · merge_file|workspace|workspace_id, merge_id, path|read|
|M50|apply_workspace_merge (workspace.py 149)|Применить разрешённые конфликты|write · merge_apply|workspace|workspace_id, version, merge_id, resolutions|edit|
|M51|read_parameters (workspace.py 157)|Объявленные параметры и идентификаторы|read · parameters|workspace|workspace_id, base_revision, object_name, collection_id, row_id|read|
|M52|patch_parameters (workspace.py 165)|Изменить параметры без запуска|write · parameters|workspace|workspace_id, version, base_revision, object_name, values, auto_names|edit|
|M53|read_generator (workspace.py 172)|Настройки генератора|read · generator|workspace|workspace_id, base_revision, object_name|read|
|M54|patch_generator (workspace.py 184)|Изменить настройки без выполнения|write · generator|workspace|workspace_id, version, base_revision, object_name, execution|edit|
|M55|preview_preparation (workspace.py 191)|Зафиксировать сравнение готового задания подготовки|write · preparation_preview|workspace|workspace_id, version, base_revision, job_id, output_name|edit|
|M56|read_preparation (workspace.py 198)|Прочитать сравнение подготовки|read · preparation|workspace|workspace_id, preview_id|read|
|M57|apply_preparation (workspace.py 204)|Применить проверенную подготовку в проект|write · preparation_apply|workspace|workspace_id, version, preview_id|edit|
|M58|list_inputs (project.py 20)|Входы и контрольные суммы|search · inputs|project|after|read|
|M59|read_input (project.py 28)|Постраничные входные данные|read · input|project|sha256|read|
|M60|upload_input (project.py 35)|Загрузить или заменить малый вход по контрольной сумме|write · input|project|filename, content, encoding, media_type, replace_sha256|edit|
|M61|list_examples (project.py 57)|Примеры библиотеки|search · examples|project|components|read|
|M62|authoring_library (project.py 64)|Компоненты примера и коллекция analysis|read · library|project|collection|read|
|M63|run_options (project.py 72)|Доступные режимы запуска|read · run_options|project|—|read|
|M64|read_catalogue (project.py 77)|Страница каталога|read · catalogue|project|section, name, environment_id|read|
|M65|check_connection (project.py 97)|Проверить совместимость портов до соединения|validate · ports|project|target_operation, source_operation, source_entity, environment|read|
|M66|describe_input (project.py 107)|Описание требуемого входа|read · input_schema|branch|branch_id, revision, object_name, parameters, adapter|read|
|M67|workflow_bindings (project.py 117)|Привязки программы|read · bindings|branch|branch_id, revision, object_name, preparation|read|
|M68|preview_world (project.py 124)|Предпросмотр мира и world.py|validate · world_preview|branch|branch_id, revision, entity, source_text, previous_source, file_selection|read|
|M69|preview_workflow (project.py 133)|Предпросмотр Python из графа с исходной версией|validate · workflow_preview|branch|branch_id, revision, entity, bindings, source_origin|read|
|M70|save_workflow_source (project.py 141)|Сохранить файл конструктора с привязками|write · source|branch|branch_id, base_revision, object_name, source_text, bindings|edit|
|M71|project_events (project.py 151)|События проекта|read · events|project|after|read|
|M72|read_project_draft (project.py 156)|Конфликтная или отклонённая конфигурация|read · project_draft|project|draft_id|read|
|M73|review_changes (project.py 161)|Изменения предложения без принятия|query · review_diff|project|identity|read|
|M74|list_runs (calendar.py 19)|Задания ветви или всех разрешённых ветвей|monitor · jobs|branch|branch_id, revision, all_branches|read|
|M75|training_results (calendar.py 27)|Веса и наборы данных шага обучения|query · training|branch|branch_id, revision, graph, step|read|
|M76|run_context (calendar.py 35)|Контекст расчёта|monitor · run_context|job|job_id|read|
|M77|read_run_log (calendar.py 41)|Страница журнала|monitor · log|job|job_id|read|
|M78|run_receipt (calendar.py 46)|Квитанция отправки или управления по ключу|monitor · receipt|project|key, job_id|read|
|M79|control_run (calendar.py 53)|Пауза или возобновление с проверкой версии|write · run_state|job|job_id, action, expected_version|run|
|M80|read_schedule_view (calendar.py 61)|Данные выбранного представления расписания|query · schedule_view|job|job_id, view, step, variant, section, constraint_goal, constraint_action, field, start_s, end_s, group_offset, group_limit, line_context, time_s, resource_id, dataset, station_a, station_b, page_offset, page_limit|read|
|M81|schedule_slots (calendar.py 86)|Варианты вставки и занятые идентификаторы|query · slots|job|job_id, branch, step, variant|read|
|M82|preview_schedule (calendar.py 94)|Сравнить размещения без сохранения|query · schedule_preview|job|job_id, branch, action_id, changes, step, variant|read|
|M83|export_schedule (calendar.py 105)|Полный JSON с учётом черновых изменений|query · schedule_export|job|job_id, branch, step, variant, changes, movable|read|
|M84|save_schedule (calendar.py 116)|Новый черновик расписания с происхождением|write · schedule|job|job_id, branch, base_revision, name, step, variant, changes, movable, content|edit|
|M85|list_projects (desktop.py 42)|Личные и приглашённые проекты, поиск и страницы|search · projects|account|search, group|read|

## Ресурсы

|Тест|Было|Действие|Режим|Поля|Право|
|---|---|---|---|---|---|
|R01|aps://catalogue|Каталог|search · catalogue|query, cursor, limit|read|
|R02|aps://project|Состав ветви|search · objects|branch_id, revision, cursor, limit|read|
|R03|aps://document|Знания|read · document|identifier, source, revision, cursor, limit|read|
|R04|aps://runs/{job_id}|Состояние и результат|monitor · job|result, cursor, limit|read|

В проектной области эти ресурсы используют тот же реестр. Для аккаунта нужен явный проект через инструмент. Новые проверки execute и display выполняются отдельно.
