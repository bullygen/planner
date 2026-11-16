"""Калибровки spacecraft и svlbi: раздельные L2 контракты и общие данные качества.

Наблюдения связываются с калибровками явно. Число целей и наличие
обслуживания определяет пользователь; качество проверяется по каталогу.
"""

from mission_planner.domain.configuration_help import section


QUALITY = {
    "role": ("Назначение калибровки: flux, phase, bandpass или instrumental. Источник должен поддерживать выбранную роль.", None),
    "bands": ("Непустой список различных диапазонов; для каждого нужны измерения качества и порог потока.", None),
    "source_id": ("Необязательный ID фиксированного калибратора. При его отсутствии рассматриваются подходящие источники каталога.", None),
    "max_separation_deg": ("Максимальный угол между научной целью и калибратором, от 0 до 180°. Это фильтр каталога; длительность перенаведения проверяет L3.", "deg"),
    "minimum_flux_jy": ("Неотрицательный нижний порог потока отдельно для каждого диапазона из bands.", "Jy"),
    "minimum_flux_jy.*": ("Минимальный поток калибратора в данном диапазоне; сравнивается с сохранённым flux_jy.", "Jy"),
    "minimum_compactness": ("Минимальная измеренная компактная доля, от 0 до 1; не выводится из потока или имени источника.", "1"),
    "max_fractional_variability": ("Максимальная неотрицательная дробная изменчивость по данным каталога. Это заданный порог отбора, не оценка из ALMA flux.", "1"),
    "max_measurement_age_days": ("Максимальный возраст всех независимых характеристик и опорных измерений. Один день равен 86400 SI-секундам; данные должны быть пригодны до конца калибровки.", "day"),
}

STREAM = {
    "band": ("Диапазон GP, к которому относится поток записи.", None),
    "sample_rate_hz": ("Положительная частота дискретизации одного канала записи.", "Hz"),
    "bits_per_sample": ("Разрядность одного отсчёта; текущий аппаратный контракт требует 2 бита.", "bit"),
    "streams": ("Число параллельных потоков с указанными параметрами; положительное целое.", "потоки"),
    "representation": ("real — один отсчёт; iq — две компоненты I/Q на отсчёт при расчёте объёма записи.", None),
    "group_fractions": ("Доли потока по группам SSD в порядке ресурсной модели. Доли неотрицательны, их сумма равна 1.", "1"),
}


def _requests(owner):
    """Одинаковые характеристики качества, разные временные и станционные связи."""
    rows = []
    for scenario, guide in (("spacecraft", "L2_scheduler/spacecraft/observations.md"), ("svlbi", "L2_scheduler/spacecraft/observations.md")):
        scope = dict(owner=owner, scenarios=(scenario,), layer="L2/L4", guide=guide)
        rows += section(**scope, prefix="parameters", fields={
            "calibration_request": ("Явная роль, ограничения качества и условия выбора калибратора для этого действия.", None),
        })
        fields = QUALITY if scenario == "spacecraft" else QUALITY | {
            "bands": ("Полосы запроса должны в точности совпадать с полосами калибровочного скана. Для каждой нужны качество каталога и SEFD обязательных станций.", None),
        }
        rows += section(**scope, prefix="parameters.calibration_request", fields=fields)
        if scenario == "spacecraft":
            rows += section(**scope, prefix="parameters", fields={
                "flag_is_calibration_needed": ("Требуется ли калибровка научной цели Single Dish. При true заполните calibration_request.", None),
                "calibration_goal_id": ("ID назначенной цели калибровки; связь проверяется по расписанию и качеству каталога.", None),
                "calibrates_goal_id": ("ID научной цели, которую обслуживает данная калибровка Single Dish.", None),
                "calibration_role": ("Роль назначенной калибровки; должна совпадать с запросом научной цели.", None),
            })
            rows += section(**scope, prefix="parameters.calibration_request", fields={
                "position": ("before или after: калибровка до или после научного наблюдения.", None),
                "min_gap_s": ("Минимальный разрыв от конца первого действия до начала второго в выбранном порядке; неотрицателен.", "s"),
                "max_gap_s": ("Максимальный разрыв в той же паре; не меньше min_gap_s.", "s"),
            })
        else:
            rows += section(**scope, prefix="parameters", fields={
                "calibrates_goal_ids": ("Непустой список различных ID калибруемых наблюдений. Калибратор должен удовлетворять требованиям для каждого их источника.", None),
                "service_goal_id": ("Необязательный ID явно заданного обслуживания. При наличии ссылки L2 меняет его вместе с калибровочным сканом.", None),
            })
            rows += section(**scope, prefix="parameters.calibration_request", fields={
                "required_station_ids": ("Непустой список разных наземных станций, общих для калибровки и связанных наблюдений. Нужны доступность, видимость и SEFD во всех выбранных полосах.", None),
            })
    return rows


