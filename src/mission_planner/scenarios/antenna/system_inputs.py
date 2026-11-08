"""Привязка антенных состояний и каталожных целей к общему составу."""
from copy import deepcopy

from mission_planner.errors import PlannerError
from mission_planner.physics.astrometry.geometry import source_coordinates


def describe_antenna_input(intent):
    """Выдать станции как владельцев состояния, источники — как общие данные.

    Антенна является единым геометрическим наблюдательным прибором.
    Отдельные приёмники и радиолинии из неё не выводятся. Описатель
    не подтверждает параметры приводов или научную пригодность входа.
    """
    scene = intent.scenario
    objects = []
    try:
        for station in scene.config['stations']:
            identity = station['station_id']
            objects.append({'id': 'station:' + identity, 'title': station.get('name') or identity,
                'roles': ['carrier', 'instrument'], 'stateful': True, 'identity': {'ecef_m': deepcopy(station['ecef_m'])}})
        for source in scene.config['sources']:
            ra, dec = source_coordinates(source)
            identity = source['source_id']
            objects.append({'id': 'source:' + identity, 'title': source.get('name') or identity,
                'roles': ['target'], 'stateful': False, 'identity': {'frame': 'ICRF', 'ra_rad': ra, 'dec_rad': dec}})
    except PlannerError:
        raise
    except (KeyError, TypeError, ValueError) as error:
        raise PlannerError('SYSTEM_INPUT_UNSUPPORTED', 'Нужны явно заданные станции и источники антенного входа') from error
    return {'clock': {'epoch_utc': scene.epoch_utc, 'horizon_s': scene.horizon_s}, 'objects': objects}
