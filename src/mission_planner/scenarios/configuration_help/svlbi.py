"""Только svlbi: измерения visibility и восстановление изображения на L4."""

from mission_planner.domain.configuration_help import section


def entries():
    """Метаданные из plugins.science.svlbi, с отдельными единицами от ПВЗ."""
    science = dict(owner="ScenarioSnapshot", scenarios=("svlbi",), layer="L4", guide="L4_science/spacecraft/interferometry.md")
    ground = dict(owner="ScenarioSnapshot", scenarios=("svlbi",), layer="L2/L4", guide="L2_scheduler/antenna/interferometer.md")
    return [
        *section(owner="operation:optimize", scenarios=("svlbi",), layer="L1", guide="L1_optimizer/spacecraft/interferometry.md", prefix="variables.*", fields={
            "choices": ("Для svlbi_receiver_mode — упорядоченные ID явно заданных config.receiver_modes. Требуются type=int и bounds индексов. Режим согласованно меняет диапазоны, запись, мощность и обслуживание batch; каталог калибраторов задаёт свои режимы отдельно.", None),
            "kind": ("svlbi_scan_count выбирает начальную часть заданного пула сканов с нужными service/калибровками; svlbi_scan_duration меняет экспозицию группы; svlbi_gap_duration задаёт точный интервал между соседними сканами. Для одного выбранного скана пауза отмечается INACTIVE.", None),
            "goal_id": ("Для переменных svlbi_* — ID первого science scan (batch_anchor_goal_id). Locked/past и защищённые блоки не меняются; ссылки других процедур и пользовательских ограничений сохраняются.", None),
            "type": ("Для svlbi_scan_count требуется int. Размер пула — число заранее заданных сканов batch; поиск выбирает целое число внутри него.", None),
            "bounds": ("Две возрастающие границы: count — целые от 1 до размера пула; duration — секунды 10..300; gap — секунды ≥0. Недостаточную паузу отвергает L2. Диапазон count не может удалять critical цели или цели других переменных/ограничений.", None),
            "approval_state": ("Для svlbi_gap_duration — состояние согласования создаваемого hard ограничения: draft по умолчанию, reviewed или released. Production требует released до начала поиска; переменная сохраняет этот статус в каждом кандидате.", None),
        }),
        *section(owner="ScenarioSnapshot", scenarios=("svlbi",), layer="L1/L3", guide="physics/instrumentation/receivers.md", prefix="config.receiver_modes.*", fields={
            "label": ("Понятное пользователю название физического режима приёмников.", None),
            "bands": ("Непустой список объявленных receiver_bands. Научные параметры выбранных диапазонов задаются отдельно в science.bands.", None),
            "recording_streams": ("Явные цифровые потоки с band, sample_rate_hz, bits_per_sample, streams, representation и group_fractions по SSD. Разводка должна соответствовать resources.storage.mapping.", None),
            "additional_power_w": ("Мощность сверх фоновой нагрузки и мощности форматтера во время science_scan; калибратор может задавать собственное значение.", "W"),
            "service_power_w": ("Дополнительная мощность обслуживания перед каждым сканом batch.", "W"),
            "service_duration_s": ("Длительность обслуживания не менее 1 s. Недостаточное окно или пауза отвергаются L2.", "s"),
            "provenance": ("Непустой паспорт происхождения режима: аппаратный источник или явно синтетический вход.", None),
        }),
        *section(owner="task:svlbi_report", scenarios=("svlbi",), layer="L1–L4", guide="experiment/RESULTS.md", prefix="", fields={
            "ensemble_name": ("Необязательное имя сохранённого EnsembleResult той же версии расписания. Без него используется robustness выбранной оценки. Экспорт читает сводки и ссылки, не запускает расчёт.", None),
        }),
        *section(**ground, prefix="config", fields={
            "array_id": ("Непустой ID наземного массива КРСДБ; станции хранятся в config.stations.", None),
            "stations": ("Каталог наземных станций для баз КА–Земля: координаты, диапазоны, доступность и SEFD.", None),
        }),
        *section(**ground, prefix="config.stations.*", fields={
            "station_id": ("Уникальный ID станции массива; тот же ID используется в required_station_ids калибровки.", None),
            "ecef_m": ("Три декартовы координаты ITRS в метрах; [0,0,0] является недопустимым заполнителем.", "m"),
            "bands": ("Явные совместимые диапазоны станции. Наличие SEFD вне этого списка не разрешает участие в полосе.", None),
            "sefd_jy": ("Положительный конечный SEFD для каждого объявленного диапазона станции. Для отдельного L4 uv_geometry не обязателен; если задан, проверяется. Физические SNR-контракты L2 по-прежнему требуют чувствительности.", "Jy"),
            "availability": ("Положительные полуоткрытые окна [начало, конец) от эпохи сценария в SI-секундах. Пустой список запрещает наблюдения; весь скан и его калибровка должны помещаться в объединение окон.", "s"),
            "unavailable": ("Дополнительные интервалы запрета внутри availability; пересечение со сканом исключает его на этой станции.", "s"),
            "observation_unavailable": ("Интервалы отсутствия наблюдений, не отказ привода. Проверяются вместе с availability.", "s"),
            "available": ("Boolean общей доступности станции; false исключает её наблюдения.", None),
            "enabled": ("Boolean включения станции в наблюдения; false исключает её данные без изменения каталога.", None),
            "min_elevation_deg": ("Минимальная высота источника; используется вместе с локальной маской горизонта.", "deg"),
            "provenance": ("Происхождение входов. Для production: synthetic=false и непустые ссылки coordinates, availability, sefd, bands. Проверка ссылок не удостоверяет истинность данных.", None),
        }),
        *section(**science, prefix="config.science", fields={
            "geometry": ("Настройки geometry_only: profile.observation=uv_geometry, profile.science=uv_beam. Нужны полная ARIADNA и частоты science.bands; sky image, SEFD и covariance не требуются.", None),
            "delay_model": ("Полная ARIADNA для задержек и UVW: EOP, JPL, станции и покрывающая опорные узлы орбита L3.", None),
            "sky_model": ("Модель яркости источника на опорной частоте, используемая для синтетических visibility.", None),
            "bands": ("Частота, полоса, когерентное время и эффективность по каждому GP диапазону.", None),
            "spacecraft_sefd_jy": ("SEFD космического телескопа для каждого используемого GP диапазона.", "Jy"),
            "calibration_covariance_jy2": ("Дополнительная covariance после калибровки; null означает отсутствие заданной компоненты.", "Jy²"),
            "time_quadrature_order": ("Число узлов квадратуры усреднения measurement operator по времени.", "узлы"),
            "frequency_quadrature_order": ("Число узлов квадратуры усреднения measurement operator по полосе частот.", "узлы"),
            "dense_budget": ("Явные пределы размера плотных visibility/operator/covariance массивов до их выделения.", None),
            "reconstruction": ("Параметры регуляризованного восстановления изображения из измерений.", None),
            "provenance": ("Происхождение научных входов и допущений, включая статус идеальной калибровки.", None),
        }),
        *section(**science, prefix='config.science.geometry', fields={
            'source_id': ('ID источника для геометрии; учитываются только его исполненные science scans с пригодным сервисом/калибровкой.', None),
            'sample_interval_s': ('Максимальный интервал геометрической сетки. Проекция берётся на середине каждого интервала; это не coherence time и не усреднение по времени/полосе.', 's'),
            'max_samples': ('Положительный целый предел числа сохраняемых геометрических измерений, проверяется перед добавлением записи.', None),
            'beam_weighting': ('equal_samples: одинаковый вес каждой проекции. Не uniform uv-cell weighting и не вес по измеренному шуму.', None),
            'beam_grid': ('Явная сетка геометрического point-source response. Не требует изображения неба или реконструкции.', None),
        }),
        *section(**science, prefix='config.science.geometry.beam_grid', fields={
            'shape': ('Два нечётных числа пикселей [строки, столбцы], каждое не меньше трёх; центр соответствует phase centre.', None),
            'pixel_direction_cosine': ('Шаг направляющего косинуса l/m, безразмерный; вся сетка должна оставаться внутри l²+m²<1.', '1'),
            'max_pixels': ('Положительный целый предел произведения размеров сетки. Проверяется до выделения массивов beam.', None),
        }),
        *section(**science, prefix="config.science.sky_model", fields={
            "source_id": ("ID научного источника в каталоге сценария.", None),
            "image_jy_per_pixel": ("Двумерное неотрицательное изображение; число в каждой ячейке — интегральный поток одного пикселя в Jy, сумма даёт поток всего изображения. Это не поверхностная яркость Jy/sr.", "Jy"),
            "pixel_direction_cosine": ("Шаг сетки направляющих косинусов l,m относительно фазового центра.", "1"),
            "max_dense_pixels": ("Максимальное число пикселей для плотного оператора изображения.", "пиксели"),
            "reference_frequency_hz": ("Положительная опорная частота изображения и спектрального закона.", "Hz"),
            "spectral_index": ("Показатель степенного закона потока по частоте, скаляр или карта размера изображения.", "1"),
            "provenance": ("Источник изображения, частоты и спектральной модели; учебное кольцо не является наблюдением Sgr A*.", None),
        }),
        *section(**science, prefix="config.science.bands.*", fields={
            "frequency_hz": ("Центральная частота измерений в выбранном диапазоне.", "Hz"),
            "bandwidth_hz": ("Положительная полоса измерения для расчёта шума и частотного усреднения.", "Hz"),
            "coherence_time_s": ("Длительность когерентного интервала внутри успешно исполненного скана.", "s"),
            "correlator_efficiency": ("Эффективность коррелятора в формуле чувствительности, 0 < значение ≤ 1.", "1"),
        }),
        *section(**science, prefix="config.science.dense_budget", fields={
            "max_visibilities": ("Максимальное число комплексных измерений visibility.", "измерения"),
            "max_operator_elements": ("Максимальное число элементов плотного measurement operator.", "элементы"),
            "max_covariance_elements": ("Максимальное число элементов covariance измерений.", "элементы"),
        }),
        *section(**science, prefix="config.science.reconstruction", fields={
            "ridge_precision_jy_minus2": ("Неотрицательная точность квадратичной регуляризации изображения.", "Jy⁻²"),
            "tolerance": ("Численный допуск solver восстановления изображения.", None),
            "max_iterations": ("Предельное число итераций solver восстановления.", "итерации"),
        }),
    ]
