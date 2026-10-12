"""Только spacecraft/svlbi: входы SOAP и ресурсной модели L3."""

from mission_planner.domain.configuration_help import section


def entries():
    """Единицы совпадают с ресурсным C++ ядром и ресурсным адаптером L3."""
    craft = dict(owner="ScenarioSnapshot", scenarios=("spacecraft", "svlbi"), layer="L3")
    return [
        *section(owner='ObservationGoal', scenarios=('spacecraft', 'svlbi'), layer='L1–L4',
                 prefix='parameters', guide='scenarios/spacecraft/OBJECTIVES.md', fields={
            'high_priority': ('Явная принадлежность научной цели к программе высокого приоритета, boolean. Числовой priority не задаёт порог. Доли L4 включают все запрошенные цели; объединение с mandatory не удваивает цель.', None),
            'critical': ('Критическая цель, boolean. missed_critical_goals и missed_locked_critical_goals считают незавершённые команды L3, независимо от результата L4. Применимо также к служебным действиям.', None),
        }),
        *section(owner='ScenarioSnapshot', scenarios=('spacecraft', 'svlbi'), layer='L2',
                 prefix='config.scheduling_preferences', guide='scenarios/spacecraft/PREFERENCES.md', fields={
            'rules': ('Предпочтения §22. Каждое содержит metric, положительный weight и scale={value,unit}; скрытых весов нет. Удаление всего блока отключает физические soft preferences.', None),
            'max_evaluations': ('Положительный целый предел условных оценок GDS за один поиск. Исчерпание возвращает COMPUTE_BUDGET и не доказывает невозможность плана. SOAP отдельно ограничен transition.max_native_evaluations.', '1'),
            'cache_entries': ('Положительное число скалярных оценок в LRU. Трассы кандидатов в этом кэше не сохраняются.', '1'),
            'class_targets': ('Класс наблюдений → требуемая доля выполнения программы от 0 до 1. Дефицит каждого класса задаётся отдельным правилом class_completion_deficit:<kind>. Это доля выполненных целей, не требование одинакового времени.', '1'),
            'programs': ('Именованные программы: goal_ids и maximum_gap_s. Фрагментация — число разрывов сверх указанного допуска между наблюдениями программы.', None),
            'mode_paths': ('Пути внутри parameters, определяющие режим прибора. Считаются изменения их совместного значения между соседними наблюдениями. Пропуск поля — ошибка, а не выключенный режим.', None),
        }),
        *section(owner='ScenarioSnapshot', scenarios=('spacecraft', 'svlbi'), layer='L2',
                 prefix='config.scheduling_preferences.rules.*', guide='scenarios/spacecraft/PREFERENCES.md', fields={
            'metric': ('total_slew_time_s, wheel_momentum_growth_nms, dump_count, minimum_battery_reserve_margin_ah, minimum_memory_free_bytes, downlink_busy_time_s, program_fragmentation, class_completion_deficit:<kind>, missed_observation_priority, minimum_locked_slack_s или instrument_mode_switches.', None),
            'weight': ('Положительный безразмерный множитель после деления метрики на scale. Направление предпочтения закреплено названием метрики.', '1'),
            'scale': ('Явный положительный физический масштаб {value,unit}. Секунды, заряд, память и момент не складываются до приведения к безразмерному виду.', None),
            'scale.value': ('Конечное положительное значение масштаба.', None),
            'scale.unit': ('Единица, совместимая с метрикой: s, A h, byte, N m s либо 1.', None),
        }),
        *section(owner='ScenarioSnapshot', scenarios=('spacecraft', 'svlbi'), layer='L2',
                 prefix='config.scheduling_preferences.programs.*', guide='scenarios/spacecraft/PREFERENCES.md', fields={
            'goal_ids': ('Различные известные имена целей наблюдений этой программы.', None),
            'maximum_gap_s': ('Максимальный разрыв между объединёнными интервалами, который ещё не считается фрагментацией. Задаётся проектом, без неявного допуска.', 's'),
        }),
        *section(owner='task:spacecraft_report', scenarios=('spacecraft',), layer='L1–L4',
            prefix='', guide='scenarios/spacecraft/RESULTS.md', fields={
                'ensemble_name': ('Необязательное имя сохранённого EnsembleResult того же расписания. Экспорт использует сводки и ссылки, не запускает расчёт.', None),
            }),
        *section(owner='ScenarioSnapshot', scenarios=('spacecraft',), layer='L1–L4',
            prefix='config', guide='scenarios/spacecraft/RESULTS.md', fields={
                'catalogue_ref': ('Ссылка на каталог. Шаг create_catalogue_intent сохраняет SHA256; фабрики переносят версию DataProduct в происхождение целей. Экспорт сверяет строки источников, а старую ссылку без привязки показывает как declared.', None),
            }),
        *[entry for owner in ('ObservationGoal', 'Action') for entry in section(owner=owner,
            scenarios=('spacecraft', 'svlbi'), layer='L2–L4', prefix='', guide='scenarios/svlbi/ACTIONS.md', fields={
                'kind': ('Вид действия задаёт сценарный контракт. Команда корпуса указывается отдельно в parameters.soap.kind; время перенаведения учитывается по команде slew, независимо от имени процедуры. cooling_recovery не поддержан встроенной моделью и отклоняется до SOAP.', None),
                'parameters.soap.kind': ('slew — вращение корпуса к заданному quaternion; stop — гашение скорости и удержание; scan — вращение корпуса с заданной скоростью; dump — разгрузка; none — без новой команды корпуса. None не означает удержание и не выключает ресурсный баланс.', None),
            })],
        *section(owner='ScenarioSnapshot', scenarios=('spacecraft', 'svlbi'), layer='Входы L2/L4',
                 prefix='config', guide='scenarios/svlbi/RECEIVERS.md', fields={
            'receiver_bands': ('Явные RF/IF пределы GP2–GP5. Фабрика задаёт проектный default; расчёт не подставляет пропущенную конфигурацию.', None),
        }),
        *section(owner='ScenarioSnapshot', scenarios=('spacecraft', 'svlbi'), layer='Входы L2/L4',
                 prefix='config.receiver_bands.*', guide='scenarios/svlbi/RECEIVERS.md', fields={
            'rf_range_ghz': ('Положительные границы RF [min,max]. Вся научная полоса и частота импортированного измерения потока должны помещаться в диапазон.', 'GHz'),
            'max_bandwidth_hz': ('Максимальная мгновенная IF полоса одного режима. Проектный default 4e9 Hz; не является sample_rate_hz и не определяет скорость записи.', 'Hz'),
        }),
        *section(owner='ScenarioSnapshot', scenarios=('spacecraft',), layer='L1–L3',
                 prefix='config.post_cryo', guide='scenarios/spacecraft/POST_CRYO.md', fields={
            'program': ('Имя отключённой программы АЯГ: post_cryo_agn_svlbi. Текущая холодная программа планируется отдельно.', None),
            'enabled': ('Должно быть false. Новая post-cryo орбита, манёвр возвращения и каталог АЯГ пока не определены.', None),
            'blockers': ('Два явных блокера: target_catalog_missing и post_cryo_orbit_missing. Ссылки или текущая орбита не включают программу.', None),
        }),
        *section(owner='ScenarioSnapshot', scenarios=('spacecraft', 'svlbi'), layer='L1',
                 prefix='config.resource_margin_normalization.*', guide='scenarios/spacecraft/OBJECTIVES.md', fields={
            'value': ('Положительный масштаб выбранного запаса: minimum_battery_reserve_margin_ah, minimum_memory_free_bytes, minimum_propellant_reserve_margin_kg или minimum_wheel_N_margin_nms. Нормированная цель — минимум отношений запаса к явно заданному масштабу.', None),
            'unit': ('Физическая единица масштаба; должна соответствовать выбранному запасу. Нет скрытых весов или масштабов по умолчанию.', None),
        }),
        *[entry for owner in ('ObservationGoal', 'Action') for entry in section(owner=owner, scenarios=('spacecraft', 'svlbi'),
            layer='L2/L3', prefix='parameters', guide='scenarios/spacecraft/DOWNLINK.md', fields={
                'data_stream_id': ('ID одного синхронно дублируемого потока. Копии используют одинаковые интервал, темп одного канала и routing SSD; уникальные байты считаются один раз.', None),
                'recording_bus_resource': ('Имя общей шины цифровой записи. Сценарный конструктор вычисляет её demand из recording_streams, включая выбранную калибровку.', None),
                'channel_ids': ('Бортовой канал a/b для каждого элемента channel_rates_bps. Для downlink_a/downlink_b единственный канал однозначен; составному действию нужен явный список.', None),
                'ground_links.*.channel_id': ('Привязка линии к a/b. Обязательна для нескольких каналов одного действия при моделировании недоступности станции.', None),
                'ground_links.*.station_id': ('ID принимающей наземной станции. Совпадение с ID science station означает один физический объект; её outage действует на обе службы.', None),
        })],
        *section(owner='ObservationGoal', scenarios=('spacecraft',), layer='L1–L3',
                 prefix='parameters.instrument_contract.scan', guide='scenarios/spacecraft/ORIENTATION.md', fields={
            'position_angle_rad': ('Позиционный угол поля БКНА от небесного севера к востоку; при изменении крена поле сохраняется на небе.', 'rad'),
            'position_angle_frame': ('ICRF_north_through_east; конструктор наблюдения записывает систему отсчёта явно.', None),
            'center_icrf_rad': ('Центр небесного поля [RA, Dec] из координат источника.', 'rad'),
            'field_axis_body': ('Производное единичное направление оси поля в корпусе. Пересчитывается при roll; отдельно не редактируйте.', '1'),
        }),
        *section(owner='ObservationGoal', scenarios=('spacecraft', 'svlbi'), layer='L3',
                 prefix='parameters.ground_links.*.mount', guide='scenarios/spacecraft/DOWNLINK.md', fields={
            'max_direction_rate_deg_s': ('Предел результирующей скорости направления ВИРК-М, по умолчанию 0.25 deg/s. Проверка соседних лучей даёт необходимую среднюю границу; динамика привода требует отдельной модели.', 'deg/s'),
        }),
        *section(owner='ObservationGoal', scenarios=('spacecraft', 'svlbi'), layer='L1–L4',
                 prefix='parameters', guide='scenarios/spacecraft/ORIENTATION.md', fields={
            'roll_offset_rad': ('Уже применённое смещение крена от исходного контракта. Переменная L1 roll меняет кватернионы и скорость scan согласованно; отдельно это поле не редактируйте.', 'rad'),
        }),
        *section(owner='ObservationGoal', scenarios=('spacecraft',), layer='L1–L4',
                 prefix='parameters', guide='scenarios/spacecraft/ORIENTATION.md', fields={
            'calibration_roll_offset_rad': ('Смещение крена калибратора относительно его каталожного контракта. Хранится у научной цели, чтобы отбор L2 и независимая проверка восстановили одинаковое наведение.', 'rad'),
        }),
        *section(owner='task:create_catalogue_intent', scenarios=('spacecraft',), layer='L1', prefix='',
                 guide='scenarios/spacecraft/SPACECRAFT_MISSION.md', fields={
            'template_name': ('Имя сохранённой ExperimentIntent сценария spacecraft. Новая задача копирует настройки её сценария; прежние цели, блоки и решения не переносятся. Ограничения конфигурации должны подходить выбранным целям.', None),
            'source_ids': ('Необязательный список различных ID источников. Без списка используются все включённые источники; spectral_survey требует отдельной фабрики блока.', None),
            'contracts': ('Контракт наблюдения по каждому выбранному source_id: прибор, крен, допуск наведения и разрешение частичных данных. Модель не подставляет аппаратные параметры.', None),
            'orientation': ('Явные telescope_axis_body и reference_axis_body для компиляции ориентации цели.', None),
            'optional': ('Разрешить L2 пропуск выбранных целей; boolean, по умолчанию true.', None),
        }),
        *section(owner="task:generate_science_catalogue", scenarios=("spacecraft",), layer="L1", prefix="",
                 guide="scenarios/spacecraft/SPACECRAFT_MISSION.md", fields={
            "name": ("Исходное имя нового DataProduct; сохранённая версия определяется содержимым.", None),
            "count": ("Число синтетических источников, по умолчанию 1000, минимум 20. Категории не пересекаются.", "1"),
            "seed": ("Целый неотрицательный seed координат, состава и отдельного потока экспозиций; по умолчанию seed задачи.", "1"),
            "exclusion_radius_deg": ("Радиус исключённых кругов у средних эклиптических полюсов J2000, по умолчанию 10 градусов.", "deg"),
            "too_fraction": ("Минимальная доля ToO, от 0.2 до 1. Число таких источников округляется вверх.", "1"),
            "time_quantum_s": ("Сетка сохраняемых экспозиций, по умолчанию 60 s. Обзоры требуют отдельных экспозиций точек.", "s"),
            "calibration_catalogue_ref": ("Имя калибровочного каталога либо null. Генератор не выдумывает измерения калибраторов.", None),
        }),
        *section(**craft, prefix="config", guide="usage/CONFIGURATION.md", fields={
            "soap_payload": ("Управляющий JSON конкретной версии SOAP. Его физический контракт описан в документации адаптера, отдельно от общей модели MSB.", None),
            "soap_timeout_s": ("Предел времени одного вызова SOAP; суммарные пределы задания применяются дополнительно.", "s"),
            "resources": ("Ресурсная модель КА: АКБ, накопители, мощности, тепло и топливо. Антенная сеть этот блок не использует.", None),
            "wheel_momentum_limits_nms": ("Пределы модулей момента четырёх маховиков; сверяются с native телеметрией и начальными состояниями.", "N·m·s"),
            "orientation": ("Оси корпуса и ограничения ориентации относительно источников и небесных тел.", None),
            "momentum_management": ("Явная политика поиска разгрузок, стабилизации и проверки native импульса.", None),
        }),
        *section(**craft, prefix="config.soap_payload.control_systems.reaction_wheels.parameters.*",
                 guide="development/upstream/soap/adapter/PAYLOAD.md", fields={
            "dump_speed": ("Явная положительная конечная скорость изменения момента при разгрузке в текущем SOAP. Пропуск, нуль и строка отвергаются; значения учебного примера не являются характеристиками аппарата.", "N·m"),
            "acc_speed": ("Явная положительная конечная скорость изменения момента при разгоне в текущем SOAP. Не подставляется из dump_speed. Размерность следует из использования момента в закреплённом native коде; ограничения модели описаны в руководстве адаптера.", "N·m"),
        }),
        *section(**craft, prefix="config.resources", guide="reference/PHYSICS.md", fields={
            "provenance": ("Происхождение ресурсных коэффициентов и статус их инженерного подтверждения.", None),
            "battery": ("Баланс заряда АКБ с напряжением шины и КПД зарядки/разрядки.", None),
            "storage": ("Ёмкости групп накопителей, начальное заполнение и соответствие диапазонам приёмников.", None),
            "formatter": ("Мощность формирователя данных и состав работающих компонентов.", None),
            "solar_generation_w": ("Готовая мощность на шине по времени от эпохи. Задайте либо этот профиль, либо solar_array.", "W"),
            "solar_array": ("Панели постоянно направлены на Солнце и не затенены. Мощность зависит от солнечного потока, площади и КПД; площадь и деградация доступны L1 sensitivity.", None),
            "base_power_w": ("Кусочно-постоянный профиль базового потребления, к которому добавляются нагрузки действий.", "W"),
            "thermal": ("Параметры сосредоточенной тепловой модели; отсутствие блока отмечается как отсутствие модели.", None),
            "initial_propellant_kg": ("Начальный запас топлива в ресурсной модели; расход определяется native SOAP.", "kg"),
            "propellant_reserve_kg": ("Минимально допустимый остаток топлива.", "kg"),
            "cryocooler_available": ("Явное логическое true или false: доступен ли 4-K контур. При false режимы GP4/GP5 запрещены; строки и числа не принимаются.", None),
            "integration_step_s": ("Положительный шаг сетки ресурсного интегратора; границы действий и профилей добавляются отдельно.", "s"),
        }),
        *section(**craft, prefix="config.orientation", guide="scenarios/spacecraft/ORIENTATION.md", fields={
            "frame": ("geometric_ICRF: геометрические направления на тела в одной эпохе, без поправки за время распространения света.", None),
            "ephemeris": ("astropy_builtin: встроенные эфемериды с явно ограниченной точностью; сетевой загрузки нет.", None),
            "telescope_axis_body": ("Ненулевой вектор оси жёстко закреплённого телескопа в осях корпуса; нормируется перед расчётом углов.", "1"),
            "reference_axis_body": ("Ненулевой вектор, ортогональный оси телескопа; нужен конструктору наведения для определения roll.", "1"),
            "max_anti_body_angle_deg": ("Отдельные обязательные пределы для Sun, Earth и Moon. В production не выше проектных 80°.", "deg"),
            "safety_buffer_deg": ("Конечный неотрицательный угловой запас; вычитается из каждого margin.", "deg"),
            "shield_face_constraints": ("Грани асимметричного экрана: разные имена, нормали в корпусе, небесное тело и минимальный угол. Production требует непустой подтверждённый набор.", None),
            "provenance": ("Происхождение геометрии. shield_geometry_confirmed=true допускается только для подтверждённого набора граней.", None),
        }),
        *section(**craft, prefix="config.orientation.max_anti_body_angle_deg", guide="scenarios/spacecraft/ORIENTATION.md", fields={
            body: (f"Максимальный угол оси телескопа с направлением от {body}: от 0 до 180°, в production не выше 80°.", "deg")
            for body in ("Sun", "Earth", "Moon")
        }),
        *section(**craft, prefix="config.orientation.provenance", guide="scenarios/spacecraft/ORIENTATION.md", fields={
            "shield_geometry_confirmed": ("true только при инженерном подтверждении непустого набора граней экрана; обязательное условие production.", None),
        }),
        *section(**craft, prefix="config.orientation.shield_face_constraints.*", guide="scenarios/spacecraft/ORIENTATION.md", fields={
            "name": ("Уникальное непустое имя грани; используется в имени выходного margin.", None),
            "body": ("Тело, направление на которое ограничивает грань: Sun, Earth или Moon.", None),
            "normal_body": ("Ненулевой вектор нормали грани в корпусе.", "1"),
            "minimum_incidence_angle_deg": ("Минимальный угол между нормалью грани и направлением к телу, от 0 до 180°.", "deg"),
        }),
        *section(**craft, prefix="config.resources.battery", guide="reference/PHYSICS.md", fields={
            "initial_charge_ah": ("Начальный заряд АКБ.", "Ah"),
            "capacity_ah": ("Верхняя граница заряда АКБ, не более 70 Ah для spacecraft/svlbi.", "Ah"),
            "reserve_ah": ("Защитный резерв заряда; снижение ниже него создаёт нарушение.", "Ah"),
            "critical_ah": ("Критический порог заряда для классификации нарушения.", "Ah"),
            "bus_voltage_v": ("Положительное напряжение шины для преобразования мощности в ток.", "V"),
            "charge_efficiency": ("КПД зарядки, от 0 до 1 с исключением нуля.", "1"),
            "discharge_efficiency": ("КПД разрядки, от 0 до 1 с исключением нуля.", "1"),
        }),
        *section(**craft, prefix="config.resources.storage", guide="reference/PHYSICS.md", fields={
            "capacity_bytes": ("Ёмкость каждой группы накопителей; порядок совпадает с initial_used_bytes и group_fractions.", "byte"),
            "initial_used_bytes": ("Начальное заполнение каждой группы накопителей.", "byte"),
            "mapping": ("Соответствие GP2–GP5 индексам групп SSD; это отдельный аппаратный вход.", None),
            "mapping_status": ("Статус подтверждения аппаратного соответствия, например unconfirmed_scenario_input.", None),
            "capacity_unit": ("Происхождение единиц исходной ёмкости; значения capacity_bytes уже представлены байтами.", None),
        }),
        *section(**craft, prefix="config.resources.formatter", guide="reference/PHYSICS.md", fields={
            "authoritative_mode_power_w": ("Подтверждённые проектные агрегаты мощности по ключу режима, например GP2+GP4+GP5. Имеют приоритет над встроенной таблицей.", "W"),
            "idle_power_w": ("Потребление формирователя в простое.", "W"),
            "component_unit_power_w": ("Мощность одного компонента по типам SSD, FPGA, ADC и процессорной части.", "W"),
            "component_counts_by_mode": ("Число активных компонентов в каждом режиме; применяется при соответствующем варианте расчёта мощности.", None),
        }),
        *section(**craft, prefix="config.resources.solar_array", guide="scenarios/spacecraft/RESOURCES.md", fields={
            "area_m2": ("Активная площадь фотоэлементов, перпендикулярных лучам Солнца.", "m²"),
            "efficiency_bol": ("Начальный КПД фотоэлементов, от 0 до 1 с исключением нуля.", "1"),
            "degradation_fraction": ("Потерянная доля начального КПД: 0.30 оставляет 70%. Итоговый КПД EOL = efficiency_bol × (1 − degradation_fraction).", "1"),
            "bus_efficiency": ("КПД доставки энергии от фотоэлементов на шину, от 0 до 1 с исключением нуля.", "1"),
            "solar_irradiance_w_m2": ("Постоянный солнечный поток на единицу площади; reference 1361 W/m² соответствует 1 AU. Для другого расстояния задайте поток явно.", "W/m²"),
            "illumination_model": ("sun_tracking_unshadowed: непрерывное оптимальное наведение панелей и отсутствие затенения, независимо от ориентации корпуса.", None),
            "source": ("Происхождение параметров. Для проектного heritage-примера: navigator_heritage.", None),
            "flight_value_confirmed": ("Подтверждены ли параметры для данного аппарата; для heritage обязательно false.", None),
        }),
        *section(**craft, prefix="config.resources.thermal", guide="reference/PHYSICS.md", fields={
            "initial_temperature_k": ("Начальная температура узла сосредоточенной тепловой модели.", "K"),
            "heat_capacity_j_k": ("Положительная теплоёмкость моделируемого узла.", "J/K"),
            "emissivity": ("Коэффициент излучения поверхности от 0 до 1.", "1"),
            "radiator_area_m2": ("Неотрицательная излучающая площадь радиатора.", "m²"),
            "sink_temperature_k": ("Неотрицательная температура окружающего радиационного стока модели.", "K"),
            "external_heat_w": ("Заданный внешний тепловой поток в узел: положительный нагревает, отрицательный охлаждает. Модель оборудования охлаждения этим числом не задаётся.", "W"),
            "electrical_heat_fraction": ("Доля электрической нагрузки от 0 до 1, превращающаяся в тепло в этом узле.", "1"),
            "min_temperature_k": ("Нижний допустимый предел температуры.", "K"),
            "max_temperature_k": ("Верхний допустимый предел температуры.", "K"),
            "tolerance_k": ("Допуск численного теплового интегрирования.", "K"),
            "max_step_s": ("Предельный шаг теплового интегрирования.", "s"),
        }),
        *section(**craft, prefix="config.resources.solar_generation_w.*", guide="reference/PHYSICS.md", fields={
            "start_s": ("Начало участка профиля солнечной генерации от эпохи сценария.", "s"),
            "end_s": ("Конец участка профиля солнечной генерации от эпохи сценария.", "s"),
            "value": ("Мощность генерации внутри участка.", "W"),
        }),
        *section(**craft, prefix="config.resources.base_power_w.*", guide="reference/PHYSICS.md", fields={
            "start_s": ("Начало участка базового потребления от эпохи сценария.", "s"),
            "end_s": ("Конец участка базового потребления от эпохи сценария.", "s"),
            "value": ("Базовая потребляемая мощность внутри участка.", "W"),
        }),
    ]
