"""Только antennaarray L4: явные границы встроенной модели VLBI задержек.

Реестр описывает реализованные уравнения генератора, не сертификат точности
реальной сети. Нулевая заданная интенсивность отключает соответствующий шум.
Другой генератор обязан сохранить собственную область применимости.
"""


def observation_model_scope():
    """Вернуть независимую запись моделируемых и пока не включённых эффектов."""
    return {
        'schema': 'antennaarray-model-scope-1.0',
        'modeled_random_errors': ['wet_atmosphere_delay', 'station_clock_random_walk',
                                 'station_clock_integrated_random_walk', 'baseline_delay_measurement_noise'],
        # Здесь перечисляются включённые систематики, а не пожелания на будущее.
        'optional_systematics': [],
        'not_modeled_yet': ['source_structure', 'antenna_deformation', 'mapping_function_error',
                            'rfi_dependent_bias', 'station_tides', 'full_relativistic_delay',
                            'data_transport_and_correlation_latency'],
        'assumptions': ['Геометрическая задержка с преобразованием ICRF/ITRS',
                        'Wet turbulence: frozen flow, постоянный Cn по высоте, прямые лучи, Niell wet mapping',
                        'Часовые и атмосферные процессы разных станций независимы; их baseline ошибки коррелированы',
                        'Measurement noise независим и гауссов при заданном delay_sigma_ps'],
    }
