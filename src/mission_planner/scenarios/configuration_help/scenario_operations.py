"""Операции конкретных сценариев: антенная сеть, миссия КА и орбитальные окна КРСДБ.

Пулы антенных кандидатов не используют MILP программы КА. Событие потери
наблюдений станции сохраняет управляемость её приводов, как задано владельцем.
"""

from mission_planner.scenarios.configuration_help.operations import op
from mission_planner.scenarios.configuration_help.operations import VARIABLES
from mission_planner.scenarios.configuration_help.operations import WINDOW


def entries():
    """Объединить явно разделённые сценарные описания без импорта вычислительных engines."""
    return [*spacecraft_entries(), *antenna_entries(), *orbit_entries()]


def spacecraft_entries():
    """Только spacecraft: MILP календарь, спектральный обзор и импорт фиксированного сеанса."""
    scope = dict(scenarios=("spacecraft",), layer="L1/L2", guide="L2_scheduler/spacecraft/observations.md")
    rows = op("allocate_mission", {
        "": ("Назначить цели неделимым группам и окнам кампаний через MILP. Исполнение переходов и полная допустимость проверяются при уточнении L2/L3.", None),
        "windows": ("Непустой календарь непересекающихся окон науки, не пересекающих зарезервированные КРСДБ-сеансы.", None),
        "groups": ("Неделимые группы непересекающихся целей; точки спектрального обзора назначаются целой группой.", None),
        "objective": ("feasibility, scientific_value, priority или urgency; по умолчанию feasibility. Компоненты не складываются с неявными весами.", None),
        "time_limit_s": ("Предел времени MILP, 0 < значение ≤ 3600; по умолчанию 30. Достижение лимита не доказывает невозможность задачи.", "s"),
        "node_limit": ("Предел узлов поиска MILP, целое 1–10000000; по умолчанию 100000.", "узлы"),
        "max_assignment_pairs": ("Бюджет пар задача–окно, целое 1–2000000; по умолчанию 2000000, проверяется до построения большой матрицы.", "пары"),
    }, **scope)
    rows += op("allocate_mission", {
        "window_id": ("Уникальный непустой ID окна.", None),
        "campaign_id": ("Непустой ID кампании, которой принадлежит окно.", None),
        "mission_year": ("Метка года миссии, сохраняемая в иерархии календаря.", None),
        "start_s": ("Начало окна в секундах от эпохи миссии.", "s"),
        "end_s": ("Конец окна внутри миссионного горизонта; позже start_s.", "s"),
        "quantum_s": ("Шаг локальной сетки, кратный базовому time_quantum_s; обе границы окна должны лежать на этой сетке.", "s"),
        "allowed_modes": ("Непустой список типов действий, которым разрешено назначение в это окно.", None),
    }, prefix="windows.*", **scope)
    rows += op("allocate_mission", {
        "group_id": ("Уникальный ID группы, не конфликтующий с самостоятельными целями.", None),
        "goal_ids": ("Различные существующие цели, включаемые в одно окно вместе. Одна цель не входит в несколько групп.", None),
        "minimum_span_s": ("Явная нижняя оценка интервала группы; учитывается также сумма экспозиций. Реальные переходы затем проверяет L2/L3.", "s"),
        "maximum_span_s": ("Необязательный конечный предел интервала, не меньше minimum_span_s. Для спектрального обзора интервал должен составлять 4–8 h.", "s"),
    }, prefix="groups.*", **scope)
    scope = dict(scenarios=("spacecraft",), layer="L2/L3", guide="L2_scheduler/spacecraft/observations.md")
    rows += op("plan_survey", {
        "": ("Построить цельный спектральный обзор с проверкой переходов SOAP. При выбранном расписании задайте survey_name; при выбранном intent используется сам этот обзор.", None),
        "survey_name": ("Имя сохранённого ExperimentIntent обзора в текущем проекте; требуется при добавлении обзора к ScheduleCandidate.", None),
        "restarts": ("Число отдельных попыток построения обзора, целое 1–100; по умолчанию 3. Это внешний multistart, не native gds.restarts.", "попытки"),
        "initial_starts_s": ("Необязательный список словарей goal_id → предпочитаемый старт, по одному на попытку. Это начальные приближения, не фиксированные окна.", "s"),
        "initial_starts_s.*.*": ("Предпочитаемый старт данной цели в этой попытке, в секундах от эпохи.", "s"),
    }, **scope)
    rows += op("save_survey_block", {
        "": ("Сохранить подтверждённый непрерывный обзор как иерархический блок для последующего использования.", None),
        "survey_id": ("ID обзора в параметрах всех его scientific целей.", None),
        "start_s": ("Начало окна обзора, включая входной переход, от эпохи миссии.", "s"),
        "end_s": ("Конец окна, содержащего все точки и переходы обзора.", "s"),
    }, **scope)
    scope = dict(scenarios=("spacecraft",), layer="L2–L4", guide="L2_scheduler/spacecraft/observations.md")
    rows += op("import_fixed_session", {
        "": ("Встроить проверенный КРСДБ-сеанс в согласованное окно spacecraft, сохранив его отдельный физический и научный контекст.", None),
        "source_schedule_name": ("Имя проверенного svlbi расписания в текущем проекте.", None),
        "session_id": ("ID зарезервированного сеанса в fixed_svlbi_sessions миссии.", None),
    }, **scope)
    rows += op("infer_session", {
        "": ("Получить отдельное изображение КРСДБ из уже сохранённого смешанного dataset миссии. L3 и генерация наблюдений повторно не запускаются.", None),
        "session_id": ("ID сеанса внутри arrays.svlbi_sessions выбранного SyntheticDataset.", None),
    }, **scope)
    scope = dict(scenarios=("spacecraft",), layer="L1–L4", guide="L2_scheduler/spacecraft/observations.md")
    rows += op("add_target_of_opportunity", WINDOW | {
        "": ("Добавить срочную цель spacecraft и пересчитать будущее в указанном окне. Для момента события требуется фактический отсчёт L3.", None),
        "event": ("Событие add_target_of_opportunity с UTC временем и полным контрактом новой цели.", None),
        "pareto": ("Необязательный дополнительный поиск альтернатив L1 после локального пересчёта; сохраняет отдельный результат для выбора пользователем.", None),
    }, **scope)
    rows += op("add_target_of_opportunity", {
        "type": ("Точный тип события: add_target_of_opportunity.", None),
        "at_utc": ("Время события в UTC с Z/нулевым смещением. Должно соответствовать отсчёту L3; интервал с leap second в этом SOAP workflow пока не поддержан.", "UTC"),
        "target": ("Новая цель: source, duration_s, windows_s, contract, orientation и явный optional.", None),
    }, prefix="event", **scope)
    rows += op("add_target_of_opportunity", {
        "source": ("Полная запись источника ICRF, режима и независимых priority/scientific_value/urgency. Существующий source_id не может получать другие данные.", None),
        "duration_s": ("Экспозиция новой цели, согласованная с режимом и сеткой сценария.", "s"),
        "windows_s": ("Разрешённые [начало, конец] от эпохи, после события и внутри горизонта.", "s"),
        "contract": ("Физический контракт наблюдения: прибор, наведение, режим и калибровка по SPACECRAFT_MISSION.", None),
        "orientation": ("Оси telescope_axis_body и reference_axis_body для построения заданного наведения.", None),
        "orientation.telescope_axis_body": ("Три компоненты оси телескопа в системе корпуса.", "1"),
        "orientation.reference_axis_body": ("Три компоненты опорной оси корпуса для задания крена.", "1"),
        "optional": ("Разрешено ли пропустить цель. Для low_priority_too=true требуется optional=true.", None),
    }, prefix="event.target", **scope)
    rows += op("add_target_of_opportunity", {
        "source_id": ("ID небесного источника.", None), "frame": ("Система координат: ICRF.", None),
        "ra_rad": ("Прямое восхождение источника ICRF.", "rad"), "dec_rad": ("Склонение источника ICRF.", "rad"),
        "mode": ("point, scan_bkna, scan_spacecraft или другой поддержанный контрактом режим наблюдения.", None),
        "priority": ("Неотрицательный приоритет цели; не является научной ценностью или срочностью.", "1"),
        "scientific_value": ("Явно заданная неотрицательная научная ценность для миссионной цели; физические показатели L4 рассчитываются отдельно.", "1"),
        "urgency": ("Явно заданная неотрицательная срочность; не смешивается с другими компонентами цели автоматически.", "1"),
        "low_priority_too": ("Обязательный boolean события: относится ли цель к низкоприоритетным ToO, которые разрешено пропустить.", None),
        "enabled": ("Источник должен быть разрешён к наблюдению; по умолчанию true.", None),
    }, prefix="event.target.source", **scope)
    rows += op("add_target_of_opportunity", {
        "partial_science_allowed": ("Явно разрешено ли учитывать частичное исполнение научной экспозиции по контракту наблюдения.", None),
        "flag_is_calibration_needed": ("Требуется ли калибровка новой цели; при true заполните calibration_request.", None),
        "velocity_rad_s": ("Для scan_spacecraft: три компоненты заданной угловой скорости SOAP, хотя бы одна ненулевая.", "rad/s"),
        "max_angular_rate_rad_s": ("Для scan_spacecraft: три положительных предела модулей компонент угловой скорости корпуса.", "rad/s"),
        "attitude_trajectory": ("Для scan_spacecraft: явная опорная траектория наведения; SOAP scan не заменяет этот вход.", None),
        "instrument_contract": ("Для scan_bkna: отдельный duration/resource contract внутреннего сканирования; корпус удерживается SOAP stop.", None),
    }, prefix="event.target.contract", **scope)
    rows += pareto_entries("add_target_of_opportunity", scope, spacecraft=True)
    return rows


