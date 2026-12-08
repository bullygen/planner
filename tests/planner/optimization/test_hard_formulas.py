"""Малые native domains и protocol fixtures; без SOAP, научных данных и нагрузки."""

import pytest

from planner.domain import BlockPlacement, ConstraintSpec, PlanNode, TimeWindow
from planner.domain.plans import require_checked
from planner.errors import PlannerError
from planner.plugins.scheduler.checker import check_schedule
from planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler
from planner.plugins.scheduler.window import PlanningWindow
from tests.planner.optimization.test_soft_preferences import intent
from tests.planner.optimization.test_soft_preferences import plan
from tests.planner.optimization.test_soft_preferences import rule as soft_rule


def hard(source, *, goals=None, kind='hard'):
    return {'name': 'must', 'kind': kind, 'approval_state': 'released', 'units': {'start': 's', 'duration': 's'},
            'expression': {'kind': 'formula', 'source': source, **({'goal_ids': goals} if goals is not None else {})}}


def test_search_uses_only_legal_starts_even_when_preferred_start_is_forbidden():
    value = intent(); value.decisions = {'preferred_starts_s': {'scan-0': 0.}}
    value.scenario.config['constraints'] = [hard('start >= 6')]
    solver = GdsScheduler(physical_checks=False)
    compiled = solver.compile(value)[0].compile()
    assert {p.start for p in compiled.domains[0]} == {6, 7, 8}
    result = solver.plan(value)
    assert result.status == 'FEASIBLE' and result.actions[0].start_s >= 6.
    require_checked(result)
    assert result.diagnostics['formula_constraints']['snapshot_rule_count'] == 1


@pytest.mark.parametrize('optional', [False, True])
def test_false_rule_distinguishes_empty_required_domain_and_optional_omission(optional):
    value = intent(); value.goals.get('scan-0').optional = optional
    value.scenario.config['constraints'] = [hard('False')]
    result = GdsScheduler(physical_checks=False).plan(value)
    assert result.status == ('FEASIBLE' if optional else 'INFEASIBLE')
    assert result.actions == []
    if optional:
        require_checked(result)
    else:
        assert any(v.code == '0469_GDS_DOMAIN_EMPTY' for v in result.violations)


def test_hard_filter_runs_before_numeric_soft_preference():
    value = intent()
    value.scenario.config['constraints'] = [hard('start >= 4'),
        soft_rule(goal_ids=['scan-0'], source='1/(1+sqrt(start-4))')]
    result = GdsScheduler(physical_checks=False).plan(value)
    assert result.status == 'FEASIBLE' and result.actions[0].start_s == 4.
    row = result.diagnostics['gds_search_view']['goals'][0]
    compiled = GdsScheduler(physical_checks=False).compile(value)[0].compile()
    assert row['size'] == compiled.domain_sizes[0]
    for candidate in row['values']:
        placement = compiled.placement(0, candidate['index'])
        assert candidate['start_s'] == placement.start >= 4
        assert candidate['log_suitability'] == pytest.approx(placement.log_suitability)
    selected = next(v for v in row['values'] if v['index'] == row['selected'])
    assert selected['start_s'] == 4 and selected['log_suitability'] == pytest.approx(0.)


def test_goal_selector_and_physical_duration_are_shared_with_checker():
    value = intent(2); first = value.goals.get('scan-0'); first.duration_s=2.5; first.parameters['power']=3.
    value.scenario.config['constraints'] = [hard('duration < 3 and parameters["power"] <= 3', goals=['scan-0'])]
    compiled = GdsScheduler(physical_checks=False).compile(value)[0].compile()
    assert compiled.domains[0][0].end - compiled.domains[0][0].start == 3
    assert compiled.domains[0][0].duration == 2.5
    checked = check_schedule(plan(value, [0., 4.]))
    assert checked.status == 'FEASIBLE'
    first.parameters['power'] = 4.
    assert check_schedule(plan(value, [0., 4.])).status == 'INFEASIBLE'


def test_nested_node_origins_are_used_in_native_domain_and_actual_plan():
    value = intent(); value.scenario.horizon_s=30.
    value.goals.get('scan-0').windows = [TimeWindow(name='whole', start_s=0., end_s=30.)]
    action = plan(value, [2.]).actions[0].clone(); action.name='a'; action.goal_id='local'
    child = PlanNode(name='child', level='routine', offset_s=4., actions=[action],
        constraints=[ConstraintSpec(**hard('start == 2'))])
    parent = PlanNode(name='parent', level='block', children=[child],
        constraints=[ConstraintSpec(**hard('start >= 5', goals=['local']))])
    placement = BlockPlacement(name='placed', node=parent, start_s=10.,
                              action_map={'child/a': 'scan-0'}, goal_map={'local': 'scan-0'})
    value.blocks = [placement]
    solver = GdsScheduler(physical_checks=False)
    compiled = solver.compile(value)[0].compile()
    assert [p.start for p in compiled.domains[0]] == [16]
    result = solver.plan(value)
    assert result.status == 'FEASIBLE' and result.actions[0].start_s == 16.
    assert result.diagnostics['formula_constraints']['block_rule_count'] == 2
    require_checked(result)


