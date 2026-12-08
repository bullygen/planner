"""Reusable domain actions and input contracts."""

import math
import erfa
import numpy as np
from planner.domain import Goals
from planner.errors import PlannerError
from planner.physics.astrometry.geometry import unit_direction
def generate_catalogue(*, count, seed=42, exclusion_radius_deg=0., too_fraction=0.,
                       modes=None, duration_ranges_s=None):
    """Sample sky directions; programs and exposure ranges are supplied by the user."""
    if isinstance(count, bool) or not isinstance(count, int) or count < 1 or not 0 <= exclusion_radius_deg < 90 or not 0 <= too_fraction <= 1:
        raise PlannerError("CATALOGUE_CONFIG", "Нужны положительное число целей и допустимые угол/доля")
    modes = ['point'] * count if modes is None else list(modes)
    ranges = {} if duration_ranges_s is None else duration_ranges_s
    if (len(modes) != count or any(not isinstance(mode, str) or not mode for mode in modes)
            or not isinstance(ranges, dict)):
        raise PlannerError('CATALOGUE_CONFIG', 'Режимы задаются по источникам, диапазоны — по именам режимов')
    for interval in ranges.values():
        if (not isinstance(interval, (list, tuple)) or len(interval) != 2
                or any(type(value) not in (int, float) or not math.isfinite(value) for value in interval)
                or not 0 < interval[0] <= interval[1]):
            raise PlannerError('CATALOGUE_CONFIG', 'Диапазон экспозиции задаётся двумя положительными секундами')
    rng = np.random.default_rng(seed)
    obliquity = float(erfa.obl06(2451545., 0.))
    north_ecliptic = np.array([0., -math.sin(obliquity), math.cos(obliquity)])
    accepted = []
    while len(accepted) < count:
        ra = rng.uniform(0, 2 * math.pi)
        dec = math.asin(rng.uniform(-1., 1.))
        vector = unit_direction(ra, dec)
        if abs(vector @ north_ecliptic) <= math.cos(math.radians(exclusion_radius_deg)):
            accepted.append((ra, dec))
    transient = set(rng.choice(count, size=math.ceil(too_fraction * count), replace=False).tolist())
    rows = []
    for index, (ra, dec) in enumerate(accepted):
        duration_range = ranges.get(modes[index])
        rows.append({"source_id": f"synthetic-target-{index:04}", "ra_rad": float(ra), "dec_rad": float(dec),
                     "frame": "ICRF", "mode": modes[index], "duration_range_s": duration_range,
                     "low_priority_too": index in transient, "enabled": True,
                     "scientific_value": 1., "priority": 1., "urgency": 0.,
                     "provenance": {"synthetic": True, "seed": seed, "distribution": "uniform_solid_angle_rejection",
                                    "exclusion_radius_deg": exclusion_radius_deg, "ecliptic": "mean_J2000"}})
    return rows
def goals_from_catalogue(catalogue, horizon_s, *, contracts, orientation, time_quantum_s=60., seed=42, optional=True,
                         source_ids=None):
    """Компилировать выбранные источники с явными контрактами прибора/ориентации.

contracts содержит запись для каждого source_id; required_exposure_s либо задан
в ней, либо воспроизводимо выбран в диапазоне режима на сетке планирования.
Survey candidates передаются в spacecraft_mission.spectral_survey_intent.
source_ids выбирает подмножество, сохраняя происхождение полного DataProduct.
"""
    from planner.plugins.scheduler.spacecraft.spacecraft_mission import observation_goal

    from planner.domain import DataProduct
    if isinstance(catalogue, DataProduct):
        from planner.plugins.science.spacecraft.spacecraft_catalogue import catalogue_rows
        catalogue = catalogue_rows(catalogue)
    if source_ids is not None:
        catalogue = list(catalogue)
        if (not isinstance(source_ids, list) or not source_ids
                or any(not isinstance(value, str) or not value for value in source_ids)
                or len(set(source_ids)) != len(source_ids)
                or not set(source_ids) <= {row['source_id'] for row in catalogue}):
            raise PlannerError('CATALOGUE_SELECTION_INVALID', 'Нужны различные ID существующих источников')
        selected = set(source_ids)
        catalogue = [row for row in catalogue if row['source_id'] in selected]
    rng = np.random.default_rng(seed)
    goals = Goals(name="spacecraft-goals")
    for source in catalogue:
        if not source.get("enabled", True):
            continue
        contract = contracts.get(source["source_id"])
        if contract is None:
            raise PlannerError("OBSERVATION_CONTRACT_MISSING", "Нет контракта выбранного источника", source_id=source["source_id"])
        duration = contract.get("required_exposure_s", source.get("required_exposure_s"))
        if duration is None:
            if not math.isfinite(time_quantum_s) or time_quantum_s <= 0:
                raise PlannerError("TIME_INVALID", "Шаг планирования положителен")
            if source.get('duration_range_s') is None:
                raise PlannerError('OBSERVATION_CONTRACT_MISSING', 'Задайте required_exposure_s либо диапазон экспозиции', source_id=source['source_id'])
            low, high = source["duration_range_s"]
            low, high = math.ceil(low / time_quantum_s), math.floor(high / time_quantum_s)
            if low > high:
                raise PlannerError("TIME_INVALID", "Диапазон экспозиции не содержит отсчётов сетки")
            duration = float(rng.integers(low, high + 1) * time_quantum_s)
        if not math.isfinite(horizon_s) or not 0 < duration <= horizon_s:
            raise PlannerError("OBSERVATION_INTERVAL_INVALID", "Экспозиция должна помещаться в горизонт")
        goals.add(observation_goal(source, duration_s=duration, contract=contract, orientation=orientation,
                    windows=[],
                    time_quantum_s=time_quantum_s, optional=optional))
    return goals
