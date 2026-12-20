# Проверка форм, посредников и повторной работы MSB

Исходный HEAD 800112c736d4553dd34b548715f162278ad4614c. Исследовано текущее общее рабочее дерево с правками других направлений. Код проекта и тесты не изменены. Вспомогательные файлы в work/consolidate/fields. Поиски и пробы из корня под flock /tmp/aps-goal-dec19.lock python3 scripts/local_check.py --. Строки без пустых и полнострочных комментариев, со строками документации.

## Результат поиска

forms-refs.py разобрал AST src, tests, tutorials и scripts. В src/planner/plugins/experiment учтены 307 объявлений классов и функций, включая вложенные. Поиск учитывал импорт, чтение имени и атрибута, строковые имена. Полностью совпадающих тел после исключения первой строки документации не найдено. Индекс имён даёт кандидатов, он не доказывает достижимость при одноимённых атрибутах. Регистрации и ложные срабатывания проверены отдельно.

**Целиком удалить подтверждённо заброшенные формы или функции без изменения публичного поведения не удалось.** Доказанная экономия на их удалении составляет 0 строк. Есть повторные вызовы и копии внутри работающих путей.

- src/planner/ports/tasks.py, ScenarioTask.operation_descriptor получает обработчик через getattr(cls, 'run_' + kind.__name__.lower()). Поэтому run_planevaluation, run_optimizationresult, run_dataproduct и run_missionproject не требуют обычного Python-вызова для регистрации. Например, runs/measurement_task.py:42 — четыре строки обработчика EvaluationMeasurements, зарегистрированного в plugins/builtin.py. Короткие обработчики system_tasks.py:71,98 сохраняют результат через keep. Удаление их лишит соответствующие задачи входного типа.
- experiments.py:44,158 — два __post_init__ у dataclass. world/templates.py:65 — метод visit_Name преобразователя AST. design/search.py:150 — __call__ целевой функции. Все вызываются механизмами языка.
- composition.py:67 revise_program_time (8 строк), data_transport/routes.py:9 configure_delivery_routes (15), design/bindings.py:152 restore_bound_input (8), runs/results.py:190 compare_runs (3) — 34 строки функций без прямого обращения в src. Есть тесты вызова и самостоятельные примеры, у части имён исторический публичный импорт. Сохранить для клиентов. Обёртка одного изменения времени делегирует пакетному методу. Восстановление входа проверяет снимок, версию описателя и возвращает только объект.
- forms/inputs.py — required_group вызывается при построении обязательного списка полей. approval_field, earth_orientation_fields и grouped_elements применяются в нескольких местах. Перенос выражений обратно скопирует содержание. Схемы различаются намеренно. Например _object в experiment_system запрещает дополнительные поля, object_fields в forms/inputs допускает расширения. У поворотных векторов разное описание через prefixItems и однотипные items.

## Пять регистраций и браузер

pyproject.toml объявляет aps.builtin → planner.plugins.builtin:application_plugin. В src/planner/plugins/builtin.py выбираются все пять записей. Далее runtime/extensions.py, validate_plugins проверяет формы и адаптеры. runtime/registry.py:138–160, describe_inputs возвращает describe_forms(plugins). Дальнейший путь в src/app/backend/projects/catalogue/http.py:24–33, forms.py:64–77. Применяется browser_schema для draft-07, сохраняется хеш исходной схемы. Сырые input_forms нужны и отдельно, например в src/app/web/src/forms/input-model.js:64–66 для путей физических параметров.