def test_window_keeps_absolute_formula_time_and_projects_future_selector():
    value = intent(2)
    value.scenario.config['constraints'] = [hard('start >= 7', goals=['scan-1'])]
    original = plan(value, [0., 7.])
    context = PlanningWindow.prepare(original, 4., 10., ['scan-1'])
    prefix = context.prefix()
    assert prefix.scenario.config['constraints'] == []
    assert original.scenario.config['constraints'][0]['expression']['goal_ids'] == ['scan-1']
    compiled = GdsScheduler(physical_checks=False).compile(value, window=context)[0].compile()
    assert {p.start + 4 for p in compiled.domains[0]} == {7, 8}
    assert check_schedule(prefix).status == 'FEASIBLE'


@pytest.mark.parametrize('source', ['1', '0', '1 / 0', 'parameters["missing"]'])
def test_invalid_evaluation_is_an_error_not_a_false_mask(source):
    value = intent(); value.scenario.config['constraints'] = [hard(source)]
    with pytest.raises(PlannerError, match='CONSTRAINT_EXPRESSION_INVALID'):
        GdsScheduler(physical_checks=False).plan(value)
    checked = check_schedule(plan(value, [0.]))
    assert checked.status == 'INFEASIBLE' and any(v.code == '0225_CONSTRAINT_EXPRESSION_INVALID' for v in checked.violations)


@pytest.mark.parametrize('source', [None, [], '', 'x = 1', 'True or __import__("os")',
    'False and parameters.clear()', '[x for x in parameters]', 'start ** 2 > 1', 'True or (start if True else 0)'])
def test_entire_grammar_is_checked_before_domains_even_in_unused_branches(source):
    value = intent(); value.scenario.config['constraints'] = [hard(source)]
    with pytest.raises(PlannerError, match='EXPRESSION_INVALID'):
        GdsScheduler(physical_checks=False).compile(value)


@pytest.mark.parametrize('mutation,code', [
    (lambda r: r['expression'].update(goal_ids=['absent']), '0226_CONSTRAINT_INVALID'),
    (lambda r: r['expression'].update(goal_ids=[]), '0226_CONSTRAINT_INVALID'),
    (lambda r: r['expression'].update(state_source='antenna'), '0230_CONSTRAINT_UNSUPPORTED'),
    (lambda r: r['units'].update(duration='ms'), '0228_CONSTRAINT_UNITS'),
])
def test_contract_errors_are_reported_before_grid(mutation, code):
    value = intent(); raw = hard('True'); mutation(raw); value.scenario.config['constraints']=[raw]
    with pytest.raises(PlannerError, match=code): GdsScheduler(physical_checks=False).compile(value)
    assert any(v.code == code for v in check_schedule(plan(value, [0.])).violations)


def test_production_release_and_old_check_receipt():
    value = intent(); value.scenario.sandbox=False
    raw=hard('True'); raw['approval_state']='draft'; value.scenario.config['constraints']=[raw]
    with pytest.raises(PlannerError, match='CONSTRAINT_UNRELEASED'): GdsScheduler(physical_checks=False).compile(value)
    raw['approval_state']='released'; result=check_schedule(plan(value,[0.])); require_checked(result)
    result.diagnostics.pop('formula_constraints')
    with pytest.raises(PlannerError, match='PLAN_RECHECK_REQUIRED'): require_checked(result)


def test_materialized_transition_is_filtered_before_twin_protocol_call():
    from tests.planner.spacecraft.test_spacecraft_scheduler import intent as spacecraft_intent
    from tests.planner.spacecraft.test_spacecraft_scheduler import ReplayFixture
    value, model = spacecraft_intent(), ReplayFixture()
    value.scenario.config['constraints'] = [hard('duration >= 2'), hard('start >= 13', goals=['obs-1']),
        soft_rule(goal_ids=['obs-1'], source='1')]
    result = GdsScheduler(spacecraft_twin=model).plan(value)
    assert result.status == 'FEASIBLE', [v.to_dict() for v in result.violations]
    assert model.calls and all(a.duration_s >= 2 for p in model.calls for a in p.actions if a.kind == 'slew')
    assert any('obs-1' not in {a.goal_id for a in p.actions} for p in model.calls)
    assert result.scenario.config['constraints'] == value.scenario.config['constraints']


@pytest.mark.parametrize('scenario', ['spacecraft', 'svlbi'])
def test_prefix_projection_in_both_soap_scenarios_without_running_soap(scenario):
    from tests.planner.spacecraft.test_spacecraft_scheduler import intent as spacecraft_intent
    from tests.planner.fixtures.interferometry import catalogue_demo_intent
    from planner.plugins.scheduler.spacecraft.spacecraft_callbacks import SpacecraftCallbacks
    from planner.domain import DynamicConstraintFeedback, TwinRunResult
    value = spacecraft_intent() if scenario == 'spacecraft' else catalogue_demo_intent()
    goals=value.goals.get_items(); last=goals[-1].name
    value.scenario.config['constraints']=[hard('True', goals=[last]), soft_rule(goal_ids=[last], source='1')]
    value.scenario.config['constraints'].append({'kind': 'hard', 'expression': {
        'kind': 'precedence', 'before': goals[0].name, 'after': last}})
    class Twin:
        calls=[]
        def simulate_nominal(self, schedule, seed):
            self.calls.append(schedule)
            return TwinRunResult(name='fixture', schedule=schedule, success=True,
                final_state={'quaternion_wxyz':[1.,0.,0.,0.]}, feedback=DynamicConstraintFeedback(name='fixture'))
    model=Twin(); callback=SpacecraftCallbacks(value.scenario, goals, model)
    answer=callback.replay([(-1,0.,2.)],2.)
    assert answer['success'], answer
    assert len(model.calls)==1 and model.calls[0].scenario.config['constraints']==[]
    assert len(value.scenario.config['constraints'])==3
