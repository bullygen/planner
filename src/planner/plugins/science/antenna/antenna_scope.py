"""Только antennaarray L4: внешняя ARIADNA и объявленные статистические ошибки.

Реестр описывает реализованные уравнения генератора, не сертификат точности
реальной сети. Нулевая заданная интенсивность отключает соответствующий шум.
Другой генератор обязан сохранить собственную область применимости.
"""


def observation_model_scope(forward_model='ariadna'):
    """Вернуть независимую запись моделируемых и пока не включённых эффектов."""
    return {
        'schema': 'antennaarray-model-scope-1.0',
        'forward_model': forward_model,
        'inverse_model': 'finite_differences_of_full_ariadna_at_supplied_eop; linear_clock_wet_calibration_basis',
        'covariance_operating_point': 'nominal_eop; fixed supplied clock/wet/measurement statistics',
        'truth_pointing_feedback': 'not_applied_to_L3; large offsets are linearization stress controls only',
        'modeled_random_errors': ['wet_atmosphere_delay', 'station_clock_random_walk',
                                 'station_clock_integrated_random_walk', 'baseline_delay_measurement_noise'],
        # Здесь перечисляются включённые систематики, а не пожелания на будущее.
        'optional_systematics': [],
        'not_modeled_yet': ['source_structure', 'mapping_function_error',
                            'rfi_dependent_bias', 'nonzero_clock_zwd_truth_offsets',
                            'data_transport_and_correlation_latency'],
        'assumptions': ['Полная внешняя ARIADNA: геоцентрические полиномы с tropo=True; baseline b−a',
                        'Релятивистские, приливные и станционные поправки задаются внешней моделью и её каталогами',
                        'Метео и отсутствующие станционные параметры обрабатывает внешний API по своим объявленным допущениям',
                        'Wet turbulence: frozen flow, постоянный Cn по высоте, прямые лучи, Niell wet mapping',
                        'Часовые и атмосферные процессы разных станций независимы; их baseline ошибки коррелированы',
                        'Measurement noise независим и гауссов при заданном delay_sigma_ps'],
    }
