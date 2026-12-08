"""Только antennaarray, результаты L2–L4 для L1: оценка восстановления по событиям.

Это отдельный режим assess. Не добавляет ресурсную модель КА и не задаёт
вероятности отказов за пользователя. Вложенные события используют тот же
контракт, что операция apply_antenna_event.
"""

from planner.domain.configuration_help import section


def entries():
    """Контекстная справка режима, его альтернативных случаев и научных порогов."""
    fields = {
        "mode": ("antenna_recovery: каждый альтернативный случай независимо применяет событие к исходному плану, выполняет repair и повторную оценку науки. Не совмещается с fidelity_policy.", None),
        "cases": ("Непустой список альтернативных случаев; это конечное взвешенное распределение событий, а не последовательность отказов и не Monte Carlo.", None),
        "cases.*.name": ("Уникальное имя случая для таблицы результатов.", None),
        "cases.*.probability": ("Заданная вами вероятность случая в [0,1]; сумма по всем случаям равна 1. Нулевой вес исключает случай из среднего, но сохраняет его в проверке худшего случая.", "1"),
        "cases.*.window_s": ("Необязательные начало/конец локального repair от эпохи на сетке L2. Начало должно быть не раньше конца физической остановки; по умолчанию используется оставшийся горизонт после неё.", "s"),
        "cases.*.goal_ids": ("Необязательный список ID будущих целей для перепланирования. Прерванные цели включаются автоматически.", None),
        "cases.*.release_future_locks": ("По умолчанию false; true разрешает снять будущие locks и блоки в копии плана этого случая. Прошлое сохраняется.", None),
        "cases.*.event": ("Событие stop_and_replan: недоступность наблюдений станции/источника или изменение пределов привода. Подробный контракт — ANTENNA_EVENTS.md.", None),
        "cases.*.event.type": ("station_outage, source_disable или slew_performance_change. station_outage оставляет привод управляемым.", None),
        "cases.*.event.at_utc": ("Время события в ISO UTC с Z, внутри будущей части горизонта. Не округляется на сетку L2.", "UTC"),
        "cases.*.event.end_utc": ("Для station_outage/source_disable: конец недоступности позже at_utc. Интервал полуоткрытый [at,end).", "UTC"),
        "cases.*.event.station_ids": ("Для station_outage: непустой список уникальных существующих ID станций.", None),
        "cases.*.event.source_ids": ("Для source_disable: непустой список уникальных существующих ID источников.", None),
        "cases.*.event.station_id": ("Для slew_performance_change: ID изменяемой станции; нужен минимум один новый положительный предел скорости/ускорения.", None),
    }
    for axis in ("az", "el"):
        fields[f"cases.*.event.max_{axis}_speed_deg_s"] = ("Новый положительный предел скорости оси; фактическая начальная скорость не обрезается.", "deg/s")
        fields[f"cases.*.event.{axis}_acceleration_deg_s2"] = ("Новый положительный предел ускорения/замедления оси для остановки и последующих движений.", "deg/s²")
    rows = []
    for owner, prefix in (("operation:assess", "configuration"),
                          ("ScenarioSnapshot", "config.robustness.configuration"),
                          ("EnsembleResult", "configuration")):
        rows += section(owner, prefix, scenarios=("antennaarray",), layer="результаты L2–L4 для L1",
                        guide="L2_scheduler/antenna/network.md", fields=fields)
    common = {
        'mode': ('recovery: выбранный twin готовит событие, L2 исправляет будущее, L3/L4 проверяют результат. Конечные cases; без fidelity_policy. antenna_recovery использует отдельный контракт остановки сети.', None),
        'cases': ('Альтернативные независимые случаи от одного исходного физически проверенного плана.', None),
        'cases.*.name': ('Уникальное имя случая.', None),
        'cases.*.probability': ('Явный вес в [0,1]; сумма cases равна 1. Это не оценка вероятности по Monte Carlo.', '1'),
        'cases.*.event': ('Событие по контракту recovery_model выбранного twin; новые приборы описывают его в своём плагине.', None),
        'cases.*.window_s': ('Обязательное будущее окно repair [начало, конец] на сетке L2, без разрезания действий.', 's'),
        'cases.*.goal_ids': ('Обязательные уникальные ID целей, которые разрешено перепланировать в окне. Остальные действия сохраняются.', None),
        'quantiles': ('Уровни квантилей научных потерь в [0,1]; по умолчанию [0.05,0.5,0.95].', '1'),
    }
    for owner, prefix in (("operation:assess", "configuration"), ("ScenarioSnapshot", "config.robustness.configuration"),
                          ("EnsembleResult", "configuration")):
        rows += section(owner, prefix, layer='результаты L2–L4 для L1', guide='L2_scheduler/README.md', fields=common)
        rows += section(owner, prefix, scenarios=('spacecraft', 'svlbi'), layer='результаты L2–L4 для L1', guide='L2_scheduler/README.md', fields={
            'cases.*.event.at_s': ('Момент события от эпохи; нужен фактический отсчёт L3 точно в это время. Начатые действия фиксируются целиком.', 's'),
            'cases.*.event.failures': ('Непустой список именованных отказов из FAILURES.md; все новые воздействия не раньше at_s. Мощности после отключения задаются явно.', None),
        })
    rows += section('operation:recover_schedule', '', layer='L2/L3', guide='L2_scheduler/README.md', fields={
        'event': ('Событие по контракту выбранного recovery_model. Для КА: at_s и failures.', None),
        'window_s': common['cases.*.window_s'], 'goal_ids': common['cases.*.goal_ids'],
    })
    return rows
