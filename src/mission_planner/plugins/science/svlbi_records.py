"""L4 КРСДБ §21: публичная запись наблюдения, SI/UTC и схема полей.

Общий SyntheticDataset хранит записи; предметная семантика остаётся здесь.
Geometry-only не выдаёт нулевую visibility или sigma вместо отсутствующей науки.
"""

from astropy.time import TimeDelta
from functools import lru_cache
from importlib.resources import files
import json

from jsonschema import Draft202012Validator
from mission_planner.errors import PlannerError

from mission_planner.physics.astrometry.time import utc_time


RECORD_SCHEMA = 'svlbi-observation-1.0'
RECORD_UNITS = {'delay_s': 's', 'u_lambda': '1', 'v_lambda': '1', 'w_lambda': '1',
                'visibility_real': 'Jy', 'visibility_imag': 'Jy', 'sigma_visibility': 'Jy',
                'frequency_hz': 'Hz', 'time_s': 's', 'start_s': 's', 'end_s': 's',
                'spacecraft_state.position_m': 'm', 'spacecraft_state.velocity_m_s': 'm/s'}


@lru_cache(maxsize=1)
def record_validator():
    """Схема поставляется с плагином, чтение не обращается к сети."""
    schema = json.loads(files('mission_planner.plugins.science').joinpath('schemas', RECORD_SCHEMA + '.json').read_text())
    return Draft202012Validator(schema)


def validate_observation_record(record):
    """Проверить импортируемую запись; null разрешён только для geometry-only."""
    try:
        json.dumps(record, allow_nan=False)
        error = next(record_validator().iter_errors(record), None)
        if error is not None:
            raise ValueError(error.message)
        utc_time(record['time_utc'])
        if not record['start_s'] <= record['time_s'] <= record['end_s'] or record['start_s'] >= record['end_s']:
            raise ValueError('time interval')
    except (TypeError, ValueError, KeyError) as error:
        raise PlannerError('SVLBI_OBSERVATION_INVALID', 'Неверная запись svlbi-observation-1.0', reason=str(error)) from error
    return record


def geometry_record(*, scenario, action, station, band, begin, end, frequency, uvw, orbit, calibration, level):
    """Состояние геометрии на середине интервала: GCRF положение/скорость из L3.

    Указанный frame относится к декартовым состояниям SOAP/OEM, а uvw — к
    касательному реперу источника в длинах волн. Угловая ориентация сюда не
    достраивается; полное состояние L3 сохраняется в исходном TwinRunResult.
    """
    middle = (begin + end) / 2
    stamp = (utc_time(scenario.epoch_utc) + TimeDelta(middle, format='sec')).utc.isot + 'Z'
    return {'schema_version': RECORD_SCHEMA, 'level': level, 'scan_id': action.name,
            'target_id': action.target_id, 'ground_station_id': station['station_id'], 'band': band,
            'time_utc': stamp, 'time_s': middle, 'start_s': begin, 'end_s': end,
            'spacecraft_state': {'frame': 'GCRF', 'position_m': orbit(middle).tolist(),
                'velocity_m_s': orbit(middle, 1).tolist(), 'scope': 'translational',
                'source': 'L3_position_velocity_Hermite'},
            'u_lambda': float(uvw[0]), 'v_lambda': float(uvw[1]), 'w_lambda': float(uvw[2]),
            'frequency_hz': frequency, 'visibility_real': None, 'visibility_imag': None,
            'sigma_visibility': None, 'usable': True,
            'service_goal_id': action.parameters['service_goal_id'],
            'calibration_goal_id': calibration.goal_id if calibration else None,
            'calibration_status': 'executed_same_station' if calibration else 'not_due_partial_triplet'}
