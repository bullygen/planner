# План L2 и L3

Основание — [постановка](task.md), [исследование и исходные измерения](research-physics.md), ревизия `3a864eaf`. Последовательность ниже относится к коду физики. Исполнитель physics11 ведёт собственный журнал, передаёт ведущему изменения числа определений, вызовов, SLOC и результаты сравнений. До сигнала ведущего правок реализации нет.

## Область и границы

С wrappers11 согласовано владение файлами. Physics11 ведёт указанные ниже модули planner и их адресные проверки. У wrappers11 остаются `twin/spacecraft/soap_adapter/adapter.py`, `domain/simulation/__init__.py`, `domain/simulation/routine_conditions.py`. Пакет внешнего SOAP, модели MSB, протокол внешних L2 и L3, публичные сигнатуры, БД, чужие рабочие файлы и проекты не менять. Общая нумерация, справочник, сборка, итоговые сценарии и публикация у ведущего.

Из согласованного списка коротких функций убрать `interferometry.catalogue` №217 и `ReceiverAdmissions.provenance` №250. У первого есть второй потребитель в [проверке полос](../../../../tests/planner/instrumentation/test_receiver_bands.py), переключить его на `svlbi_sources` с тем же изменением границы и ожидаемым `BAND_INVALID`. У второго оставить независимую копию в месте публикации. №218 `calibration_options` можно совместить с `_options`, если проверяющий путь не станет повторно разбирать запрос. Сохранить №154 как владельца неявной единичной ёмкости, №177 для копии проверенного источника измерений, №178 для общей проверки физического каталога, №209 для дробного предиката GDS, №211 для [внешнего check](../../../planner/L2_scheduler/external.md), №259 для идентичности среды без файлов проекта. У №260 и `resource_trace` обе сигнатуры и оба способа запуска опубликованы [в книге](../../../planner/physics/spacecraft/resources.md). Убирать повторное вычисление внутри вызова, не вводить вторую реализацию баланса.

## Воспроизводимые команды

Из корня определить функцию текущей оболочки. Каждый вызов идёт под общим ограничителем, одна команда за раз. Внутренние измерительные скрипты и временные численные сравнения держать в `work/agent11/physics` рабочего каталога чата и снять после передачи результатов. Для установленной проверки назначить `APS_PHYSICS_PYTHON` путём к Python итоговой сборки, `APS_PHYSICS_MODE=installed`.

```bash
aps_physics_check() {
  flock /tmp/aps-goal-dec19.lock python3 scripts/local_check.py -- bash -c '
    set -e
    D=$(mktemp -d)
    trap "rm -rf -- \"$D\"" EXIT
    export TMPDIR="$D" XDG_CACHE_HOME="$D" MPLCONFIGDIR="$D"
    python_path=$1
    mode=$2
    shift 2
    "$python_path" -I scripts/planner/check_tests.py --mode "$mode" -- -q \
      -p no:cacheprovider --basetemp="$D/tests" "$@"
  ' physics "${APS_PHYSICS_PYTHON:-.venv/bin/python}" "${APS_PHYSICS_MODE:-source}" "$@"
}
```

Снять для каждого шага исходные результаты до изменения кода, повторить команду после правки. Для изменения результата нужен Red с ожидаемым предметным расхождением, Green на том же входе и повтор после упрощения. При превышении лимита 60 с разделить группу по файлам или идентификаторам, сохранить весь выбранный набор.

### 1. Связать неизменные входы GDS

Владелец physics11. В `physics/astrometry/calibration.py` и `plugins/scheduler/optimization/gds_adapter.py` объединить проверку конфликта каталогов. Подготовить координаты один раз до выделения сетки и использовать одно направление на источник у встроенной модели. Не терять неиспользованные строки и приоритет исходной записи в spacecraft. Для внешнего адаптера учитывать изменения при `prepare`. Убрать повторное условие пропуска закреплённой цели и повтор выбора длительности, сохранив неизменность закреплённого действия. В `scheduler/spacecraft/calibrations/{options,interferometry}.py` оставить одно определение порядка калибровки и одно чтение общего каталога на полный контроль. Сохранить реальные длительности, допуски и возможность отложить только будущую калибровку при прогнозе.

```bash
aps_physics_check tests/planner/optimization/test_hard_precedence.py tests/planner/optimization/test_external_dynamics_context.py
aps_physics_check tests/planner/optimization/test_block_search.py tests/planner/optimization/test_gds_contiguous.py
aps_physics_check tests/planner/interferometry/test_svlbi_calibration.py tests/planner/instrumentation/test_receiver_bands.py
aps_physics_check tests/planner/spacecraft/test_calibration_planning.py tests/planner/astrometry/test_calibration_updates.py
```