def antenna_entries():
    """Только antennaarray: импорт локального каталога, кандидаты, окна и события приводов."""
    scope = dict(scenarios=("antennaarray",), layer="L1/L2", guide="L4_science/astrometry/eop.md")
    rows = op("import_icrf3", {
        "": ("Импортировать уже загруженный файл ICRF3 S/X в версию каталога; сетевой запрос не выполняется.", None),
        "file_path": ("Относительный путь к файлу внутри files текущего проекта; размер не более 8 MB.", None),
        "max_sources": ("Предельное число импортируемых источников; по умолчанию 10000.", "источники"),
    }, **scope)
    rows += op("generate_antenna_candidates", {
        "": ("Создать новую антенную задачу из каталога и ровно одного варианта: явных scan_intents или воспроизводимого proposal.", None),
        "catalogue_name": ("Имя сохранённого DataProduct формата icrf3-sources-1.0 в проекте.", None),
        "scan_intents": ("Явные пожелания к сканам: источник, станции, время, экспозиция и допустимая подвижность.", None),
        "proposal": ("Параметры равномерных случайных предложений источников из явного пула. Предложение не подтверждает наблюдаемость или научное качество.", None),
    }, **scope)
    rows += op("generate_antenna_candidates", {
        "source_ids": ("Непустой список различных ID источников, из которых независимо выбираются предложения.", None),
        "station_ids": ("Явный состав станций каждого предложения; окончательная допустимость проверяется отдельно.", None),
        "start_s": ("Начало области предложений от эпохи.", "s"), "end_s": ("Конец области предложений внутри горизонта.", "s"),
        "cadence_s": ("Положительный шаг предпочитаемых стартов. Задаёт плотность предложений, а не гарантированный темп исполнения.", "s"),
        "duration_s": ("Положительная длительность каждого предложенного скана.", "s"),
        "flexibility_s": ("Неотрицательное расширение разрешённого окна в обе стороны от предпочитаемого скана.", "s"),
        "seed": ("Целое seed генератора в [0, 2⁶⁴); при тех же входах предложения воспроизводимы.", None),
        "max_candidates": ("Положительный бюджет числа предложений; по умолчанию 2000.", "кандидаты"),
    }, prefix="proposal", **scope)
    rows += op("generate_antenna_candidates", {
        "candidate_id": ("Уникальный ID будущей цели сканирования.", None),
        "source_id": ("ID существующего разрешённого источника выбранного каталога.", None),
        "station_ids": ("Различные существующие станции, не меньше minimum_stations сценария.", None),
        "preferred_start_s": ("Предпочитаемый старт на сетке сценария; весь скан должен помещаться в горизонт.", "s"),
        "duration_s": ("Длительность на сетке в пределах scan_duration_range_s.", "s"),
        "flexibility_s": ("Неотрицательный запас окна в обе стороны, на сетке сценария; окно обрезается горизонтом.", "s"),
        "priority": ("Неотрицательный приоритет, по умолчанию 1.", "1"),
        "optional": ("Разрешено ли пропустить предложенный скан; по умолчанию true.", None),
    }, prefix="scan_intents.*", **scope)
    rows += op("allocate_antenna_windows", {
        "": ("Назначить все антенные сканы последовательным окнам без научного ранжирования. Далее refine_mission выполняет L2/L3.", None),
        "windows": ("Явный список окон с goal_ids; задаётся вместо window_duration_s.", None),
        "window_duration_s": ("Длина автоматически создаваемых окон, на сетке. Назначение требует preferred_starts_s либо однозначного попадания диапазона цели в одно окно.", "s"),
        "max_windows": ("Предел числа окон, целое 1–10000; по умолчанию 10000.", "окна"),
    }, **scope)
    rows += op("allocate_antenna_windows", {
        "window_id": ("Уникальный непустой ID окна.", None),
        "start_s": ("Начало окна от эпохи; окна идут без разрывов с нулевого момента.", "s"),
        "end_s": ("Конец окна от эпохи; последнее заканчивается на горизонте.", "s"),
        "quantum_s": ("Шаг локальной сетки, совместимый с базовым шагом и границами окна.", "s"),
        "goal_ids": ("Цели этого окна. Каждая цель назначается ровно одному окну и должна в него помещаться.", None),
    }, prefix="windows.*", **scope)
    scope = dict(scenarios=("antennaarray",), layer="L1–L4", guide="L2_scheduler/antenna/network.md")
    rows += op("apply_antenna_event", WINDOW | {
        "": ("Применить событие к подтверждённому антенному плану, сохранить измеренную историю и пересчитать разрешённое будущее.", None),
        "event": ("UTC событие station_outage, source_disable или slew_performance_change.", None),
        "release_future_locks": ("Явно разрешить снять будущие locks при событии; по умолчанию false. Исполненная история остаётся защищённой.", None),
        "pareto": ("Необязательный L1 поиск будущих вариантов после repair, с отдельным результатом альтернатив.", None),
        "window_s": ("Необязательные границы [начало, конец] будущего repair. По умолчанию — от окончания управляемого торможения до горизонта, с округлением к сетке.", "s"),
    }, **scope)
    rows += op("apply_antenna_event", {
        "type": ("station_outage — только недоступность наблюдений, привод управляем; source_disable — недоступность источников; slew_performance_change — новые пределы привода.", None),
        "at_utc": ("Момент события UTC в ещё не исполненной части горизонта; состояние осей и скорости берутся из подтверждённого исполнения.", "UTC"),
        "end_utc": ("Конец недоступности, позже at_utc; обязателен для station_outage/source_disable.", "UTC"),
        "station_ids": ("Непустой список различных существующих станций для station_outage.", None),
        "source_ids": ("Непустой список различных существующих источников для source_disable.", None),
        "station_id": ("Одна станция для slew_performance_change; задайте хотя бы один новый предел скорости или ускорения.", None),
        "max_az_speed_deg_s": ("Новый положительный предел азимутальной скорости.", "deg/s"),
        "max_el_speed_deg_s": ("Новый положительный предел угломестной скорости.", "deg/s"),
        "az_acceleration_deg_s2": ("Новое положительное доступное азимутальное ускорение, используемое и для управляемого торможения.", "deg/s²"),
        "el_acceleration_deg_s2": ("Новое положительное доступное угломестное ускорение.", "deg/s²"),
    }, prefix="event", **scope)
    rows += pareto_entries("apply_antenna_event", scope, spacecraft=False)
    return rows


