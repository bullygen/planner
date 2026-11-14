"""Spacecraft §23: заданные команды и маски L4, без SOAP и поиска сценария."""

from copy import deepcopy
import pytest

from mission_planner.domain import Action, MissionProject, ScienceEvaluation, SyntheticDataset
from mission_planner.errors import PlannerError
from mission_planner.operations.workflow import objective_values
from mission_planner.plugins.outer.spacecraft.spacecraft_programs import summarize as commands
from mission_planner.plugins.science.spacecraft import spacecraft_programs as programs
from mission_planner.plugins.science.spacecraft.spacecraft import SingleDishObservationEngine
from mission_planner.plugins.science.spacecraft.spacecraft import SingleDishScienceEngine
from mission_planner.plugins.science.spacecraft.spacecraft_mission import MissionScienceEngine
from mission_planner.plugins.science.svlbi import VisibilityObservationEngine
from mission_planner.scenarios.spacecraft.spacecraft_programs import validate
from spacecraft.test_single_dish_values import execution


def marked():
    twin = execution()
    for name in ('g0', 'g1', 'g3'):
        twin.schedule.goals.get(name).parameters['high_priority'] = True
    for name in ('g1', 'g2', 'g3'):
        twin.schedule.goals.get(name).parameters['critical'] = True
    for action in twin.schedule.actions:
        action.parameters = deepcopy(twin.schedule.goals.get(action.goal_id).parameters)
    for action in twin.executed_actions:
        action.parameters = deepcopy(twin.schedule.goals.get(action.goal_id).parameters)
    twin.schedule.actions[0].locked = True
    twin.schedule.actions[1].locked = True
    return twin


def test_locked_critical_use_commands_not_science_and_union_does_not_double_count():
    twin = marked(); original = twin.to_dict()
    report = commands(twin)
    assert report['metrics'] == {'missed_locked_goals': 1, 'missed_critical_goals': 3, 'missed_locked_critical_goals': 3}
    assert report['provenance']['groups']['locked_critical']['goal_ids'] == ['g0', 'g1', 'g2', 'g3']
    assert report['provenance']['groups']['locked_critical']['missed_goal_ids'] == ['g1', 'g2', 'g3']
    # Нулевые научные данные при исполненной команде не меняют пользовательский критерий L3.
    twin.schedule.scenario.config['observation_failures'] = [{'type': 'scan_failed', 'goal_ids': ['g0']}]
    science = SingleDishScienceEngine().infer(SingleDishObservationEngine().generate(twin))
    assert science.metrics['observation_completion']['g0'] == 0
    assert commands(twin)['metrics'] == report['metrics']
    twin.schedule.scenario.config.pop('observation_failures')
    assert twin.to_dict() == original


def test_missing_saved_locked_command_stays_in_denominator_and_non_science_critical_is_supported():
    twin = marked()
    twin.schedule.scenario.config['locked_actions'] = [twin.schedule.actions.pop(0).to_dict()]
    twin.executed_actions.pop(0)
    goal = twin.schedule.goals.get('g3')
    goal.parameters = {'critical': True}
    goal.kind = 'service'
    assert commands(twin)['metrics'] == {'missed_locked_goals': 2, 'missed_critical_goals': 3, 'missed_locked_critical_goals': 4}


@pytest.mark.parametrize('field,value', [('duration_s', 3.), ('start_s', 1.), ('target_id', 'other'), ('parameters', {})])
def test_different_or_incomplete_command_cannot_complete_locked_goal(field, value):
    twin = marked()
    setattr(twin.executed_actions[0], field, value)
    assert commands(twin)['metrics']['missed_locked_goals'] == 2


def test_duplicate_execution_rejected_and_empty_categories_have_zero_misses():
    twin = execution()
    assert commands(twin)['metrics'] == dict.fromkeys(('missed_locked_goals','missed_critical_goals','missed_locked_critical_goals'), 0)
    twin.executed_actions.append(twin.executed_actions[0].clone())
    with pytest.raises(PlannerError, match='EXECUTION_DATA_INVALID'):
        commands(twin)


