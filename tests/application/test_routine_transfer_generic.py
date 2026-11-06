"""Новый прибор использует общий перенос без записи его имени/параметров в domain."""

from mission_planner.app.routines import RoutineRegistry
from mission_planner.domain import EngineProfile, ExperimentIntent, Goals, ObservationGoal, RoutineDefinition, ScenarioSnapshot, TimeWindow
from mission_planner.domain.routines import validate_routine_bindings


class DetectorRoutine:
    ID, VERSION, SCENARIOS = 'detector_fixture', '1', ('laboratory.detector',)

    def compile(self, definition, parameters, scenario, *, engines, name, target_id, windows, priority, optional, constraints):
        assert scenario.profile.twin == 'detector-twin'
        return ObservationGoal(name=name, kind='measure', target_id=target_id, duration_s=parameters['duration_s'],
            parameters={'gain': parameters['gain']}, resources=['sensor'], windows=windows, priority=priority, optional=optional)

    def recompile_bound(self, definition, goal, scenario, *, engines):
        assert scenario.profile.twin == 'detector-twin' and goal.parameters['gain'] > 0
        return goal.clone()


def test_new_compiler_can_transfer_without_builtin_routines_or_new_msb_types():
    registry = RoutineRegistry()
    registry.register(DetectorRoutine())
    scene = ScenarioSnapshot(name='detector', scenario='laboratory.detector', epoch_utc='2026-01-01T00:00:00Z',
        horizon_s=3., time_quantum_s=1., profile=EngineProfile(name='detector', twin='detector-twin', observation='detector-data'))
    intent = ExperimentIntent(name='input', scenario=scene, goals=Goals(name='goals'))
    schema = {'$schema': 'https://json-schema.org/draft/2020-12/schema', 'type': 'object',
              'properties': {'duration_s': {'type': 'number'}, 'gain': {'type': 'number', 'exclusiveMinimum': 0}},
              'required': ['duration_s', 'gain'], 'additionalProperties': False}
    definition = RoutineDefinition(name='expose', kind='measure', compiler_id='detector_fixture',
        scenarios=['laboratory.detector'], parameters_schema=schema, nominal_duration_model='explicit',
        resource_effect_model='detector-charge', state_effect_model='detector-gain', simulator_action='expose')
    created = registry.instantiate(definition, intent, name='observation', target_id='sample',
        parameters={'duration_s': 1., 'gain': 2.}, windows=[TimeWindow(name='w', start_s=0., end_s=3.).to_dict()],
        priority=1., optional=False, constraints={}, engines=None)
    host = created.clone()
    host.scenario.scenario = 'laboratory.composite'
    host.scenario.profile.observation = 'multiple-detectors'
    original = created.goals.get('observation')
    transferred = registry.rebind(original, definition, source_scenario=created.scenario,
        target_scenario=host.scenario, execution_scenario=created.scenario, engines=None)
    host.goals.get('observation').provenance = transferred.provenance
    validate_routine_bindings(type(host).from_dict(host.to_dict()))
    assert transferred.parameters == original.parameters == {'gain': 2.}
    assert transferred.provenance['routine']['compiled_execution_context']['scenario'] == 'laboratory.detector'
    assert original.provenance['routine']['execution_context']['scenario'] == 'laboratory.detector'
