"""Reusable domain actions and input contracts."""

import math
from copy import deepcopy

import erfa
import numpy as np
from jsonschema import Draft202012Validator

from planner.domain import DataProduct, Goals
from planner.errors import PlannerError
from planner.physics.astrometry.geometry import unit_direction
from planner.ports.schema import finite_number


FORMAT = 'spacecraft-synthetic-catalogue-1.0'


def schema(*, stored=False):
    """Структура экспортируемого документа; физические проверки независимы от неё."""
    number = {'type': 'number'}
    source = {'type': 'object', 'required': ['id', 'ra_rad', 'dec_rad', 'frame', 'program',
        'required_exposure_s', 'priority', 'is_too', 'scientific_value', 'urgency', 'enabled', 'provenance', 'duration_range_s'],
        'properties': {'id': {'type': 'string', 'minLength': 1}, 'ra_rad': number, 'dec_rad': number,
            'frame': {'const': 'ICRF'}, 'program': {'type': 'string', 'minLength': 1},
            'required_exposure_s': {'type': ['number', 'null']}, 'priority': number, 'is_too': {'type': 'boolean'},
            'scientific_value': number, 'urgency': number, 'enabled': {'type': 'boolean'},
            'provenance': {'type': 'object'}, 'duration_range_s': {'type': ['array', 'null']}},
        'additionalProperties': False}
    result = {'type': 'object', 'required': ['schema_version', 'seed', 'configuration', 'sources', 'survey_blocks', 'calibration_catalogue_ref'],
        'properties': {'schema_version': {'const': FORMAT}, 'seed': {'type': 'integer'},
            'configuration': {'type': 'object', 'required': ['schema_version', 'seed', 'n_sources', 'ecliptic_pole_exclusion_deg', 'too_fraction', 'time_quantum_s'],
                'properties': {'schema_version': {'const': 'spacecraft-catalogue-1.0'}, 'seed': {'type': 'integer'},
                    'n_sources': {'type': 'integer', 'minimum': 1}, 'ecliptic_pole_exclusion_deg': number,
                    'too_fraction': number, 'time_quantum_s': number, 'modes': {'type': ['array', 'null']}, 'duration_ranges_s': {'type': ['object', 'null']}}, 'additionalProperties': False},
            'sources': {'type': 'array', 'items': source}, 'survey_blocks': {'type': 'array', 'items': {'type': 'object'}},
            'calibration_catalogue_ref': {'type': ['string', 'null']}}, 'additionalProperties': False}
    if stored:
        result['required'].append('content_fields')
        result['properties'].update(content_fields={'const': ['sources', 'survey_blocks']}, payload_refs={'type': 'object'})
    return result


def require_catalogue(product):
    """Проверять штатный формат заново, даже если пользователь изменил data_schema."""
    if not isinstance(product, DataProduct) or product.format_id != FORMAT:
        raise PlannerError('DATA_FORMAT_MISMATCH', 'Нужен синтетический каталог Single Dish', expected=FORMAT)
    data = product.data
    valid = Draft202012Validator(schema(stored=True)).is_valid(data)
    if valid:
        configuration, rows = data['configuration'], data['sources']
        quantum = configuration['time_quantum_s']
        valid = (math.isfinite(quantum) and quantum > 0 and data['seed'] == configuration['seed']
                 and configuration['n_sources'] == len(rows) and len({row['id'] for row in rows}) == len(rows)
                 and 0 <= configuration['ecliptic_pole_exclusion_deg'] < 90 and 0 <= configuration['too_fraction'] <= 1
                 and sum(row['is_too'] for row in rows) >= math.ceil(configuration['too_fraction'] * len(rows)))
        for row in rows:
            duration = row['required_exposure_s']
            valid = valid and (0 <= row['ra_rad'] < 2 * math.pi and -math.pi/2 <= row['dec_rad'] <= math.pi/2
                and all(0 <= row[key] < math.inf for key in ('priority', 'scientific_value', 'urgency')))
            if duration is not None:
                valid = valid and math.isfinite(duration) and duration > 0
                if valid:
                    valid = math.isclose(duration / quantum, round(duration / quantum), abs_tol=1e-8, rel_tol=0)
    if not valid:
        raise PlannerError('DATA_CONTENT_INVALID', 'Нарушен контракт каталога Single Dish', format_id=FORMAT)
    return product