| Регистрация | Владелец схемы в plugins/experiment | Доказательство потребления |
| --- | --- | --- |
| experiment_system | composition.py:161 system_input_form, experiment_system.py и вложенные forms/conditions, state_conditions, design | world/world-tools.tsx:71,227,235,259–260. Из неё же получены восемь схем part:experiment_system для отдельных разделов доски |
| spacecraft_model | spacecraft/input_form.py, spacecraft/forms | world/world-composition.ts:5 и tests/app/web/fields.mjs:94–95 |
| antenna_model | antenna/input_form.py с program=False | world/world-composition.ts:6 и tests/app/web/fields.mjs:120–121 |
| antennaarray | тот же конструктор с program=True добавляет цели, окна, обязательные источники и критерии | tests/app/web/fields.mjs:123–126 |
| analysis_workflow | forms/workflow.py:37 processing_input_form, PipelineDefinition c анализом каналов | workbench.tsx:287 отличает обработку от программы доски, tests/app/web/route.mjs:77,89 и forms.test.ts:24–26 |

workbench.tsx:442–463 перечисляет все формы configuration, исключая лишь type:PipelineDefinition. Именно input:analysis_workflow доступна для подготовки анализа. forms/input-contracts.ts:41–50 переносит имя формы в provenance. При повторном открытии workbench.tsx:990–992 сначала выбирает input:<имя>, затем общую type:<тип>. Путь через общую схему типа и путь предметной формы выполняют разные функции. Нельзя удалять один по совпадению имени типа MSB.

## Замер реального вызова

Проба work/consolidate/fields/forms-actual.py, sys.setprofile на текущем src/planner. Использованы изолированный Python из work/refactor/appcurrent/venv, штатный MissionPlanner, tests.fixtures.spacecraft_input.physical_inputs и tests.fixtures.observing_system.observing_system. Параметры передавались как штатные структуры. Отдельных имитаций MSB или провайдера не было. Вывод сохранён в probe.log. Измерено число вызовов, время с профилировщиком не интерпретировалось.

| Вызов | validate_plugins | forms | validate_declaration | _validate из input_forms | ExperimentIntent.from_dict | validate_system |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| get_catalogue, первый и повторный запрос, каждый | 1 | 2 | 10 | 0 | 0 | 0 |
| configure, antenna_model | 1 | 2 | 10 | 1 | 2 | 0 |
| configure, spacecraft_model | 1 | 2 | 10 | 2 | 2 | 0 |
| run_task, inspect_experiment_system | 1 | 1 | 5 | 0 | 0 | 2 |
| prepare_input, experiment_system без дополнительных условий | 1 | 2 | 10 | 2 | 0 | 1 |

Десять вызовов проверки объявления не равны десяти проверкам метасхемы. _check_schema кешируется по сериализованной схеме. При этом обход деклараций и json.dumps черновика и схемы всё равно повторяются. HTTP local_catalogue имеет собственный lru_cache, замер относится к вызовам planner, а не к каждому запросу браузера.

## Что сократить без удаления публичных методов

