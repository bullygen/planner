# План упрощения вызовов

[Постановка](task.md) · [Поимённая сверка](research-wrappers.md) · [Общий план](plan.md) · [Физические правила](plan-physics.md)

Исходная ревизия `3a864eaf`. После сверки с планом физики из 286 определений предлагается оставить 232, удалить 33 и объединить 21. Для одного объединения может потребоваться несколько исходных определений. Итоговое число функций и строк считать отдельно по фактическому дереву.

## Владельцы

* Ведущий ведёт замену MCP, авторизацию, удаление внутреннего чата, общую обработку HTTP-ошибок №11–12, справочник, установочные сборки, итоговые сценарии и публикацию. В новом доступе к календарю использовать `read_job(..., calendar='window')` и явно передавать `limit` в соответствии с контрактом команды. Старый `get_run` вызывал №76. До удаления №76 завершить исходный замер MCP по [матрице](coverage.md).
* У physics11 остаются №154, 177–178, 209, 211, 217–218, 250, 259–260. У №218 сохранить возможность передать уже проверенный запрос в расчёт вариантов калибровки. У №260 сохраняются оба способа запуска. Не править их реализации вторым проходом.
* У wrappers11 шаги ниже в библиотеке и приложении, включая workspaces. Исключения в рабочей области — `selection`, `share_selection`, `workspaces/http.py` и содержательная правка `submit_script`. У SOAP меняется только связующий класс planner и его потребители, исходники отдельной библиотеки остаются прежними. Изменения интерфейса оператора ведёт исполнитель панели.

## Команды

Запуск из корня по одной команде. Локально найден Python 3.12 в `.venv` для исходников planner и установленный planner в окружении приложения. Для проверки приложения после изменения библиотеки задать `APS_APP_PYTHON` путём к среде с новым wheel. Происхождение planner проверяет сам запускатель тестов. Для повторной проверки установки задать `APS_CHECK_MODE=installed` и пути к двум окружениям итоговой поставки.

```bash
aps_wrapper_check() {
  flock /tmp/aps-goal-dec19.lock python3 scripts/local_check.py -- bash -c '
    set -e
    D=$(mktemp -d)
    cleanup_tests() {
      find "$D" -type d -exec chmod u+w {} +
      rm -rf -- "$D"
    }
    trap cleanup_tests EXIT
    export TMPDIR="$D" XDG_CACHE_HOME="$D" MPLCONFIGDIR="$D"
    owner=$1
    mode=$2
    planner_python=$3
    app_python=$4
    shift 4
    runner=$planner_python
    if [ "$owner" = app ]
    then
      runner=$app_python
    fi
    "$runner" -I "scripts/$owner/check_tests.py" --mode "$mode" -- -q \
      -p no:cacheprovider --basetemp="$D/tests" "$@"
  ' wrapper "$1" "${APS_CHECK_MODE:-source}" "${APS_PLANNER_PYTHON:-.venv/bin/python}" "${APS_APP_PYTHON:-build/checks/app/venv/bin/python}" "${@:2}"
}
```

Снять исходный результат каждой затронутой проверки. Перед изменением поведения провести Red по указанному тесту. Для новых имён импорт делать внутри теста, чтобы отсутствие точки входа выявлялось по конкретному вызову, без срыва всей коллекции. Проверить причину отказа, выполнить минимальное изменение, повторить тот же тест и его соседей, затем повторить после упрощения. Если группа занимает более минуты, разделить по файлам или конкретным ID, сохранив полный набор. Число вызовов измерить временными счётчиками на одном входе, в обычных регрессиях проверять результат и причины отказов.

## 1. Удалённый клиент

Владелец wrappers11. В `client/remote.py` объединить `_state` и `status`, сохранить таймаут каждого опроса и сопоставление ID задания с ревизией. Оставить одну операцию `control(action, ...)` для pause, resume и cancel. Запрет вложенного resume, версия, запрос с тем же ключом и восстановление подтверждения остаются в цепочке. Для журнала показывать потоковое декодирование `LogChunk.data` вместо `text`. Обновить [руководство](../../../planner/architecture/REMOTE.md) и обращения в `test_remote_client.py`.

Проверить `status(timeout=...)` с ограничением времени транспорта и чужой ревизией. До правки ожидается отказ Python из-за неизвестного аргумента, после — ограниченный таймаут и `REMOTE_REVISION_MISMATCH` для чужой ревизии. Для разделённой страницы UTF-8 проверить равенство исходной строке после чтения обеих частей. Включить сценарий потерянного ответа на команду, повтор принятой заявки, чужое задание, контроль версии, запрет вложенной очереди. Приложение повторить после установки нового wheel.

```bash
aps_wrapper_check app tests/app/server/test_remote_client.py
aps_wrapper_check app tests/app/server/test_remote_workspace.py tests/app/server/test_job_events.py
```

## 2. Модели, адаптер SOAP и плановые блоки