def generate_science_catalogue(*, count, name='science-catalogue', seed=42,
                               exclusion_radius_deg=0., too_fraction=0., time_quantum_s=1., modes=None, duration_ranges_s=None,
                               calibration_catalogue_ref=None):
    """Собрать документ §31; параметры §2 и длительности сохраняются вместе с ним."""
    if (type(seed) is not int or seed < 0 or isinstance(time_quantum_s, bool)
            or not isinstance(time_quantum_s, (int, float)) or not 0 < time_quantum_s < math.inf):
        raise PlannerError('CATALOGUE_CONFIG', 'Нужны целый неотрицательный seed и положительный шаг времени')
    if calibration_catalogue_ref is not None and (not isinstance(calibration_catalogue_ref, str) or not calibration_catalogue_ref):
        raise PlannerError('CATALOGUE_CONFIG', 'Ссылка каталога — непустое имя объекта либо null')
    rows = generate_catalogue(count=count, seed=seed, exclusion_radius_deg=exclusion_radius_deg, too_fraction=too_fraction, modes=modes, duration_ranges_s=duration_ranges_s)
    # Отдельный воспроизводимый поток для длительностей, без связи с порядком целей L2.
    rng = np.random.default_rng(np.random.SeedSequence(seed).spawn(1)[0])
    sources = []
    for row in rows:
        row = deepcopy(row)
        duration_range = row['duration_range_s']
        duration = None
        if duration_range is not None:
            low, high = math.ceil(duration_range[0]/time_quantum_s), math.floor(duration_range[1]/time_quantum_s)
            if low > high:
                raise PlannerError('CATALOGUE_CONFIG', 'Диапазон экспозиции не содержит точек заданной сетки')
            duration = float(rng.integers(low, high+1) * time_quantum_s)
        row.update(id=row.pop('source_id'), program=row.pop('mode'), is_too=row.pop('low_priority_too'), required_exposure_s=duration)
        sources.append(row)
    configuration = {'schema_version': 'spacecraft-catalogue-1.0', 'seed': seed, 'n_sources': count,
        'ecliptic_pole_exclusion_deg': exclusion_radius_deg, 'too_fraction': too_fraction, 'time_quantum_s': time_quantum_s, 'modes': modes, 'duration_ranges_s': duration_ranges_s}
    data = {'schema_version': FORMAT, 'seed': seed, 'configuration': configuration,
        'sources': sources, 'survey_blocks': [], 'calibration_catalogue_ref': calibration_catalogue_ref,
        'content_fields': ['sources', 'survey_blocks']}
    return require_catalogue(DataProduct(name=name, format_id=FORMAT, data=data, data_schema=schema(stored=True),
        provenance={'synthetic': True, 'generator': 'spacecraft-single-dish', 'seed': seed}))


def project_catalogue(product):
    """Перевести сохранённые записи в существующий контракт фабрики ObservationGoal."""
    from planner.plugins.science.spacecraft.catalogue_inputs.identity import KEY, catalogue_identity, row_identity
    rows = deepcopy(require_catalogue(product).data['sources'])
    identity = catalogue_identity(product)
    for row in rows:
        row.update(source_id=row.pop('id'), mode=row.pop('program'), low_priority_too=row.pop('is_too'))
        row['provenance'][KEY] = dict(identity, source_id=row['source_id'], source_sha256=row_identity(row))
    return rows, identity['reference']


def catalogue_rows(product):
    return project_catalogue(product)[0]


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
                or any(not finite_number(value) for value in interval)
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
    from planner.plugins.experiment.spacecraft.observation_goal import observation_goal

    if isinstance(catalogue, DataProduct):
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
