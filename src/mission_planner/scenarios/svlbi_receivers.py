"""Explicit receiver/recording mode contracts shared by L1 and schedule checks."""

from copy import deepcopy
import math

from mission_planner.errors import PlannerError
from mission_planner.domain import Violation


def receiver_mode(scenario, name):
    """No recording rate or power is inferred from a band label or RF width."""
    modes = scenario.config.get('receiver_modes')
    if not isinstance(name, str) or not name or not isinstance(modes, dict) or name not in modes:
        raise PlannerError('RECEIVER_MODE_INVALID', 'Неизвестный режим приёмников', mode=name)
    return physical_mode(scenario, name, modes[name])


def physical_mode(scenario, name, configuration_mode):
    """Validate explicit science or calibrator recording/power against the same hardware."""
    from mission_planner.physics.instrumentation.instrument_bands import validate_receiver_bands
    from mission_planner.plugins.twin.spacecraft.spacecraft_resources import FormatterComponentPowerModel, recording_rates
    configuration = scenario.config
    try:
        mode = deepcopy(configuration_mode)
        required = {'bands', 'recording_streams', 'additional_power_w', 'service_power_w',
                    'service_duration_s', 'provenance'}
        if not isinstance(mode, dict) or not required <= set(mode) or set(mode) - required - {'label'}:
            raise ValueError('mode fields')
        bands = mode['bands']
        receivers = validate_receiver_bands(configuration['receiver_bands'])
        if (not isinstance(bands, list) or not bands or any(not isinstance(b, str) for b in bands) or
                len(set(bands)) != len(bands) or not set(bands) <= set(receivers)):
            raise ValueError('receiver groups')
        if (any(type(mode[key]) not in (int, float) or not math.isfinite(mode[key]) or mode[key] < 0
                for key in ('additional_power_w', 'service_power_w')) or
                type(mode['service_duration_s']) not in (int, float) or
                not math.isfinite(mode['service_duration_s']) or mode['service_duration_s'] < 1 or
                not isinstance(mode['provenance'], dict) or not mode['provenance']):
            raise ValueError('power/service/provenance')
        resources = configuration['resources']
        groups = len(resources['storage']['capacity_bytes'])
        streams = mode['recording_streams']
        if not isinstance(streams, list):
            raise ValueError('recording_streams')
        if not streams and scenario.profile.observation == 'visibility':
            raise ValueError('visibility requires explicitly recorded streams')
        seen = set()
        for stream in streams:
            if not isinstance(stream, dict) or stream.get('band') not in bands:
                raise ValueError('explicit stream band')
            band = stream['band']
            mapping = resources['storage']['mapping'][band]
            if (not isinstance(mapping, list) or not mapping or
                    any(type(i) is not int or not 0 <= i < groups for i in mapping)):
                raise ValueError('storage mapping')
            rates = recording_rates([stream], groups, parameter_registry=configuration.get('parameter_registry'))
            if any(rate > 0 and index not in mapping for index, rate in enumerate(rates)):
                raise ValueError('stream routing contradicts storage mapping')
            seen.add(band)
        if streams and seen != set(bands):
            raise ValueError('some selected bands have no declared stream')
        FormatterComponentPowerModel(resources['formatter']).power(bands)
    except (KeyError, TypeError, ValueError, OverflowError) as error:
        if isinstance(error, PlannerError):
            raise
        raise PlannerError('RECEIVER_MODE_INVALID', 'Нужен полный физический режим приёмников',
                           mode=name, reason=str(error)) from error
    return mode


def mode_violations(schedule):
    """A mode label must describe actual power, service duration and recording."""
    if schedule.scenario.scenario != 'svlbi':
        return []
    errors = []
    for action in schedule.actions:
        name = action.parameters.get('receiver_mode')
        if name is None or action.kind not in {'science_scan', 'calibration_scan', 'service_scan'}:
            continue
        try:
            mode = receiver_mode(schedule.scenario, name)
            if action.kind == 'service_scan':
                expected = {'additional_power_w': mode['service_power_w']}
                if action.duration_s != mode['service_duration_s']:
                    raise PlannerError('RECEIVER_MODE_MISMATCH', 'Длительность обслуживания не соответствует режиму')
            else:
                expected = {key: mode[key] for key in ('bands', 'recording_streams', 'additional_power_w')}
                if action.kind == 'calibration_scan' and schedule.scenario.config.get('svlbi_calibration'):
                    from mission_planner.scenarios.svlbi_calibration import receiver_contract
                    contract = receiver_contract(schedule.scenario.config['svlbi_calibration'].get(
                        'contracts', {}).get(action.target_id), name)
                    if contract is None:
                        raise PlannerError('RECEIVER_MODE_MISMATCH', 'Нет режима выбранного калибратора')
                    expected = {key: contract[key] for key in expected}
                physical_mode(schedule.scenario, name, {**mode, **expected})
            if any(action.parameters.get(key) != value for key, value in expected.items()):
                raise PlannerError('RECEIVER_MODE_MISMATCH', 'Физические параметры действия не соответствуют режиму')
        except PlannerError as error:
            errors.append(Violation(name='receiver-mode-' + action.name, code=error.code, message=str(error),
                                    activity_ids=[action.name], observed={'receiver_mode': name}))
    return errors