def entries():
    """Пути каталога не копируются внутрь snapshot: ближайший MSB type задаёт owner."""
    rows = []
    for scenario, key, guide in (("spacecraft", "calibration", "L2_scheduler/spacecraft/observations.md"),
                                  ("svlbi", "svlbi_calibration", "L2_scheduler/spacecraft/observations.md")):
        scope = dict(owner="ScenarioSnapshot", scenarios=(scenario,), layer="L2/L4", guide=guide)
        order = ("Явно ['omitted_priority', 'slew_s']: сначала минимум суммы приоритетов пропущенных optional целей, затем минимум подтверждённого времени перенаведений."
                 if scenario == "spacecraft" else "Явно ['slew_s']: минимум времени перенаведений среди подтверждённых рассмотренных назначений.")
        rows += section(**scope, prefix="config", fields={key: ("Каталог, контракты наблюдений и конечный бюджет выбора калибраторов для данного сценария.", None)})
        rows += section(**scope, prefix="config." + key, fields={
            "catalogue": ("Сохранённая версия DataProduct формата calibration-catalogue-1.0. Во время планирования каталог из сети не обновляется.", None),
            "contracts": ("source_id → явный физический контракт наблюдения этого калибратора.", None),
            "selection_order": (order + " Полный перебор назначений не доказывает глобальный оптимум GDS.", None),
            "max_combinations": ("Максимум проверяемых назначений, целое 1–10000. " + ("По умолчанию 32." if scenario == "spacecraft" else "Задаётся явно."), "назначения"),
        })
        prefix = "config." + key + ".contracts.*"
        rows += section(**scope, prefix=prefix, fields={
            "windows_s": ("Допустимые интервалы [начало, конец] в секундах от эпохи сценария. Они дополнительно ограничиваются горизонтом и сроком годности измерений.", "s"),
            "roll_rad": ("Заданный угол крена при построении ориентации по направлению источника и опорным осям корпуса.", "rad"),
            "pointing_tolerance_rad": ("Допустимая ошибка наведения относительно заданной ориентации; проверяется физическим L3.", "rad"),
        })
        if scenario == "spacecraft":
            rows += section(**scope, prefix=prefix, fields={
                "required_exposure_s": ("Положительная длительность калибровочного наблюдения на сетке сценария; должна помещаться в разрешённое окно.", "s"),
                "partial_science_allowed": ("Явный флаг контракта наблюдения. Калибровочный режим сам по себе не добавляет научную экспозицию основной цели; задайте false.", None),
                "instrument": ("Прибор, эксклюзивные ресурсы, мощность, полосы и потоки записи наблюдения.", None),
            })
            rows += section(**scope, prefix=prefix + ".instrument", fields={
                "name": ("Непустое имя используемого прибора.", None),
                "provenance": ("Источник параметров прибора; требуется явно.", None),
                "exclusive_resources": ("Непустой список различных ресурсов, занятых прибором; КА добавляется к ним как общий ресурс.", None),
                "additional_power_w": ("Конечная неотрицательная нагрузка прибора сверх базового потребления.", "W"),
                "bands": ("Диапазоны прибора. При наличии запроса калибровки должны покрывать все его bands.", None),
                "recording_streams": ("Потоки записи данных этого наблюдения, согласованные с ресурсной моделью.", None),
            })
            stream_prefix = prefix + ".instrument.recording_streams.*"
        else:
            rows += section(**scope, prefix=prefix, fields={
                "duration_s": ("Положительная длительность калибровочного скана КРСДБ.", "s"),
                "additional_power_w": ("Неотрицательная дополнительная нагрузка калибровочного скана.", "W"),
                "bands": ("Полосы скана: должны в точности совпадать с bands запроса калибровки.", None),
                "recording_streams": ("Явный список потоков записи калибровочного скана.", None),
                "provenance": ("Непустое происхождение физического контракта скана.", None),
            })
            stream_prefix = prefix + ".recording_streams.*"
        rows += section(**scope, prefix=stream_prefix, fields=STREAM)
    for owner in ("ObservationGoal", "Action"):
        rows += _requests(owner)
    scope = dict(owner="DataProduct", formats=("calibration-catalogue-1.0",), layer="L2/L4", guide="L2_scheduler/spacecraft/observations.md")
    rows += section(**scope, prefix="data.sources.*", fields={
        "source_id": ("Уникальный непустой ID калибратора; ключ соответствующего observation contract.", None),
        "frame": ("Система небесных координат: ICRF.", None),
        "ra_rad": ("Прямое восхождение в ICRF, 0 ≤ RA < 2π.", "rad"),
        "dec_rad": ("Склонение в ICRF, от −π/2 до π/2.", "rad"),
        "enabled": ("Разрешён ли источник при выборе будущей калибровки; по умолчанию true.", None),
        "roles": ("Непустой набор ролей из flux, phase, bandpass, instrumental.", None),
        "priority": ("Неотрицательный приоритет каталога. Не заменяет измеренные поток, компактность и изменчивость.", None),
        "measurements": ("Измерения качества по диапазонам с датами UTC и ссылками на evidence.", None),
    })
    rows += section(**scope, prefix="data.sources.*.measurements.*", fields={
        "flux_jy": ("Сохранённый неотрицательный поток в данном диапазоне; его происхождение задаёт evidence.", "Jy"),
        "compact_fraction": ("Измеренная компактная доля от 0 до 1. Обновление потока из ALMA её не обновляет.", "1"),
        "fractional_variability": ("Измеренная неотрицательная дробная изменчивость; требует собственного источника.", "1"),
        "epoch_utc": ("Общая дата характеристик, если quantity_evidence не задан. UTC должна оканчиваться Z или +00:00.", "UTC"),
        "evidence_ref": ("Общая непустая ссылка на источник характеристик; при раздельном обновлении используются quantity_evidence.", None),
        "quantity_evidence": ("Отдельные даты и источники всех трёх величин: flux_jy, compact_fraction, fractional_variability. Новая дата потока не омолаживает остальные характеристики.", None),
        "flux_estimate": ("Сохранённая оценка ALMA с ошибками, flags и hash ответа; apply повторно проверяет исходный XML.", None),
    })
    rows += section(**scope, prefix="data.sources.*.measurements.*.quantity_evidence.*", fields={
        "epoch_utc": ("Дата оценки данной величины в UTC. Проверяется независимо от других характеристик.", "UTC"),
        "evidence_ref": ("Непустая ссылка на первичный источник этой характеристики.", None),
        "support_epochs_utc": ("UTC даты исходных измерений, поддерживающих оценку; каждая учитывается в ограничении возраста.", "UTC"),
        "support_scope": ("Охват дат опорных измерений. nearest_measurement_only фиксирует известную ближайшую дату, а не полный список данных fit.", None),
        "provider": ("Поставщик измерения или оценки, например ALMA Flux Service.", None),
        "source_name": ("Имя источника в запросе поставщику данных; явное соответствие source_id задаётся assignments.", None),
        "frequency_hz": ("Частота, на которую получена оценка потока.", "Hz"),
        "snapshot_name": ("Имя сохранённого DataProduct формата alma-flux-1.0 с исходным запросом и ответом.", None),
        "estimate_index": ("Индекс соответствующей пары request/response в snapshot, начиная с нуля.", "индекс"),
    })
    operations = dict(scenarios=("spacecraft", "svlbi"), layer="Входы L2/L4", guide="L2_scheduler/spacecraft/observations.md")
    rows += section(**operations, owner="operation:refresh_calibration_flux", prefix="", fields={
        "requests": ("От 1 до 100 явных запросов потока. Операция обращается к сети и создаёт новый snapshot; существующий каталог не изменяется.", None),
        "timeout_s": ("Timeout одного HTTP запроса, 0 < значение ≤ 120; по умолчанию 30. Не является общим временем всех запросов и mirrors.", "s"),
        "allow_fallback": ("Разрешить запасной алгоритм оценки потока самого ALMA. По умолчанию false; переключение mirror — отдельный механизм.", None),
    })
    rows += section(**operations, owner="operation:refresh_calibration_flux", prefix="requests.*", fields={
        "source_name": ("Непустое ASCII имя источника в ALMA, не более 128 символов.", None),
        "date_utc": ("Дата запроса в UTC, строго YYYY-MM-DD.", "UTC date"),
        "frequency_hz": ("Конечная положительная частота оценки потока.", "Hz"),
    })
    rows += section(**operations, owner="operation:apply_calibration_flux", prefix="", fields={
        "receiver_bands": ("Обязательная копия config.receiver_bands выбранного прибора: RF/IF границы по GP2–GP5. Сохраняется в provenance каталога; частота ответа должна входить в заданный RF диапазон.", None),
        "snapshot_name": ("Имя сохранённого DataProduct формата alma-flux-1.0 в этом проекте; новый сетевой запрос не выполняется.", None),
        "assignments": ("Непустой список явных соответствий ответа источнику и диапазону. Повтор одной пары source_id/band запрещён.", None),
    })
    rows += section(**operations, owner="operation:apply_calibration_flux", prefix="assignments.*", fields={
        "estimate_index": ("Индекс пары requests/responses, начиная с нуля. Значения повторно извлекаются из исходного XML с проверкой SHA-256.", "индекс"),
        "source_id": ("ID уже существующего источника в каталоге назначения.", None),
        "band": ("Существующий диапазон measurements источника; частота ответа должна попадать в его аппаратные границы.", None),
    })
    rows += section(**operations, owner="operation:apply_calibration_catalogue", prefix="", fields={
        "catalogue_name": ("Имя версии DataProduct формата calibration-catalogue-1.0 в проекте. Создаётся новый intent; прежнее initial_schedule сбрасывается, блоки требуют новой проверки.", None),
    })
    return rows
