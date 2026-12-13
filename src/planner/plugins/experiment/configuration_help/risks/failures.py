"""Именованные отказы: отдельные контексты antennaarray и spacecraft/svlbi."""

from planner.domain.data.documentation import section


def entries():
    """Контекст каждого поддержанного поля, единицы и границы применимости."""
    fields = {
        '': ('Именованные отказы данной страты. Каждый использует существующую модель L3/L4; вероятности задаются на уровне страты. Нельзя одновременно менять тот же вход через changes/parameters.', None),
        '*.type': ('station_outage, station_degraded_slew, scan_failure, source_unavailable, rfi_degradation, clock_degradation, atmosphere_bad, weather_station_outage или maintenance_window. data_link_outage пока not_modeled и отклоняется.', None),
        '*.station_ids': ('Станции для station_outage/weather_station_outage/maintenance_window. Теряются наблюдения на интервале; привод остаётся управляемым.', None),
        '*.source_ids': ('Источники для source_unavailable; временное исключение данных наблюдений.', None),
        '*.at_utc': ('Начало интервала недоступности в ISO UTC с Z; не раньше зафиксированного прошлого и внутри горизонта.', 'UTC'),
        '*.end_utc': ('Конец интервала после at_utc. Используется полуоткрытый интервал [at,end).', 'UTC'),
        '*.station_id': ('Одна существующая станция для изменения пределов привода, часового или атмосферного шума.', None),
        '*.scan_ids': ('Для scan_failure: ID конкретных science_scan в проверяемом плане. Ровно scan_ids либо goal_ids. Физическое движение выполняется, но пригодные задержки не выдаются.', None),
        '*.goal_ids': ('Для scan_failure: ID научных целей; преобразуются в ID их сканов после L2. Подходит для сравнения вариантов L1. Подтверждённое прошлое не меняется.', None),
        '*.delay_sigma_ps': ('Для rfi_degradation: явно заданная эффективная Gaussian sigma измерения задержки для всей реализации, не меньше nominal. Формула перевода полосы в шум отсутствует.', 'ps'),
        '*.random_walk_s2_per_s': ('Для clock_degradation: коэффициент covariance random walk всей реализации; не меньше nominal. Единица s²/s.', 's'),
        '*.integrated_walk_s2_per_s3': ('Для clock_degradation: коэффициент covariance integrated random walk; не меньше nominal. Единица s²/s³.', '1/s'),
        '*.cn_m_minus_one_third': ('Для atmosphere_bad: заданный Cn модели wet turbulence всей реализации; не меньше nominal. Высота слоя, ветер и mapping остаются в конфигурации станции.', 'm**(-1/3)'),
    }
    for axis in ('az', 'el'):
        fields[f'*.max_{axis}_speed_deg_s'] = ('Для station_degraded_slew: положительный предел скорости всей реализации, не выше nominal. Смена во время исполнения задаётся отдельным событием.', 'deg/s')
        fields[f'*.{axis}_acceleration_deg_s2'] = ('Для station_degraded_slew: положительный предел ускорения/замедления всей реализации, не выше nominal.', 'deg/s²')
    rows = []
    for owner, prefix in [('operation:assess', 'configuration'), ('ScenarioSnapshot', 'config.robustness.configuration'),
                          ('EnsembleResult', 'configuration')]:
        rows += section(owner, prefix+'.fault_strata.*.failures', scenarios=('antennaarray',),
                        layer='результаты L3/L4 для L1', guide='L3_simulator/antenna/simulator.md', fields=fields)
        rows += section(owner, prefix+'.fault_strata.*.failures', scenarios=('spacecraft', 'svlbi'),
            layer='результаты L3/L4 для L1', guide='L3_simulator/spacecraft/simulator.md', fields={
                '': ('Воздействия на исходные условия будущего прогноза. Не переписывают зафиксированное прошлое. Вероятность задаётся на уровне страты.', None),
                '*.type': ('solar_generation_low, battery_capacity_degraded, scan_failed, target_unavailable, calibrator_unavailable, cryocooler_failure, one_receiver_group_failure, formatter_storage_group_failure, downlink_a_failure, downlink_b_failure, ground_station_unavailable, dump_long_stabilization или SOAP_model_parameter_perturbation (только MC). Остальные механизмы перечислены в инструкции.', None),
                '*.parameters': ('Для SOAP_model_parameter_perturbation: полный условный вектор физических входов SOAP. Заменяет общие parameters только в этой страте, не дополняет их независимыми компонентами. Средние абсолютные, не приращения.', None),
                '*.parameters.*.path': ('Существующий физический скаляр soap_payload: масса, инерция, начальная угловая скорость корпуса или параметр исполнительного устройства с объявленной единицей. Шаг расчёта, state_vector и неподтверждённые acc_speed/dump_speed исключены.', None),
                '*.parameters.*.mean': ('Абсолютное среднее в заданной unit; не назначается вместо случайного draw. Недопустимые реализации сохраняют вес и ошибку.', None),
                '*.parameters.*.unit': ('Физическая единица входного среднего и соответствующей строки/столбца covariance. Перевод всех перекрёстных компонент выполняет общий sampler.', None),
                '*.parameter_covariance': ('Полная PSD-матрица в порядке parameters, с единицами unit_i × unit_j. Задайте одну совместную матрицу на страту. В recovery распределение не является конкретным событием.', 'unit_i × unit_j'),
                '*.dump_goal_ids': ('Для dump_long_stabilization: уникальные ID ещё не начатых целей momentum_dump. Связанная стабилизация требует проектных 3600 s; native импульс, топливо и остаточное движение проверяются отдельно. Recovery требует окна для увеличенной выдержки и зависимых действий.', None),
                '*.station_ids': ('Для ground_station_unavailable: ID наземных станций, привязанных к downlink или РСДБ baseline. На [start_s,end_s) прекращаются приём и наблюдения; бортовые команды и мощность сохраняются.', None),
                '*.scan_ids': ('Для scan_failed: ID наблюдений или калибровок. Ровно scan_ids либо goal_ids. Теряются данные, физическое исполнение сохраняется.', None),
                '*.goal_ids': ('Для scan_failed: ID научных целей или калибровок; удобно для меняющихся вариантов L1.', None),
                '*.source_ids': ('Для target_unavailable/calibrator_unavailable: известные источники. Второй тип применяется только к калибровкам.', None),
                '*.start_s': ('Начало полуоткрытого интервала потери данных относительно эпохи сценария; внутри будущего горизонта.', 's'),
                '*.end_s': ('Конец полуоткрытого интервала потери данных.', 's'),
                '*.at_s': ('Момент отключения аппаратного узла. До конца прогноза он остаётся отключённым.', 's'),
                '*.band': ('Для one_receiver_group_failure: GP2, GP3, GP4 или GP5. recording_streams смешанного режима явно указывают свою band.', None),
                '*.group_indices': ('Для formatter_storage_group_failure: индексы SSD от 0. Содержимое теряется; чтение и запись недоступны. Остальные группы не перенаправляются.', None),
                '*.load_w': ('Полный профиль мощности шины после аппаратного отказа: start_s/end_s/value, W. Покрывает горизонт; применяется с at_s. Включает все исправные нагрузки, без повторного сложения со штатной мощностью. Одновременные отказы задают одинаковый профиль совместного состояния.', None),
                '*.degradation_fraction': ('Для solar_array: новая потерянная доля КПД, не меньше исходной и не больше 1. Панели остаются незатенёнными и оптимально направленными на Солнце.', '1'),
                '*.solar_generation_w': ('Для явной выработки: полный кусочно-постоянный профиль start_s/end_s/value в W. На каждом интервале мощность не выше исходной; дырки и перекрытия запрещены.', None),
                '*.capacity_ah': ('Уменьшенная положительная ёмкость АКБ. Вместе с ней обязательно задаётся initial_charge_ah; автоматического обрезания заряда нет.', 'A h'),
                '*.initial_charge_ah': ('Заряд после деградации: не выше новой ёмкости и исходного заряда. Энергия не возникает из изменения ёмкости.', 'A h'),
                '*.reserve_ah': ('Необязательный явно изменённый защитный резерв. Без этого поля сохраняется исходное значение; critical ≤ reserve ≤ capacity.', 'A h'),
                '*.critical_ah': ('Необязательный явно изменённый критический порог. Без этого поля сохраняется исходное значение.', 'A h'),
            })
    rows += section('ScenarioSnapshot', 'config.dump_stabilization_failures', scenarios=('spacecraft', 'svlbi'),
                    layer='L3', guide='L3_simulator/spacecraft/simulator.md', fields={
        '': ('Сохранённые реализации увеличенной стабилизации. Обычно создаются именованным отказом; не меняют команды SOAP. Список может сохранять уже исполненную историю.', None),
        '*.type': ('Только dump_long_stabilization: проектное требование 3600 s, без модели затухания конструкции.', None),
        '*.dump_goal_ids': ('Уникальные ID целей momentum_dump; их связанные стабилизации проверяются с требованием 3600 s. Полный план проверяет существование ID, causal prefix допускает будущие цели.', None),
    })
    rows += section('ScenarioSnapshot', 'config.science', scenarios=('antennaarray',), layer='L4',
                    guide='L3_simulator/antenna/simulator.md', fields={
        'failed_scans': ('Явная маска потери пригодных задержек в конкретном плане. Для меняющихся планов L1 используйте именованный scan_failure с goal_ids.', None),
        'failed_scans.*.scan_id': ('Существующий ID будущего science_scan; движение и состояние L3 не откатываются.', None),
        'failed_scans.*.reason': ('Непустая причина потери данных, сохраняемая в observation_failures генератора.', None),
    })
    # Один физический контракт доступен и fault ensemble, и recovery.
    # Копируются только пути справки; новая схема отказов не вводится.
    for row in tuple(rows):
        if row['scenarios'] != ['spacecraft', 'svlbi'] or 'fault_strata' not in row['path']:
            continue
        path = row['path']
        index = path.index('fault_strata')
        suffix = path[index+3:]
        if not suffix:  # Описание списка уже принадлежит режиму recovery.
            continue
        if len(suffix) > 1 and suffix[1] in ('parameters', 'parameter_covariance'):
            continue  # Распределение MC не является конкретным событием recovery.
        rows.append(row | {'path': [*path[:index], 'cases', '*', 'event', 'failures', *suffix]})
        if row['owner'] == 'operation:assess':
            rows.append(row | {'owner': 'operation:recover_schedule', 'path': ['event', 'failures', *suffix]})
    return rows