Сравнить `gds.Problem`, порядок целей, окна, обязательность, направления и фактическую раскладку. Отдельно проверить пустую область, ошибку 0194, шаг 0,1 с, экспозицию 0,3 с и соседние значения `math.nextafter`. Снять аргумент длины в `constraints/formulas.grid_windows` и обоих местах вызова только при совпадении `gds.duration_slots` и прежнего округления на проверяемых сетках. Сохранить правило непрерывных SI-секунд в итоговом контроле.

### 2. Исключить повторное чтение классов и потребностей

Владелец physics11. В `domain/plans/concurrent_resources.py`, `scheduler/constraints/concurrent_resources.py` и `scheduler/checker.py` обрабатывать потребности и класс один раз на цель и отдельно один раз на назначенное действие. Проверку согласованности и событийный расчёт загрузки выполнять на одних подготовленных строках данного вызова. Сохранить самостоятельный контроль в `violations` для `shared_contacts` и `asset_studies`. Не вводить глобальный кэш изменяемых объектов. В конце вернуть те же коды, порядок, значения и участников нарушений.

```bash
aps_physics_check tests/planner/optimization/test_concurrent_scheduling.py tests/planner/experiment/test_shared_contact_planning.py tests/planner/experiment/test_asset_studies.py
aps_physics_check tests/planner/optimization/test_system_scheduler.py tests/planner/optimization/test_gds_statistics.py
aps_physics_check tests/planner/optimization/test_gds_primary_search.py
aps_physics_check tests/planner/runtime/test_external_twin_check.py tests/planner/runtime/test_hierarchy.py
```

Сверить численность вызовов в опыте из исследования. Полуоткрытая граница, ручная подмена класса, разные единицы, тройная загрузка шины и конфликт двух каналов должны давать прежние решения. Физический контроль итогового расписания идёт полностью.

### 3. Оставить одну формулу момента и одну сверку паспорта

Владелец physics11. В `twin/spacecraft/equipment/wheels.py` сосредоточить произведение осевого момента инерции и скорости. Использовать его в `scheduler/spacecraft/spacecraft_transition_api.py` и `outer/spacecraft/spacecraft_metrics.py`, сохранить знак в состоянии и модуль в статистике. Сверить карты реализаций. В `equipment/battery.py` и `telemetry/passport.py` убрать повтор преобразования ёмкости при подготовке, не ослабляя самостоятельную проверку батареи, изменённого паспорта и ограничение 70 А·ч. Разные контракты тепловой формы и прямого Python остаются. Использовать только совпадающие границы из `telemetry/units.py` при упрощении `spacecraft_thermal.py`.

```bash
aps_physics_check tests/planner/spacecraft/test_transition_api.py tests/planner/spacecraft/soap/test_soap_execution_contract.py
aps_physics_check tests/planner/runtime/test_execution_objectives.py tests/planner/runtime/test_provenance.py
aps_physics_check tests/planner/spacecraft/test_parameter_passports.py tests/planner/spacecraft/test_spacecraft_thermal_contract.py tests/planner/spacecraft/test_spacecraft_resource_contracts.py
aps_physics_check tests/planner/spacecraft/test_input_form.py tests/planner/interface/test_configuration_help.py
```

Сравнить начальный вектор и минимум запаса по каждому колесу при разнонаправленных скоростях, точном пределе, превышении до первого отсчёта и недостающем поле. Сравнить схемы форм, единицы и справку. При неизвестном значении не подставлять ноль.

### 4. Сохранить разрешённую передачу на границе остановки

Владелец physics11. При сверке [фикстуры контакта](../../../../tests/planner/data_transport/reception_cases.py) воспроизведено расхождение. Добавить в `tests/planner/data_transport/test_receiver_admission.py` проверку на том же входе. У `reception_case()` создать цели из действий и добавить для `send` правило остановки `elapsed >= 2` в секундах. Пересобрать траекторию с актуальным `schedule_hash`, повторить `AntennaTwin.with_inputs(...).simulate_nominal` и получить допуск станции a на 160 бит/с. Расчёт бортового баланса с телеметрией по секундам и последующее `monitor_spacecraft` должны дать на 4 с те же данные, что и ресурсный профиль.

```bash
aps_physics_check tests/planner/data_transport/test_receiver_admission.py::test_abort_preserves_admitted_transfer
```

Red на исходном маршруте ожидается из-за 20 байт в конечном состоянии при 10 байтах в профиле. До отсечки с 3 до 3,5 с разрешена передача 10 из 20 байт. При Green остаются 10 байт, отправка сохранена и будущий контакт не попал в баланс. Вызов после отказа геометрии оставляет все 20 байт. Контроль чужого плана по полному хешу остаётся до native.

