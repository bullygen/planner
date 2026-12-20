"""Общие L1/L2 и координаты L3/L4; без ресурсной модели КА."""

from planner.domain.data.documentation import section


def entries():
    """Смысл полей следует из DecisionCodec, objective_values и GDS adapter."""
    common = dict(owner="ScenarioSnapshot", scenarios=("antennaarray", "spacecraft", "svlbi"))
    rows = [
        *section(owner='ScenarioSnapshot', prefix='config.concurrent_actions', layer='L2', guide='L2_scheduler/README.md', fields={
            'compatible_pairs': ('Разрешённые неупорядоченные пары compatibility_class (по умолчанию kind). Неуказанная пара не исполняется одновременно, даже на разных ресурсах.', None),
            'resource_limits': ('Ёмкость, единица и окна доступности именованных ресурсов. Неописанный ресурс эксклюзивен, capacity=1, unit=1.', None),
            'resource_limits.*.capacity': ('Положительная конечная ёмкость. Сумма resource_demands всех одновременно активных действий не может её превысить.', None),
            'resource_limits.*.unit': ('Общая единица capacity и resource_demands этого ресурса: например bit/s. Пересчёт единиц не выполняется.', None),
            'resource_limits.*.availability_s': ('Доступные интервалы [start, end) от эпохи сценария. Пропущенное поле означает постоянную доступность; [] — недоступность.', 's'),
        }),
        *[entry for owner in ('ObservationGoal', 'Action') for entry in section(owner=owner, prefix='parameters', layer='L2', guide='L2_scheduler/README.md', fields={
            'compatibility_class': ('Класс действия в матрице одновременной совместимости; по умолчанию kind. У Action должен совпадать с целью.', None),
            'resource_demands': ('Потребление по именам из resources, в единицах resource_limits. Для размерного ресурса обязательно; для счётного по умолчанию 1.', None),
        })],
        *section(owner='ObservationGoal', prefix='parameters', layer='L2/L3', guide='L2_scheduler/README.md', fields={
            'routine_clock_origin_s': ('Эпоха процедуры в секундах от эпохи текущего плана. Перенос между эпохами сохраняет смысл start/time; elapsed и duration не сдвигаются. Не редактируйте привязанный origin отдельно.', 's'),
        }),
        *section(owner='Action', prefix='parameters', layer='L2/L3', guide='L2_scheduler/README.md', fields={
            'routine_clock_origin_s': ('Начало отсчёта условий процедуры; должно совпадать со значением у связанной цели.', 's'),
        }),
        *section(owner="ConstraintSpec", prefix="expression", layer="L2/L3", guide="L2_scheduler/README.md", fields={
            "state_source": ("Для условий процедур: clock; antenna_station только для antennaarray; soap_telemetry, soap_ephemeris или spacecraft_resources только для КА/SVLBI. Состояния разных времён не смешиваются в одной формуле.", None),
            "state_fields": ("Числовое поле источника состояния для каждой переменной формулы. В units задайте единицу каждой использованной переменной; L3 объявляет исходные единицы.", None),
            "state_selector.station_id": ("Для antenna_station укажите ID участвующей станции или * для проверки каждой станции действия. Не применяется к ресурсам КА.", None),
        }),
        *section(owner="RoutineDefinition", prefix="", layer="L2/L3/L4", guide="L2_scheduler/README.md", fields={
            "compiler_id": ("Установленный обработчик: antenna_scan для antennaarray либо soap_action для spacecraft/svlbi. JSON не задаёт путь импорта.", None),
            "parameters_schema": ("JSON Schema Draft 2020-12 с явным $schema, properties, required и additionalProperties. Проверяется стандартным jsonschema; внешние $ref запрещены.", None),
            "nominal_duration_model": ("Для встроенных обработчиков explicit_duration_s: параметр duration_s уже выражен в SI-секундах.", None),
            "resource_effect_model": ("station_occupancy для antenna_scan либо spacecraft_resources для soap_action. Неизвестная модель отвергается.", None),
            "state_effect_model": ("antenna_drive_v3 для наземных приводов либо soap_attitude для КА. Физический результат вычисляет L3.", None),
            "simulator_action": ("antenna_track для сети; stop/scan/slew/dump для SOAP. Дополнительные параметры команды задаются в effects/action_parameters.", None),
            "science_hook": ("eop для антенного скана; для КА выбранный observation engine либо null для служебной процедуры.", None),
            "abort_conditions": ("Ссылки на hard formula: первое true завершает прогноз L3 на его сетке, сохраняет состояние и исключает последующие измерения. Это не команда физического торможения.", None),
        }),
        *section(owner="RoutineDefinition", prefix="effects", layer="L3", guide="L2_scheduler/README.md", fields={
            "resources": ("Эксклюзивные ресурсы по умолчанию: ID станций для антенного скана или spacecraft для КА. Параметр вызова resources заменяет список.", None),
            "action_parameters": ("Исходные параметры существующей физической модели действия. Значения вызова заменяют верхние ключи; итоговые эффекты рассчитывает L3.", None),
        }),
        *section(**common, prefix="config", layer="L1–L4", guide="experiment/README.md", fields={
            "description": ("Пояснение к набору входных данных; не влияет на физические расчёты.", None),
            "sources": ("Каталог небесных целей. Ссылки target_id в целях должны разрешаться в source_id каталога.", None),
            "eop": ("Параметры ориентации Земли для преобразования координат в данной конфигурации.", None),
            "geometry_step_s": ("Шаг проверки геометрических ограничений внутри действия; проверка на сетке не гарантирует поведение между узлами.", "s"),
            "max_gds_grid_cells": ("Предельное число ячеек сетки задачи GDS; превысившую бюджет задачу нужно разбить на окна.", "ячейки"),
            "past_until_s": ("Граница уже исполненной части от эпохи: repair сохраняет защищённое прошлое.", "s"),
            "constraints": ("Явные ограничения расписания; описание вида правила и его аргументов задаёт доменный checker.", None),
            "routine_definitions": ("Снимки применённых библиотечных процедур по имени. Изменение определения требует повторного instantiate_routine; созданные цели хранят hash исходного определения.", None),
            "gds": ("Параметры одного native поиска L2. Фактический расход хранится отдельно в диагностике.", None),
            "objectives": ("Компоненты целевого вектора L1 с источником, направлением и единицами каждой метрики.", None),
            "robustness": ("Конфигурация неопределённостей, отказов и проверки устойчивости L3; отсутствие блока не подтверждает надёжность.", None),
        }),
        *section(**common, prefix="config.eop", layer="L3/L4", guide="physics/README.md", fields={
            "xp_rad": ("Координата полюса xp в модели ориентации Земли.", "rad"),
            "yp_rad": ("Координата полюса yp в модели ориентации Земли.", "rad"),
            "dut1_s": ("Разность UT1−UTC; используется при преобразовании эпохи и земных координат.", "s"),
        }),
        *section(**common, prefix="config.sources.*", layer="L2–L4", guide="physics/README.md", fields={
            "source_id": ("Уникальный идентификатор источника, на который ссылаются научные цели.", None),
            "ra_rad": ("Прямое восхождение источника в заданной системе координат.", "rad"),
            "dec_rad": ("Склонение источника в заданной системе координат.", "rad"),
            "frame": ("Система координат каталога; текущий контракт использует ICRF.", None),
            "enabled": ("Разрешено ли использовать источник для будущих наблюдений.", None),
            "provenance": ("Происхождение записи и статус данных: синтетические, каталожные или подтверждённые измерениями.", None),
        }),
        *section(**common, prefix="config.gds", layer="L2", guide="external_modules/GDS.md", fields={
            "seed": ("Начальное число для случайных выборок поиска. Для повтора используйте те же входы и условия расчёта.", None),
            "iterations": ("Максимум шагов сети на один старт. Это лимит, а не число фактически выполненных шагов.", "шаги"),
            "restarts": ("Максимальное число стартов сети, включая первый. Фактические повторные старты считает network_restarts.", "старты"),
            "repair_steps": ("Максимум шагов одного min-conflicts исправления; общий расход всех попыток может быть больше.", "шаги"),
        }),
        *section(**common, prefix="config.planning_metrics", layer="L1/L2", guide="L1_optimizer/README.md", fields={
            "action_kinds": ("Виды действий для критериев расписания: число и длительность назначений, ресурсо-время, число ресурсов и целей. Генератор научных данных не требуется.", None),
        }),
        *section(**common, prefix="config.objectives.*", layer="L1", guide="physics/README.md", fields={
            "name": ("Уникальное имя компоненты целевого вектора; используется в отчётах и выборе целей оптимизации.", None),
            "source": ("Источник значения: science, planning, telemetry, execution или robustness. planning.negative_log_suitability — безразмерная сумма −ln(s) заданных soft constraints. Значение должно быть реально вычислено соответствующим уровнем.", None),
            "metric": ("Имя показателя в выходе источника; отсутствующий показатель не заменяется нулём. Для source=execution плагин L3 возвращает metrics и metric_units; для source=science эти поля возвращает L4. Метрики выбранного сценария описаны в его инструкции.", None),
            "direction": ("min — уменьшать показатель; max — увеличивать. Физическая единица при этом сохраняется.", None),
            "unit": ("Единица представления цели: s, rad, deg, A h (также Ah), byte, 1 и другие единицы Astropy. Проверяется относительно единицы результата L3/L4; совместимые величины преобразуются, неизвестные/несовместимые отклоняются. Компоненты не складываются в общий балл.", None),
            "reduction": ("Свёртка телеметрии по времени: min — минимум, max — максимум.", None),
            "bound": ("Для двухэлементного интервала robustness: lower выбирает нижнюю границу, upper — верхнюю.", None),
        }),
        *section(owner="ExperimentIntent", prefix="decisions.block_starts_s", layer="L1/L2", guide="L1_optimizer/README.md", fields={
            "*": ("Требуемое начало размещения блока в секундах от эпохи. Перемещается весь защищённый блок; начавшиеся действия не сдвигаются. Контракт и физика проверяются заново.", "s"),
        }),
    ]
    # Формулы L2 задаются также на каждом уровне PlanNode.
    fields = {
        'kind': ('Hard: formula исключает размещения при false, precedence задаёт обязательный разрыв. Soft: formula/precedence используют явную пригодность при нарушении, suitability возвращает численную пригодность.', None),
        'goal_ids': ('Уникальные известные ID целей для formula/suitability. Для hard formula список можно опустить: тогда правило действует на все действия области. Для soft нужен явный непустой список. В PlanNode ID локальные.', None),
        'source': ('Формула получает start и duration в SI-секундах, parameters действия. В узле start относительно его начала. formula возвращает bool; ошибка вычисления не равна false. Soft suitability возвращает число в (0, 1]. Состояние L3 здесь недоступно.', None),
        'unsatisfied_suitability': ('Явная пригодность при нарушении formula/precedence: строго между 0 и 1. При выполнении равна 1. Это пользовательское предпочтение, не вероятность и не инженерная оценка риска.', '1'),
        'before': ('Локальный или глобальный ID первой цели. Hard запрещает after без before; soft пара применима только при наличии обеих целей.', None),
        'after': ('ID второй цели; разрыв считается от физического окончания первой до начала второй, в секундах без отдельного округления.', None),
        'min_gap_s': ('Неотрицательный минимальный разрыв; по умолчанию 0. Для hard обязателен, для soft задаёт предпочтение.', 's'),
        'max_gap_s': ('Необязательный максимальный разрыв, не меньше min_gap_s. Для hard это верхняя граница допустимости.', 's'),
    }
    roots = [('ConstraintSpec', 'expression'), ('ScenarioSnapshot', 'config.constraints.*.expression')]
    roots += [('PlanNode', '.'.join(['children', '*'] * level + ['constraints', '*', 'expression'])) for level in range(6)]
    rows.extend(row for owner, prefix in roots for row in section(owner=owner, scenarios=('antennaarray', 'spacecraft', 'svlbi'),
        prefix=prefix, layer='L2, предпочтения для L1', guide='L2_scheduler/README.md', fields=fields))
    return rows