def test_high_priority_is_explicit_full_denominator_and_mandatory_union_reaches_l1_and_msb():
    twin = marked(); data = SingleDishObservationEngine().generate(twin)
    result = SingleDishScienceEngine().infer(data)
    assert result.metrics['high_priority_completion_fraction'] == .5
    assert result.metrics['mandatory_high_priority_completion_fraction'] == .375
    assert result.metrics['missed_high_priority_goals'] == 2
    assert result.metrics['missed_mandatory_high_priority_goals'] == 3
    assert result.provenance['program_completion']['groups']['high_priority']['goal_ids'] == ['g0','g1','g3']
    twin.metrics, twin.metric_units = commands(twin)['metrics'], commands(twin)['metric_units']
    twin.schedule.scenario.config['objectives'] = [
        dict(name='program', source='science', metric='mandatory_high_priority_completion_fraction', direction='max', unit='%'),
        dict(name='missed', source='execution', metric='missed_locked_critical_goals', direction='min', unit='1')]
    assert objective_values(twin.schedule, result, twin) == {'program': 37.5, 'missed': 3}
    project = MissionProject(name='program'); project.add_item(result); project.add_item(twin)
    restored = MissionProject.from_dict(project.to_dict())
    assert restored.get_item(result.name).metrics == result.metrics
    assert restored.get_item(twin.name).metrics == twin.metrics


def test_no_priority_threshold_and_no_success_fraction_for_empty_high_priority_program():
    twin = execution(); twin.schedule.goals.get('g0').priority = 1000000.
    result = SingleDishScienceEngine().infer(SingleDishObservationEngine().generate(twin))
    assert result.metrics['high_priority_completion_fraction'] is None
    assert result.metrics['missed_high_priority_goals'] == 0
    assert result.metrics['mandatory_high_priority_completion_fraction'] == .5


@pytest.mark.parametrize('field,value', [('high_priority','false'), ('critical',1), ('critical',None)])
def test_category_validation_is_strict_and_scoped_to_spacecraft(field,value):
    twin = execution(); twin.schedule.goals.get('g0').parameters[field] = value
    with pytest.raises(PlannerError, match='PROGRAM_CATEGORY_INVALID'):
        validate(twin.schedule.scenario, twin.schedule.goals.get_items())
    twin.schedule.scenario.scenario = 'new_instrument'
    validate(twin.schedule.scenario, twin.schedule.goals.get_items())


def test_service_cannot_accidentally_enter_high_priority_science_program():
    twin = marked(); twin.schedule.goals.get('g0').parameters.pop('produces_observations')
    with pytest.raises(PlannerError, match='PROGRAM_CATEGORY_INVALID'):
        validate(twin.schedule.scenario, twin.schedule.goals.get_items())


def test_visibility_program_uses_existing_all_band_intervals_and_keeps_missing_goals():
    twin = marked()
    goals = twin.schedule.goals.get_items()
    payload = programs.exposure_completion(twin.schedule, goals,
        {'g0': [[0.,4.]], 'g1': [[4.,6.]], 'g2': [[8.,10.]]})
    assert payload['fractions'] == {'g0': 1., 'g1': .5, 'g2': 0., 'g3': 0.}
    report = programs.summarize(**payload)
    assert report['metrics']['high_priority_completion_fraction'] == .5


def mission_data():
    twin = marked(); sd = SingleDishObservationEngine().generate(twin)
    sd.scenario.profile.science = 'single_dish_completion'
    scene = sd.scenario.clone(); scene.scenario = 'svlbi'; scene.profile.science = 'image'
    scene.sandbox = True
    vis = SyntheticDataset(name='empty-session', scenario=scene, schedule_hash='fixture', records=[], fidelity='visibility_and_image',
        arrays={'program_completion': {'goals': [{'goal_id':'session-goal', 'optional':False, 'high_priority':True}],
                                      'fractions': {'session-goal':0.}}})
    return SyntheticDataset(name='mission',scenario=twin.schedule.scenario,schedule_hash='fixture',records=[],fidelity='mixed_single_dish_and_visibility',
        arrays={'single_dish':sd.to_dict(),'svlbi_sessions':{'session':vis.to_dict()}})