1. **Разбор состава при просмотре.** system_tasks.py:27–28 последовательно вызывает read_system и system_view. experiment_system.py:325,331 дважды вызывает validate_system по одному словарю. Разделить внутреннее чтение формата и создание проверенного индекса, передать индекс в приватную сборку ответа. Публичные read_system и system_view должны по-прежнему проверять независимые обращения. Устраняется второй проход, не тело проверок и не проверка формата. Подтвердить счётчиком на inspect_experiment_system, отрицательными тестами неверной роли, оборванной ссылки и циклического монтажа.
2. **Один MSB-объект на configure.** В antenna/input_form.py:126 и spacecraft/input_form.py:54 конструктор ExperimentIntent.from_dict вызывается для предметного валидатора. Затем operations/workflow.py:74 снова создаёт такое же дерево с добавленной provenance.input_form. Выигрыш — один из двух полных разборов на каждый такой ввод. Следует сначала восстановить объект допущенного типа стандартным путём Configure, а проверку штатного измерительного оборудования применять к уже собранному объекту. Сохранить публичные словарные валидаторы для отдельных вызовов и контракт внешнего InputForm.validate, не доверять любому возвращённому плагином объекту. Проверить порядок отказов, происхождение, неизменность образца и отсутствие публикации при ошибке. Проверки восстановленного задания L3 и отдельного процесса остаются.
3. **Декларации форм.** runtime/extensions.py:115 вызывает forms(result) перед дополнительными проверками расширений. Возвращённая карта теряется. runtime/catalogue/input_forms.py:165–173 создаёт её заново в describe_forms или _input_form. Для одной операции построения каталога можно не повторять валидацию при уже проверенном и неизменном наборе. Кеш на весь процесс по адресу объекта небезопасен, т.к. schema и draft — изменяемые словари даже у frozen InputForm. Внешние вызовы forms и describe_forms обязаны сохранить защиту от коллизий. Удалять ограничения x-options-from, x-unique-key и x-state-choice на основании наличия MSB нельзя.
4. **Ненужные временные объекты.** В composition.py:_validate_context при наличии только workflow_ref создаётся system_product, который не читается. Перенести создание ниже раннего выхода snapshot_workflow. На этой ветви экономятся создание DataProduct, копирование и повторная проверка физического состава без удаления строк. Проверить прямой вызов validate_context с недопустимым именем и составом, не менять обязательные отказы. В system_input_form черновик каждый раз создаётся локально из независимой system_schema, поэтому в строке 178 можно вернуть draft напрямую. Замена одного выражения, без изменения SLOC.
5. **Сборка физических полей.** В compose_experiment вспомогательные deepcopy для joint_science, planning, optimization, state_conditions и отдельных словарей constraints перекрываются deepcopy всего определения в system_product. При сохранении изоляции входа достаточно одной границы копирования, но перед переносом проверить отсутствие мутации в validate_system, включая сторонние описатели и неизменность списков при ошибке. Последовательность 18 строк if ... is not None у опциональных параметров можно выразить группами скалярных значений и списков, не меняя сигнатуры, порядка полей и преобразования ConstraintSpec.to_dict. Оценка 5–9 рабочих строк, не подтверждённая выполненным изменением. Не устранять единственный вызов deepcopy в system_schema, так как форма меняет описание workflow_ref в собственной копии.
6. **Загрузка снимков.** intent_experiment.py:49 и :63 оба вызывают ExperimentIntent.from_dict. Здесь первая проверка допуска протокола и рабочий запуск отдельного случая могут происходить в разных процессах. Удалять одну из проверок по совпадению имени функции нельзя. Аналогично read_bound_system проверяет хеш, полноту ролей и назначений, а restore_model проверяет совместимость установленного адаптера.

## Границы экономии

Из 8187 SLOC в 71 Python-файле experiment на два каталога forms и два input_form.py пришлось 1290 строк в 12 файлах с двумя пустыми __init__.py. В том числе формы conditions, state_conditions, design и workflow занимают 128, 114, 202 и 59 строк. Общая библиотека inputs занимает 124, аппаратные поля spacecraft/forms — 409, две точки входа antenna и spacecraft — 122 и 132. В experiment_system.py ещё 102 строки у конструктора схемы _validator и 106 у предметной validate_system. Последние 106 строк необходимы для ролей, ссылок, окон и времени. Два запуска этого кода не означают, что можно вырезать 106 строк.

В runtime/catalogue/input_forms.py 12 строк forms и 12 validate_declaration. Потенциально устраняется один обход пяти форм внутри отдельной операции, не сами определения. Публичный validate_input занимает три строки. В src не найден его прямой потребитель для декларативных форм, но tests/planner/runtime/test_input_forms.py:5,87,89 импортирует его и проверяет самостоятельную проверку ссылок. Удаление сломает импорт. Аналогично реэкспорт analysis_workflow из composition нужен tutorials/workflows/10_science_workflow.py:15.

Наибольший наблюдаемый эффект — число повторных проверок и аллокаций. Для экономии текста есть небольшой кандидат compose_experiment. Приведённые выше 5–9 строк являются оценкой удаления развёрнутых присваиваний. Чистый эффект дополнительных внутренних помощников нельзя суммировать с этой оценкой до написания и проверки. Рефакторинг, публикация и повторный браузерный маршрут в этом исследовании не выполнялись.
