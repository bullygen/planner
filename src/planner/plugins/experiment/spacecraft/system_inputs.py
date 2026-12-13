"""Привязка одного состояния SOAP к физическому аппарату общей системы."""
from copy import deepcopy

from planner.errors import PlannerError
from planner.physics.astrometry.geometry import source_coordinates


def describe_spacecraft_input(intent):
    """Описать аппарат и неподвижные каталожные цели, не создавая наземный двойник.

    Ground links внутри входа КА не означают независимого состояния привода
    наземной антенны. Приборы/передатчики требуют собственных явных связок.
    """
    scene = intent.scenario
    from planner.plugins.experiment.spacecraft.system_program import instrument_definitions
    from planner.plugins.experiment.spacecraft.system_transfers import transmitter_definitions
    from planner.plugins.twin.spacecraft.telemetry.state_conditions import spacecraft_state_sources
    try:
        native = scene.config['soap_payload']['spacecraft']
        if not isinstance(native, dict) or not native:
            raise ValueError('spacecraft')
        objects = [{'id': 'spacecraft', 'title': 'Аппарат', 'roles': ['carrier'], 'stateful': True,
                    'identity': deepcopy(native), 'state_sources': spacecraft_state_sources(scene)}]
        if scene.scenario == 'svlbi' and 'svlbi_receivers' in scene.config:
            from .array_program import array_objects
            objects.extend(array_objects(intent))
        for name, instrument in instrument_definitions(intent).items():
            objects.append({'id': 'instrument:' + name, 'title': instrument['title'],
                'roles': ['instrument'], 'stateful': False, 'state_owner_id': 'spacecraft',
                'identity': instrument})
        for name, transmitter in transmitter_definitions(intent).items():
            objects.append({'id': 'transmitter:' + name, 'title': transmitter['title'],
                'roles': ['transmitter'], 'stateful': False, 'state_owner_id': 'spacecraft',
                'identity': transmitter})
        for source in scene.config.get('sources', []):
            ra, dec = source_coordinates(source)
            identity = source['source_id']
            objects.append({'id': 'source:' + identity, 'title': source.get('name') or identity,
                'roles': ['target'], 'stateful': False, 'identity': {'frame': 'ICRF', 'ra_rad': ra, 'dec_rad': dec}})
    except PlannerError:
        raise
    except (KeyError, TypeError, ValueError) as error:
        raise PlannerError('SYSTEM_INPUT_UNSUPPORTED', 'Нужны явный вход SOAP и корректные каталожные цели') from error
    return {'clock': {'epoch_utc': scene.epoch_utc, 'horizon_s': scene.horizon_s}, 'objects': objects}