Владелец wrappers11. №144 убрать. Проверять пустой индекс через `validate_publications`, сохранив отказ при повреждении результата. №159 убрать. Для отдельных измерений использовать подготовленную спецификацию и `sample_value`. В `domain/hierarchy.py` вычислять идентичность конфигурации один раз в пределах проверки непустого набора блоков. Оставить отдельные хеши узлов и проверку фактической трассы.

Для №156–157 предоставить один способ восстановления типизированных конвертов без свободного кода ошибки от вызывающей стороны. При необходимости изменить только импорты и вызов восстановления в `ephemerides.py`, `telemetry/transition.py` и `scheduler/spacecraft/dynamics/callbacks.py`. Исключить ошибочное принятие результата как запроса и наоборот. Для №251, 253, 256–258 удалить административные методы из класса planner, неиспользуемое ветвление для replay и лишний псевдоним установки, если нет потребителя. Проверить обращения к внешнему пакету и исключение при недоступности установки. В тесте `test_simulator_envelopes.py` восстановить ранее сохранённый корректный объект и объект противоположного типа через единый вход. Red при отсутствии входа, Green с тем же объектом и раздельными `SIMULATOR_REQUEST_INVALID` и `SIMULATOR_RESULT_INVALID`. Сохранить `validate`, `propagate`, `run`, переносимость ссылок и бюджет реальных вызовов.

```bash
aps_wrapper_check planner tests/planner/runtime/test_result_publication.py tests/planner/runtime/test_hierarchy.py
aps_wrapper_check planner tests/planner/runtime/test_routine_conditions.py tests/planner/runtime/test_domain_contracts.py
aps_wrapper_check planner tests/planner/runtime/test_simulator_envelopes.py tests/planner/spacecraft/soap/test_soap_request_contract.py
aps_wrapper_check planner tests/planner/spacecraft/soap/test_simulator_history.py tests/planner/spacecraft/test_transition_api.py
```

## 3. Объявление операций, формы и признаки обучения

Владелец wrappers11. Объединить №163 и №235 без циклического импорта. Сохранить произвольную версию стороннего поставщика, права `admin` для `promote_model`, выбор worker для `propose` и trainer для обучения. Для №262 переиспользовать выбор по иерархии Python, сохраняя независимые таблицы форматов и параметров. Входы с runtime-параметрами не должны менять описание следующего запроса. Для №267 и №282 использовать реестр проверенных форм или описателей. Передавать неподтверждённые плагины через `forms` и `adapters`. Сверить прежние и новые описания операций в сериализованном виде.

Свести №241 и №243 к одной обработке снимка с раздельными физическими признаками. У №181 проверить представление трёх координат ECEF и двух границ каждой оси. Добавить в `tests/planner/antenna/test_input_form.py` проверку подписи и единицы каждого компонента. Red у прежнего однородного поля без подписей, Green с раздельными компонентами, теми же размерами и единицами. На доске открыть станцию, проверить все три координаты, ввести две границы и прочитать их в Python. При смене схемы проверить отображение через установленное приложение.

```bash
aps_wrapper_check planner tests/planner/runtime/test_operation_contracts.py tests/planner/runtime/test_operation_plugins.py
aps_wrapper_check planner tests/planner/runtime/test_input_forms.py tests/planner/runtime/test_system_input_adapters.py tests/planner/spacecraft/test_system_inputs.py
aps_wrapper_check planner tests/planner/antenna/test_input_form.py tests/planner/runtime/test_catalogue_binding.py
aps_wrapper_check planner tests/planner/training/graph_transformer/environment/test_training_prefix_features.py tests/planner/training/core/test_external_modules.py
aps_wrapper_check app tests/app/server/test_form_schemas.py tests/app/server/test_input_description.py
```

## 4. Протоколы, паспорта и результаты наблюдений

Владелец wrappers11. Для №185 строить продукт непосредственно в `_freeze`, повторно используя подготовленное определение. Для №191 оставить сравнение уже прочитанных и проверенных запусков. При переносе тестов использовать `read_run` или `validate_run` для сырого входа, сохранить проверки подмены паспорта, повторов и неполных пар. У №204 выдавать независимую схему через `registry_product`, исправить [главу о параметрах](../../../planner/physics/parameters.md). У №223 обращаться к подготовленным данным `scan_progress` без изменения поля результата.

У №226–228 общий конструктор продукта должен работать только с объявленным форматом и набором таблиц этого формата. Передать `ICRF3` с обязательным файлом, `CALIBRATION` с проверкой источников, `FLUX` со сверкой запросов, ответов и оценок. Проверить через `tests/planner/astrometry/test_alma_flux.py` вызов общего входа на повреждённой ссылке оценки и неизменяемость исходных данных после успешной сборки. Red при отсутствии общей функции, Green с отказом для подмены и независимыми данными для корректного снимка. Обновить `tests/fixtures`, проверки калибровки, `tutorials/astrometry/01_alma_flux_snapshot.py`, `tutorials/workflows/04_svlbi_calibrator_selection.py`, `tutorials/spacecraft/05_spacecraft_calibration.py` и `tutorials/antenna/12_antenna_plots.py`. В уроках не добавлять зависимость от тестов.

