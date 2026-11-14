"""КРСДБ §1: команды и расширяемые виды действий, без native физики."""

from copy import deepcopy
from types import SimpleNamespace

import pytest

from mission_planner.domain import Action, DynamicConstraintFeedback, TwinRunResult, Violation
from mission_planner.errors import PlannerError
from mission_planner.plugins.twin.spacecraft.soap_twin import action_sequence
from mission_planner.plugins.twin.spacecraft.soap_twin import SoapTwin


def test_high_level_actions_map_to_explicit_commands_without_new_msb_types():
    kinds = [('idle', 'none'), ('service_scan', 'stop'), ('science_scan', 'stop'),
             ('calibration_scan', 'stop'), ('slew_spacecraft', 'slew'), ('hold_attitude', 'stop'),
             ('momentum_dump', 'dump'), ('stabilize_after_dump', 'stop'),
             ('downlink_a', 'none'), ('downlink_b', 'none'), ('downlink_dual', 'none')]
    actions = [Action(name=kind, goal_id=kind, kind=kind, target_id='', start_s=2.*i, duration_s=1.,
        parameters={'soap': {'kind': command, **({'quaternion_wxyz': [1., 0., 0., 0.]} if command == 'slew' else {})}})
        for i, (kind, command) in enumerate(kinds)]
    original = [a.to_dict() for a in actions]
    actual = action_sequence(SimpleNamespace(actions=actions))
    assert [(a.kind, a.start_s, a.duration_s) for a in actual] == [
        (command, 2.*i, 1.) for i, (_, command) in enumerate(kinds) if command != 'none']
    assert [a.to_dict() for a in actions] == original
    assert all(Action.from_dict(a.to_dict()) == a for a in actions)


def test_action_help_is_scoped_to_spacecraft_plugins_and_describes_missing_model():
    from mission_planner.domain.configuration_help import configuration_help
    expected = {
        (owner, path) for owner in ('ObservationGoal', 'Action')
        for path in (('kind',), ('parameters', 'soap', 'kind'))}
    expected.add(('operation:edit', ('changes', '*', 'patch', 'parameters', 'soap', 'kind')))
    rows = [row for row in configuration_help()['entries'] if (row['owner'], tuple(row['path'])) in expected
            and row['scenarios'] == ['spacecraft', 'svlbi']]
    assert len(rows) == 5
    assert all(row['guide'] == 'L2_scheduler/spacecraft/observations.md' for row in rows)
    assert {(row['owner'], tuple(row['path'])) for row in rows} == expected
    assert all(row['scenarios'] == ['spacecraft', 'svlbi'] for row in rows)
    assert all('cooling_recovery' in row['description'] for row in rows if row['path'] == ['kind'])


@pytest.mark.parametrize('scenario', ['spacecraft', 'svlbi'])
def test_cooling_recovery_is_rejected_at_routine_compilation(scenario):
    from application.test_routines import fixture
    from application.test_routines import instantiate
    intent, definition, registry = fixture(scenario)
    definition.kind = 'cooling_recovery'
    before = intent.to_dict()
    with pytest.raises(PlannerError, match='COOLING_RECOVERY_UNSUPPORTED'):
        instantiate(intent, definition, registry)
    assert intent.to_dict() == before


def test_cooling_recovery_is_rejected_before_native_even_for_manually_checked_plan():
    from mission_planner.plugins.scheduler.checker import check_schedule
    from spacecraft.test_parameter_failures import craft
    candidate, _, _ = craft()
    goal = candidate.goals.get_items()[0]
    goal.kind = candidate.actions[0].kind = 'cooling_recovery'
    goal.parameters['produces_observations'] = candidate.actions[0].parameters['produces_observations'] = False
    candidate = check_schedule(candidate)
    assert candidate.status == 'FEASIBLE'  # только структура, без физики
    before = candidate.to_dict()

    class NoNative:
        def run_sequence(self, *args, **kwargs):
            pytest.fail('Unsupported cryogenic recovery must not start SOAP')

    with pytest.raises(PlannerError, match='COOLING_RECOVERY_UNSUPPORTED'):
        SoapTwin(simulator=NoNative()).simulate_nominal(candidate)
    assert candidate.to_dict() == before


@pytest.mark.parametrize('kind', ['slew_spacecraft', 'custom_reorientation'])
@pytest.mark.parametrize('success', [False, True])
def test_explicit_native_slew_needs_no_extra_transition_but_still_requires_physical_evaluation(kind, success):
    import gds
    from mission_planner.plugins.scheduler.spacecraft.spacecraft_callbacks import SpacecraftCallbacks
    from spacecraft.test_spacecraft_scheduler import intent
    source = intent()
    goal = source.goals.get_items()[0]
    goal.kind = kind
    goal.parameters.update(soap={'kind': 'slew', 'quaternion_wxyz': goal.parameters['target_quaternion_wxyz']},
                           produces_observations=False, pointing_at_end=True)
    before = deepcopy(goal.to_dict())

    class GivenOutcome:
        calls = []
        def simulate_nominal(self, schedule, seed):
            self.calls.append(schedule)
            return TwinRunResult(name='literal', schedule=schedule, success=success,
                feedback=DynamicConstraintFeedback(name='literal', violations=[] if success else [
                    Violation(name='failure', code='LITERAL_INCOMPLETE_SLEW', message='fixture')]))

    twin = GivenOutcome()
    callback = SpacecraftCallbacks(source.scenario, [goal], twin)
    request = gds.DurationRequest(); request.after = 0; request.start_seconds = 5.; request.state = [1.]
    transition = callback.transition(request)
    assert transition.status == gds.DurationStatus.FEASIBLE and transition.seconds == 0.
    assert not twin.calls and not callback.transition_ready
    actual = callback.operation(request)
    assert actual.status == (gds.DurationStatus.FEASIBLE if success else gds.DurationStatus.INFEASIBLE)
    assert len(twin.calls) == 1 and len(twin.calls[0].actions) == 1
    assert twin.calls[0].actions[0].kind == kind
    assert goal.to_dict() == before


@pytest.mark.parametrize('kind', ['slew_spacecraft', 'custom_reorientation', 'slew'])
@pytest.mark.parametrize('command', ['slew', 'stop'])
def test_execution_metrics_follow_physical_command_instead_of_user_action_name(kind, command):
    from application.test_execution_objectives import execution
    from mission_planner.plugins.outer.spacecraft.spacecraft_metrics import summarize
    twin = execution()
    turn = twin.schedule.actions[0]
    turn.kind, turn.parameters['soap'] = kind, {'kind': command}
    before = twin.to_dict()
    metrics = summarize(twin)['metrics']
    assert metrics['total_slew_time_s'] == (1. if command == 'slew' else 0.)
    assert metrics['calibration_transition_time_s'] == (1. if command == 'slew' else 0.)
    assert metrics['calibration_overhead_s'] == (2. if command == 'slew' else 1.)
    assert twin.to_dict() == before