def pareto_entries(name, scope, *, spacecraft):
    """Разные множества переменных и причины запуска у двух сценарных событий."""
    trigger = "always или skipped_or_infeasible (по умолчанию)" if spacecraft else "always или infeasible (по умолчанию)"
    kinds = "только preferred_start" if spacecraft else "preferred_start, duration, source_choice или station_subset_choice"
    rows = op(name, {
        "trigger": ("Когда запускать L1 после локального repair: " + trigger + ".", None),
        "variables": ("Переменные только выбранных будущих целей; разрешены " + kinds + ".", None),
        "generations": ("Число поколений L1, по умолчанию 10.", "поколения"),
        "population": ("Размер популяции L1, не менее 4; по умолчанию 24.", "кандидаты"),
    }, prefix="pareto", **scope)
    fields = {key: value for key, value in VARIABLES.items() if key in ({"kind", "goal_id", "bounds", "type"} if spacecraft else {"kind", "goal_id", "bounds", "type", "choices"})}
    fields["kind"] = ("Для этого события: " + kinds + ".", None)
    rows += op(name, fields, prefix="pareto.variables.*", **scope)
    return rows


def orbit_entries():
    """Только svlbi: геометрический prefilter, отдельная материализация OEM и L2–L4."""
    scope = dict(scenarios=("svlbi",), layer="L1–L4", guide="physics/astrometry/coordinates.md")
    rows = op("search_orbit_windows", {
        "": ("Найти геометрические окна по загруженной орбите для выбранного источника. Длина каждого окна равна горизонту исходного intent; SOAP и L4 не запускаются.", None),
        "source_id": ("ID источника из каталога сценария. Если не задан, используется источник sky_model; при выключенном L4 выберите ID явно.", None),
        "orbit_path": ("Относительный путь к орбитальной таблице внутри files проекта; исходные байты сохраняются как immutable artifact.", None),
        "search_start_utc": ("Начало области поиска в UTC, покрываемое таблицей орбиты.", "UTC"),
        "search_end_utc": ("Конец области поиска в UTC, покрываемый таблицей орбиты.", "UTC"),
        "max_mean_projection_m": ("Положительный порог средней за окно геоцентрической проекции положения КА на плоскость неба. Это геометрический фильтр, не оценка качества изображения или видимости наземных станций.", "m"),
        "search_step_s": ("Положительный шаг отсчётов поиска и интегрирования средней проекции.", "s"),
        "max_gap_s": ("Максимально допустимый разрыв исходной орбитальной таблицы для интерполяции.", "s"),
        "max_search_samples": ("Бюджет числа отсчётов, целое не менее 2; по умолчанию 1000000.", "отсчёты"),
    }, **scope)
    shared = {
        "soap_step_s": ("Явный положительный шаг подготовленной орбитальной таблицы SOAP.", "s"),
        "max_rows": ("Предельное число строк подготовленной орбитальной таблицы; по умолчанию 2000000.", "строки"),
    }
    rows += op("materialize_orbit_window", shared | {
        "": ("Создать отдельный intent для выбранного геометрического окна и подготовить OEM для SOAP. Это ещё не проверка расписания.", None),
        "candidate_index": ("Индекс существующего кандидата в CandidateSearchResult формата orbit-windows-1.0, начиная с нуля.", "индекс"),
    }, **scope)
    rows += op("compare_orbit_windows", shared | {
        "": ("Оценить выбранные окна настоящими L2–L4, сохранить ошибки и выделить Pareto front подтверждённых вариантов.", None),
        "candidate_indices": ("Непустой список различных существующих индексов кандидатов, начиная с нуля.", "индексы"),
        "repair_limit": ("Предел повторных исправлений после L3 для каждого окна, от 0 до 100; по умолчанию 3.", "исправления"),
    }, **scope)
    return rows