```bash
aps_wrapper_check planner tests/planner/experiment/test_experiment_protocol.py tests/planner/experiment/test_science_experiment_status.py
aps_wrapper_check planner tests/planner/experiment/test_experiment_execution.py tests/planner/spacecraft/test_parameter_passports.py
aps_wrapper_check planner tests/planner/antenna/test_antenna_catalogue.py tests/planner/antenna/test_antenna_science_plots.py
aps_wrapper_check planner tests/planner/astrometry/test_alma_flux.py tests/planner/astrometry/test_calibration_updates.py
aps_wrapper_check planner tests/planner/spacecraft/test_calibration_planning.py tests/planner/spacecraft/test_spacecraft_observations.py
aps_wrapper_check planner tests/planner/spacecraft/test_spacecraft_mission.py
```

## 5. Хранение данных, права и выбор ревизии

Владелец wrappers11. У №16 перенести расчёт в единственное место вызова. Для №23, 75 и 94 выбрать общую функцию в существующем модуле БД. Сверить текст SQL для Unicode, упорядоченных ключей и значений с вложенными словарями. Для бинарных столбцов при переносе сверить длину и SHA. У №32 сохранить компактную запись JSON пути. Для №58 оставить повторную авторизацию на каждой странице через обработчик событий. У №76 перейти на `read_job` в HTTP и согласовать с ведущим вызов в MCP. Сохранить тип результата и размер страницы 100, если limit не передан.

Убрать повторяющееся извлечение user_id в проектах, повтор `require(..., 'read')` при полном чтении личной области и дублирование выбора ветви и ревизии у чтений. Нельзя подменять полную политику идентификатором пользователя при вычислении прав токена. Сохранить проверку актуальных прав при изменениях в транзакции. Оператор открывает проект с доступом к одному графу, видит отфильтрованные привязки и отказ чтения полного снимка подготовки. После отзыва доступа открытый поток закрывается сообщением `access.revoked`. Проверить и случай явной старой ревизии, и новую вершину ветви, и отказ на ID другого проекта.

```bash
aps_wrapper_check app tests/app/server/test_portable_store.py tests/app/server/test_schema_migrations.py
aps_wrapper_check app tests/app/server/test_queue_store.py tests/app/server/test_resource_leases.py
aps_wrapper_check app tests/app/server/test_projects.py tests/app/server/test_project_http.py
aps_wrapper_check app tests/app/server/test_project_visibility.py tests/app/server/test_revision_receipts.py
aps_wrapper_check app tests/app/server/test_job_events.py tests/app/server/test_tokens_http.py
aps_wrapper_check app tests/app/server/test_calendar_activities.py tests/app/server/test_calendar_series.py
aps_wrapper_check app tests/app/server/test_workspaces.py tests/app/server/test_workspace_http.py
```

## 6. Редактор, эскиз и файлы эксперимента

Владелец wrappers11. Для №36 исключить второй вызов text_file в parse, оставив проверку сырого текста в declaration и sync. Для №38 и №80 использовать единый загрузчик снимка без попадания частных правок в кэш. В неполном эскизе допускается отсутствующая модель, на пути приёмки такое отсутствие требует отказа. Для №40 и №42 переключить preserve_edits на разбор проекта и patch_parsed. Получать manifest из объявления в main.py, очистить недоверенное поле manifest в BOARD при необходимости. Контекст эскиза читать один раз, файлы подготовки из неизменяемого bundle тоже один раз на путь.

До правки добавить в `test_world_source.py` пример с личным изменением main.py и одноимённым полем в BOARD без манифеста в main.py. Если сейчас поле подменяет объявление, Red — ошибка выбора формата или неожиданный переход в составной проект. Green — тип определяется только main.py, комментарий и независимый код сохранены. Повторить маршрут доска → IDE → доска с изменением выражения и проверкой старой ревизии. При переносе тестов удалить повторный parse уже разобранного значения. Сырые манифесты с ошибочными путями по-прежнему проверять через manifest перед declared_paths.

```bash
aps_wrapper_check app tests/app/server/test_project_source.py
aps_wrapper_check app tests/app/server/test_project_source_workspace.py tests/app/server/test_program_declaration.py
aps_wrapper_check app tests/app/server/test_generator_inputs.py tests/app/server/test_generators.py tests/app/server/test_generator_workspaces.py
aps_wrapper_check app tests/app/server/test_world_source.py
aps_wrapper_check app tests/app/server/test_live_preview.py tests/app/server/test_workspace_merge.py
aps_wrapper_check app tests/app/server/test_workflow_sources.py tests/app/server/test_prepared_inputs.py
```

## Передача

Передать ведущему перечень фактически снятых имён, оставшиеся открытые пункты и затронутые тесты, уроки и главы. Для расхождений с исходным решением указать измеренную причину. Повторить подсчёт исходных и новых возвратов вызовов одним правилом. Число сгруппированных определений не засчитывать как экономию строк. Полную проверку обеих книг, подсказок IDE, S01–S09, справочника и новых пакетов проводит ведущий по общему плану. Ручную проверку на опубликованной сборке отделять от запусков на исходниках.
