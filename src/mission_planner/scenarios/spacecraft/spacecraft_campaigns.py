"""Spacecraft: календарные входы Mission → Year → Campaign → Window.

Дробление по времени ограничивает размер локальной GDS-задачи. Доступность
неба или научная ценность из календаря не выводятся; их задают цели и L3.
"""

import math

from mission_planner.errors import PlannerError


def campaign_windows(campaigns, *, fixed_sessions=(), max_window_s=86400., quantum_s=60.):
    """Разбить явные кампании, вычесть полные внешние сеансы и привязать к сетке.

campaign: campaign_id, mission_year, start_s, end_s, allowed_modes; quantum_s
можно задать отдельно в каждой кампании. Секунды остаются абсолютными.
"""
    if not 0 < quantum_s <= max_window_s < math.inf:
        raise PlannerError("MISSION_CALENDAR_INVALID", "Нужны положительные конечные шаг и максимальная длина окна")
    windows = []
    for campaign in campaigns:
        q = campaign.get("quantum_s", quantum_s)
        if not 0 < q <= max_window_s or not 0 <= campaign["start_s"] < campaign["end_s"] < math.inf:
            raise PlannerError("MISSION_CALENDAR_INVALID", "Неверные границы или шаг кампании")
        fragments = [(campaign["start_s"], campaign["end_s"])]
        for session in fixed_sessions:
            updated = []
            for a, b in fragments:
                left, right = session["start_s"], session["end_s"]
                if b <= left or right <= a:
                    updated.append((a, b))
                else:
                    if a < left:
                        updated.append((a, left))
                    if right < b:
                        updated.append((right, b))
            fragments = updated
        counter = 0
        step = math.floor(max_window_s / q) * q
        for a, b in fragments:
            cursor, stop = math.ceil(a / q) * q, math.floor(b / q) * q
            while cursor < stop:
                end = min(stop, cursor + step)
                windows.append({"window_id": f"{campaign['mission_year']}:{campaign['campaign_id']}:{counter:04}",
                    "mission_year": campaign["mission_year"], "campaign_id": campaign["campaign_id"],
                    "start_s": float(cursor), "end_s": float(end), "quantum_s": float(q),
                    "allowed_modes": list(campaign["allowed_modes"])})
                counter += 1; cursor = end
    return sorted(windows, key=lambda w: w["start_s"])
