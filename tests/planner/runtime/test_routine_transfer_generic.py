"""Новый прибор использует общий перенос без записи его имени/параметров в domain."""

from planner.runtime.engines.routines import RoutineRegistry
from planner.domain import EngineProfile, ExperimentIntent, Goals, ObservationGoal, RoutineDefinition, ModelSnapshot, TimeWindow
from planner.domain.simulation.routines import validate_routine_bindings


class DetectorRoutine:
    ID, VERSION, DOMAINS = 'detector_fixture', '1', ('laboratory.detector',)

    def compile(self, definition, parameters, snapshot, *, engines, name, target_id, windows, priority, optional, constraints):
        assert snapshot.profile.twin == 'detector-twin'
        return ObservationGoal(name=name, kind='measure', target_id=target_id, duration_s=parameters['duration_s'],
            parameters={'gain': parameters['gain']}, resources=['sensor'], windows=windows, priority=priority, optional=optional)

    def recompile_bound(self, definition, goal, snapshot, *, engines):
        assert snapshot.profile.twin == 'detector-twin' and goal.parameters['gain'] > 0
        return goal.clone()


def test_new_compiler_can_transfer_without_builtin_routines_or_new_msb_types():
    registry = RoutineRegistry()
    registry.register(DetectorRoutine())
    scene = ModelSnapshot(name='detector', domain='laboratory.detector', epoch_utc='2026-01-01T00:00:00Z',
        horizon_s=3., time_quantum_s=1., profile=EngineProfile(name='detector', twin='detector-twin', observation='detector-data'))
    intent = ExperimentIntent(name='input', snapshot=scene, goals=Goals(name='goals'))
    schema = {'$schema': 'https://json-schema.org/draft/2020-12/schema', 'type': 'object',
              'properties': {'duration_s': {'type': 'number'}, 'gain': {'type': 'number', 'exclusiveMinimum': 0}},
              'required': ['duration_s', 'gain'], 'additionalProperties': False}
    definition = RoutineDefinition(name='expose', kind='measure', compiler_id='detector_fixture',
        domains=['laboratory.detector'], parameters_schema=schema, nominal_duration_model='explicit',
        resource_effect_model='detector-charge', state_effect_model='detector-gain', simulator_action='expose')
    created = registry.instantiate(definition, intent, name='observation', target_id='sample',
        parameters={'duration_s': 1., 'gain': 2.}, windows=[TimeWindow(name='w', start_s=0., end_s=3.).to_dict()],
        priority=1., optional=False, constraints={}, engines=None)
    host = created.clone()
    host.snapshot.domain = 'laboratory.composite'
    host.snapshot.profile.observation = 'multiple-detectors'
    original = created.goals.get('observation')
    transferred = registry.rebind(original, definition, source_snapshot=created.snapshot,
        target_snapshot=host.snapshot, execution_snapshot=created.snapshot, engines=None)
    host.goals.get('observation').provenance = transferred.provenance
    validate_routine_bindings(type(host).from_dict(host.to_dict()))
    assert transferred.parameters == original.parameters == {'gain': 2.}
    assert transferred.provenance['routine']['compiled_execution_context']['domain'] == 'laboratory.detector'
    assert original.provenance['routine']['execution_context']['domain'] == 'laboratory.detector'