def test_mission_projects_all_programs_without_averaging_scientific_scores():
    data = mission_data(); original = data.to_dict()
    result = MissionScienceEngine().infer(data)
    assert result.metrics['high_priority_completion_fraction'] == .375  # SD 1,.5,0 и КРСДБ 0.
    assert result.metrics['mandatory_high_priority_completion_fraction'] == .3
    assert result.metrics['svlbi:session:high_priority_completion_fraction'] == 0.
    assert result.metrics['scientific_value'] == 105.  # Прежний SD score, не сумма с изображением.
    assert result.provenance['training_labels']['metrics']['high_priority_completion_fraction']['producer'] == 'mission.program_completion'
    assert data.to_dict() == original


def test_old_session_without_denominator_does_not_claim_complete_mission_program():
    data = mission_data(); data.arrays['svlbi_sessions']['session']['arrays'] = {}
    result = MissionScienceEngine().infer(data)
    assert 'high_priority_completion_fraction' not in result.metrics
    assert 'high_priority_completion_fraction' not in result.provenance['training_labels']['metrics']
    assert result.metrics['scientific_value'] == 105.


@pytest.mark.parametrize('outside_model', [False, True])
def test_visibility_generate_saves_missing_requested_program_without_allocating_image_covariance(monkeypatch, outside_model):
    from mission_planner.plugins.science import svlbi
    from mission_planner.scenarios import svlbi_ground
    import numpy as np
    twin = marked()
    for goal in twin.schedule.goals.get_items(): goal.kind = 'science_scan'
    if outside_model: twin.schedule.goals.get('g3').target_id = 'other-source'
    for action in twin.schedule.actions: action.kind = 'science_scan'
    twin.schedule.scenario.scenario = 'svlbi'
    twin.schedule.scenario.config.update(science={'sky_model': {'source_id': 'source'}}, stations=[], array_id='fixture')
    monkeypatch.setattr(svlbi_ground,'validate_ground_array',lambda scenario: None)
    monkeypatch.setattr(svlbi,'validate_spectral_configuration',lambda config: None)
    monkeypatch.setattr(svlbi,'image_grid',lambda model: (np.zeros((1,1)),np.zeros((1,2))))
    monkeypatch.setattr(svlbi,'observation_geometry',lambda execution,model: ([],[],{'delay_model_provenance':None}))
    for action in twin.schedule.actions: action.parameters['bands'] = ['test']
    data = VisibilityObservationEngine().generate(twin)
    if outside_model:
        assert data.arrays['program_completion'] is None
        from mission_planner.plugins.science.svlbi import VisibilityScienceEngine
        result = VisibilityScienceEngine().infer(data)
        assert 'high_priority_completion_fraction' not in result.metrics
    else:
        assert data.arrays['program_completion']['fractions'] == dict.fromkeys(('g0','g1','g2','g3'),0.)
    assert 'covariance_jy2' not in data.arrays


def test_visibility_completion_intersects_bands_and_does_not_multiply_baselines(monkeypatch):
    """Пять заданных visibility-интервалов; геометрия не рассчитывается."""
    from mission_planner.plugins.science import svlbi
    from mission_planner.scenarios import svlbi_ground
    import numpy as np
    twin = marked()
    for goal in twin.schedule.goals.get_items(): goal.kind = 'science_scan'
    for action in twin.schedule.actions:
        action.kind = 'science_scan'; action.parameters['bands'] = ['A','B']
    twin.schedule.scenario.scenario = 'svlbi'
    twin.schedule.scenario.config.update(science={'sky_model': {'source_id':'source'},'calibration_covariance_jy2':None}, stations=[],array_id='fixture')
    rows = [dict(scan_id=scan,band=band,start_s=begin,end_s=end) for scan,band,begin,end in
            [('g0','A',0.,4.),('g0','B',0.,2.),('g1','A',4.,8.),('g1','A',4.,8.),('g1','B',4.,6.)]]
    monkeypatch.setattr(svlbi_ground,'validate_ground_array',lambda scenario:None)
    monkeypatch.setattr(svlbi,'validate_spectral_configuration',lambda config:None)
    monkeypatch.setattr(svlbi,'image_grid',lambda model:(np.ones((1,1)),np.zeros((1,2))))
    monkeypatch.setattr(svlbi,'observation_geometry',lambda execution,model:(rows,[1.]*len(rows),{'delay_model_provenance':None}))
    monkeypatch.setattr(svlbi,'averaged_operator',lambda geometry,model:np.ones((len(rows),1),dtype=complex))
    data = VisibilityObservationEngine().generate(twin)
    assert data.arrays['program_completion']['fractions'] == {'g0':0.,'g1':.5,'g2':0.,'g3':0.}
    assert data.provenance['observation_assessment']['usable_exposure_s'] == 4.


