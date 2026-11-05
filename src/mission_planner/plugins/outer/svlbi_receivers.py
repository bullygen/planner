"""L1 КРСДБ: select explicitly described receiver/recording modes for a batch."""

from copy import deepcopy

from mission_planner.errors import PlannerError
from mission_planner.scenarios.svlbi_receivers import receiver_mode, physical_mode, mode_violations
from mission_planner.plugins.outer.svlbi_decisions import batch_members, require_unprotected

KIND = 'svlbi_receiver_mode'


def _set_mode(scenario, members, name, mode):
    from mission_planner.scenarios.spacecraft.spacecraft_downlink import apply_recording_bus
    for goal in members:
        if goal.kind not in {'science_scan', 'calibration_scan', 'service_scan'}:
            continue
        goal.parameters['receiver_mode'] = name
        if goal.kind == 'service_scan':
            goal.duration_s = mode['service_duration_s']
            goal.parameters['additional_power_w'] = mode['service_power_w']
            continue
        goal.parameters.update(bands=deepcopy(mode['bands']), recording_streams=deepcopy(mode['recording_streams']),
                               additional_power_w=mode['additional_power_w'])
        if goal.parameters.get('calibration_request'):
            goal.parameters['calibration_request']['bands'] = list(mode['bands'])
        bus = goal.parameters.get('recording_bus_resource')
        if bus is not None:
            # Explicit no-recording mode releases only its recording demand.
            goal.parameters.setdefault('resource_demands', {}).pop(bus, None)
            if mode['recording_streams']:
                apply_recording_bus(goal, bus, parameter_registry=scenario.config.get('parameter_registry'))
            else:
                goal.resources = [key for key in goal.resources if key != bus]


class SvlbiReceiverMode:
    """Mode ID is categorical; all selected science/calibration/service goals agree."""

    IMPLEMENTATION_FILES = {'batch': 'svlbi_decisions.py',
        'modes': '../../scenarios/svlbi_receivers.py',
        'receiver_model': '../../physics/instrumentation/instrument_bands.py',
        'recording': '../twin/spacecraft/spacecraft_resources.py',
        'bus': '../../scenarios/spacecraft/spacecraft_downlink.py',
        'calibration': '../../scenarios/svlbi_calibration.py'}

    def validate(self, intent, variables):
        seen = set()
        for spec in variables:
            if spec['kind'] != KIND:
                continue
            members, _ = batch_members(intent, spec)
            require_unprotected(intent, members)
            choices, bounds = spec.get('choices'), spec.get('bounds')
            if (spec.get('type') != 'int' or not isinstance(choices, list) or len(choices) < 2 or
                    any(not isinstance(name, str) or not name for name in choices) or len(set(choices)) != len(choices) or
                    not isinstance(bounds, list) or len(bounds) != 2 or any(type(v) is not int for v in bounds) or
                    not 0 <= bounds[0] < bounds[1] < len(choices) or spec['goal_id'] in seen):
                raise PlannerError('DECISION_INVALID', 'Режим требует уникальные choices, type=int и целые bounds индексов')
            seen.add(spec['goal_id'])
            service_ids = {g.name for g in members if g.kind == 'service_scan'}
            if any(v['kind'] == 'duration' and v.get('goal_id') in service_ids for v in variables):
                raise PlannerError('DECISION_INVALID', 'Режим и отдельная duration не могут независимо менять service')
            for name in choices[bounds[0]:bounds[1] + 1]:
                mode = receiver_mode(intent.scenario, name)
                trial = intent.clone()
                trial_members, _ = batch_members(trial, spec)
                _set_mode(trial.scenario, trial_members, name, mode)
                for goal in trial_members:
                    if goal.kind == 'calibration_scan' and goal.parameters.get('calibration_request'):
                        from mission_planner.scenarios.svlbi_calibration import calibration_options
                        candidates, _ = calibration_options(trial.scenario, trial.goals, goal)
                        if not candidates:
                            raise PlannerError('RECEIVER_MODE_INVALID', 'Для режима нет явного контракта калибратора', mode=name)
                        for candidate in candidates:
                            parameters = candidate['goal'].parameters
                            physical_mode(trial.scenario, name, {**mode, **{key: parameters[key] for key in
                                ('bands', 'recording_streams', 'additional_power_w')}})
                if intent.scenario.profile.observation in {'visibility', 'uv_geometry'}:
                    from mission_planner.plugins.science.svlbi import validate_spectral_configuration
                    validate_spectral_configuration(intent.scenario.config,
                        geometry_only=intent.scenario.profile.observation == 'uv_geometry')
                    science = intent.scenario.config.get('science', {})
                    if not set(mode['bands']) <= set(science.get('bands', {})):
                        raise PlannerError('RECEIVER_MODE_INVALID', 'У выбранных полос нет научной конфигурации', mode=name)

    def apply(self, intent, spec, value):
        self.validate(intent, [spec])
        if type(value) is not int or not spec['bounds'][0] <= value <= spec['bounds'][1]:
            raise PlannerError('DECISION_INVALID', 'Индекс режима вне bounds')
        name = spec['choices'][value]
        members, _ = batch_members(intent, spec)
        _set_mode(intent.scenario, members, name, receiver_mode(intent.scenario, name))
        intent.decisions.setdefault('svlbi_receiver_modes', {})[spec['goal_id']] = name

    def activity(self, intent, spec):
        return {'status': 'ACTIVE'}

    def repaired(self, spec, evaluation, requested):
        if mode_violations(evaluation.schedule):
            raise PlannerError('REPAIRED_DECISION_MISSING', 'L2 изменил физические параметры режима')
        members, _ = batch_members(evaluation.schedule, spec)
        names = {g.name for g in members if g.kind in {'science_scan', 'calibration_scan', 'service_scan'}}
        selected = [a for a in evaluation.schedule.actions if a.goal_id in names]
        values = {a.parameters.get('receiver_mode') for a in selected}
        if ({a.goal_id for a in selected} != names or len(selected) != len(names) or
                len(values) != 1 or next(iter(values)) not in spec['choices']):
            raise PlannerError('REPAIRED_DECISION_MISSING', 'L2 не сохранил согласованный режим batch')
        index = spec['choices'].index(next(iter(values)))
        if not spec['bounds'][0] <= index <= spec['bounds'][1]:
            raise PlannerError('REPAIRED_DECISION_MISSING', 'L2 выбрал режим вне bounds')
        return index
