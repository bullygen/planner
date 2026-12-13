"""Привязка антенных состояний и каталожных целей к общему составу."""
from copy import deepcopy

from planner.errors import PlannerError
from planner.physics.astrometry.geometry import source_coordinates


def describe_antenna_input(intent):
    """Выдать станции как владельцев состояния, источники — как общие данные.

    В новом явном составе приборы используют состояние носителя. Для прежних
    входов без system_instruments сохранена объединённая роль станции.
    Описатель не подтверждает параметры приводов или научную пригодность входа.
    """
    scene = intent.scenario
    from planner.plugins.experiment.antenna.system_transfers import receiver_configuration
    from planner.plugins.twin.antenna.tracking.state_conditions import antenna_state_sources
    objects = []
    try:
        from planner.plugins.experiment.antenna.instruments import instrument_definitions
        instruments = instrument_definitions(intent)
        explicit = 'system_instruments' in scene.config
        for station in scene.config['stations']:
            identity = station['station_id']
            receiver = receiver_configuration(station)
            objects.append({'id': 'station:' + identity, 'title': station.get('name') or identity,
                'roles': ['carrier', *([] if explicit else ['instrument']), *(['receiver'] if receiver is not None else [])], 'stateful': True,
                'state_sources': antenna_state_sources(identity),
                'identity': {'ecef_m': deepcopy(station['ecef_m']), **({'receiver': receiver} if receiver is not None else {})}})
        for name, instrument in instruments.items():
            objects.append({'id': 'instrument:' + name, 'title': instrument['title'], 'roles': ['instrument'],
                'stateful': False, 'state_owner_id': 'station:' + instrument['carrier_id'], 'identity': instrument})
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