def test_gui_categories_document_scope():
    from mission_planner.scenarios.spacecraft.configuration_help import entries
    selected = [row for row in entries() if row['path'] in (['parameters','high_priority'], ['parameters','critical'])]
    assert len(selected) == 2
    assert all(set(row['scenarios']) == {'spacecraft','svlbi'} for row in selected)


def test_invalid_category_stops_soap_before_native():
    from spacecraft.test_spacecraft_thermal_contract import plan
    from spacecraft.test_spacecraft_thermal_contract import NoNative
    from mission_planner.plugins.scheduler.checker import check_schedule
    from mission_planner.plugins.twin.spacecraft.soap_twin import SoapTwin
    candidate = plan(); candidate.goals.get_items()[0].parameters['critical'] = 'false'
    with pytest.raises(PlannerError, match='PROGRAM_CATEGORY_INVALID'):
        SoapTwin(simulator=NoNative()).simulate_nominal(check_schedule(candidate))


def test_spacecraft_robust_science_loss_keeps_completed_critical_command():
    """Одна маска данных и две заданные страты; L3 только копирует команды."""
    from mission_planner.app.registry import EngineRegistry, engine_spec
    from mission_planner.domain import DynamicConstraintFeedback, TwinRunResult
    from mission_planner.plugins.scheduler.checker import check_schedule
    from mission_planner.plugins.twin.spacecraft import spacecraft_failures
    from mission_planner.plugins.twin.uncertainty import assess_ensemble

    class LiteralTwin:
        SCENARIOS = ('spacecraft',)
        def __init__(self):
            self.spec = engine_spec(type(self), 'twin', 'literal', fault_models=['scan_failed'])
        def failure_model(self): return spacecraft_failures
        def simulate_nominal(self, schedule, seed=42):
            return TwinRunResult(name='literal', schedule=schedule.clone(), success=True,
                executed_actions=[a.clone() for a in schedule.actions], feedback=DynamicConstraintFeedback(name='literal'))

    twin = marked(); plan = twin.schedule
    plan.scenario.profile.twin = 'literal'
    plan.scenario.profile.observation = 'single_dish'
    plan.scenario.profile.science = 'single_dish_completion'
    plan = check_schedule(plan)
    assert plan.status == 'FEASIBLE'
    registry = EngineRegistry(plugins=())
    for engine in (LiteralTwin(), SingleDishObservationEngine(), SingleDishScienceEngine()): registry.register(engine)
    config = {'seed': 4, 'samples_per_stratum': 1, 'cvar_alpha': .75,
        'science_degradation': [{'name':'program', 'metric':'mandatory_high_priority_completion_fraction', 'direction':'max', 'unit':'1'}],
        'fault_strata': [{'name':'nominal','probability':.75},
            {'name':'lost_data','probability':.25,'failures':[{'type':'scan_failed','goal_ids':['g1']}]}]}
    report = assess_ensemble(plan, registry, config)
    assert report['science_loss.program.mean'] == .0625
    assert report['science_loss.program.cvar'] == .25
    assert report['success_probability'] == .75
    assert all(row['execution_success'] for row in report['samples'])
    plan.scenario.config['objectives'] = [dict(name='robust',source='robustness',
        metric='science_loss.program.cvar',direction='min',unit='%')]
    assert objective_values(plan,None,None,report) == {'robust': 25.}