В `soap_twin.py`, `radio/reception.py`, `spacecraft_resources.py` и `telemetry/routine_monitor.py` использовать в полном расчёте и его собственной отсечке тот же проверенный допуск исходной последовательности. Не принимать необработанные разрешения другого расписания. Не выдавать отсечке новый допуск. Не запускать SOAP повторно. Сверку фактической орбиты, границы контакта и ёмкость станции оставить. Повторить расчёт с остановкой вне сетки, без допуска, с пустым контактом и с отказом после остановки.

```bash
aps_physics_check tests/planner/data_transport/test_receiver_admission.py tests/planner/runtime/test_routine_conditions.py
aps_physics_check tests/planner/data_transport/test_routed_delivery.py tests/planner/spacecraft/test_delivery_clock.py tests/planner/spacecraft/test_spacecraft_data_failures.py
```

### 5. Проверять численный результат расхода топлива

Владелец physics11. В `tests/planner/spacecraft/test_native_propellant.py` добавить самостоятельный пример ручного расхода двух одновременных действий по 1e308 кг/с в течение секунды на входе `schedule()` из ресурсных тестов. До исправления воспроизведены `-inf` в состоянии и четырёх сообщениях 0950. Проверить также одиночный поток с переполнением произведения расхода на время.

```bash
aps_physics_check tests/planner/spacecraft/test_native_propellant.py::test_nonfinite_profile_balance_rejected
```

Red ожидается из-за отсутствия предметной ошибки на выходе интегратора. В `spacecraft_resources.py` сохранить проверку входа, убрать повтор знака на шаге и считать профиль только при отсутствии native-истории. Проверить конечность нового остатка перед публикацией. Green требует `1037_RESOURCE_NUMERIC_INVALID` без нечислового отсчёта. У конечного отрицательного остатка остаётся физическое нарушение 0950, у пропуска native остаётся неизвестное значение. Ведущему дополнить описание 1037 в справочнике словом «топлива». Новый код не нужен.

```bash
aps_physics_check tests/planner/spacecraft/test_native_propellant.py tests/planner/runtime/test_resource_ledger.py
```

### 6. Убрать повторную подготовку внутри ресурсной сетки

Владелец physics11. В `spacecraft_resources.py`, `radio/links.py` и при необходимости `equipment/hardware.py` удерживать только готовые постоянные параметры использованных потоков текущего расчёта. На шаге брать новые состояния каналов, проверять текущую геометрию, мощность и ёмкость. Обрабатывать каждое событие SSD один раз при переходе границы. Не изменять записи прежних отсчётов, порядок суммирования или момент включения полного профиля поломки. В `equipment/ledger.py` и интеграторе объединить учёт нарушений при сохранении независимых балансов, отмены, полной выдачи в sink и ограниченной страницы. Оставить один владелец проверки шага без изменения порядка публичных ошибок.

```bash
aps_physics_check tests/planner/spacecraft/test_spacecraft_link_failures.py tests/planner/spacecraft/test_downlink_accounting.py
aps_physics_check tests/planner/spacecraft/test_spacecraft_data_failures.py tests/planner/spacecraft/test_spacecraft_failures.py
aps_physics_check tests/planner/runtime/test_resource_ledger.py tests/planner/spacecraft/test_payload_resources.py tests/planner/spacecraft/test_spacecraft_resource_contracts.py
```

Сравнить полный и потоковый варианты на одной сетке. В контрольном FIFO при обоих шагах передано 2, разрушено 6, потеряно при записи 4 байта. Проверить отсутствие раздувания памяти по горизонту, остановку по сигналу, точное время теплового пересечения и срабатывание независимого контроля при намеренно испорченном выходе шага.

## Приёмка участка

Повторить [исходную группу](research-physics.md) и оба новых теста. Проверить `git diff --check`, неиспользуемые импорты и ссылки через тот же guard. Для изменённых модулей сверить счётчики вызовов на входах из исследования и показать итоговую разницу SLOC и AST отдельно для L2, L3, общих модулей и тестов. Сравнивать по ключам и значениям, включая коды отказов, участки времени, единицы, кратность отсчётов и идентификаторы причин. При расхождении вывести первый отличающийся путь. Из ожидаемых изменений выделить только два проверенных случая и зависимости версий реализации. При ином численном расхождении исправить причину и повторить адресный запуск.

Ведущий сверяет установленные пакеты, оба направления синхронизации, внешние плагины и [S01–S09](../../goal/SCENARIOS.md) по [ручному маршруту](../../goal/CURRENT.md). Для S05 сохранить объём на борту и квитанцию приёма, S08 — начальные моменты и реальные `rw_i`, S09 — оба времени доставки. Для остальной серии сравнить исходный и изменённый параметр в принятом Python, задание конкретной ревизии, календарь и физический ряд, затем переоткрытые результаты. Старые идентификаторы и новые хеши исполнения отделить от численной сверки. Дополнительного решения владельца для описанных проверок не требуется. Научная и аппаратная приёмка этим планом не заявляются.
