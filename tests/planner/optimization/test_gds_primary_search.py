"""The primary search receives a compiled physical problem without an APS placement."""
import gds
import pytest
from planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler
from tests.fixtures.antenna import demo_intent


@pytest.mark.parametrize('domain', ['antenna', 'system'])
def test_first_search_lets_gds_choose_placement(monkeypatch, domain):
    calls = []

    class ReachedSolver(BaseException):
        pass

    def solve(problem, options, *assignment):
        calls.append(assignment)
        raise ReachedSolver

    monkeypatch.setattr(gds, 'solve_gds', solve)
    monkeypatch.setattr(gds, 'greedy', solve)
    with pytest.raises(ReachedSolver):
        if domain == 'antenna':
            intent = demo_intent(scan_count=2)
            intent.decisions = {}
            for goal in intent.goals.get_items():
                goal.windows = []
            GdsScheduler().plan(intent)
        else:
            from planner.presets.tracking import make_experiment
            planner, world = make_experiment()
            with planner:
                planner.schedule(planner.prepare(world))
    assert calls == [()]


def test_integer_gaps_are_native_constraints_without_a_python_lookup_for_each_pair():
    from types import SimpleNamespace
    from planner.plugins.scheduler.constraints.formulas import install_precedence

    received = []
    problem = SimpleNamespace(add_precedence=received.append)
    goals = [SimpleNamespace(duration_s=12), SimpleNamespace(duration_s=4)]
    install_precedence(problem, {'before':'first','after':'second','min_gap_s':4,'max_gap_s':8},
                       goals, {'first':0,'second':1}, origin_s=0, quantum_s=2)
    assert [(p.min_gap,p.max_gap) for p in received] == [(2,4)]


def test_first_possible_exposure_respects_measured_initial_pointing(monkeypatch):
    from runpy import run_path
    from planner import MissionPlanner

    project = run_path('tutorials/scenarios/16_solar_monitor.py')['make_project']()
    observed = []

    class ReachedSolver(BaseException):
        pass

    def solve(problem, options):
        for n in range(2):
            observed.append(min(memoryview(problem.domain_columns(n)['start'])))
        raise ReachedSolver

    def unexpected(*args):
        pytest.fail('Fixed mandatory exposure can use native feasibility search')
    monkeypatch.setattr(gds, 'greedy', solve)
    monkeypatch.setattr(gds, 'solve_gds', unexpected)
    with MissionPlanner(project) as planner, pytest.raises(ReachedSolver):
        planner.schedule(planner.prepare(project.get_item('solar-world')))
    assert observed == [33, 24]


def test_mandatory_chain_prunes_only_starts_incompatible_with_its_duration():
    from tests.planner.optimization.test_hard_precedence import intent, rule
    proposal = intent(3)
    for goal in proposal.goals.get_items():
        goal.windows = []
    proposal.scenario.config['constraints'] = [rule('scan-2', 'scan-1', max_gap_s=0.),
        dict(rule('scan-1', 'scan-0', max_gap_s=0.), name='next')]
    problem = GdsScheduler(physical_checks=False).compile(proposal)[0].compile()
    domains = [list(memoryview(problem.domain_columns(i)['start'])) for i in range(3)]
    assert [min(starts) for starts in domains] == [4,2,0]
    assert [max(starts) for starts in domains] == [proposal.scenario.horizon_s - gap for gap in (2,4,6)]


def test_pointing_feedback_reuses_only_an_identical_spacecraft_prefix():
    from types import SimpleNamespace
    from planner.plugins.scheduler.optimization.system_scheduler import PointingFailure

    def placed(i,t):
        return SimpleNamespace(action=i,start=t,omitted=False)
    observed = [placed(0,2), placed(1,14), placed(2,30), placed(3,8)]
    error = SimpleNamespace(code='1417_SYSTEM_POINTING_GAP', severity='hard', causal_tags=['model:dish'],
        activity_ids=['scan'], observed={'earliest_start_s':19.})
    failure = PointingFailure.from_report(error, observed, {'dish':{0,1,2}}, {'first':0,'scan':1,'last':2}, 1.)
    assert failure.conflict([placed(0,2),placed(1,18),placed(2,40),placed(3,5)])
    assert not failure.conflict([placed(0,2),placed(1,19),placed(2,30)])
    assert not failure.conflict([placed(0,3),placed(1,18),placed(2,30)])
    assert not failure.conflict([placed(0,2),placed(1,18),placed(2,10)])


def test_antenna_domain_excludes_unreachable_initial_axes_without_picking_a_start():
    intent = demo_intent(scan_count=2)
    for goal in intent.goals.get_items():
        goal.windows = []
    intent.decisions = {}
    compiled = GdsScheduler().compile(intent)[0].compile()
    domains = [list(memoryview(compiled.domain_columns(n)['start'])) for n in range(2)]
    assert all(min(row) > 0 and len(row) > 1 for row in domains)


def test_consecutive_receipts_from_same_spacecraft_still_need_station_settling():
    from types import SimpleNamespace
    from planner.plugins.experiment.antenna.system_transfers import install_contact_settling
    receipt = {'target_id':'same','receiver':'network','station_id':'dish','request':{}}
    scene = {'scenario':'antennaarray','profile':{'twin':'antenna'},'config':{'stations':[{'station_id':'dish','settle_s':.1}]}}
    system = SimpleNamespace(horizon_s=50.,time_quantum_s=1.,config={'system_programs':{'network':{'intent':{'scenario':scene}}},
        'system_transfers':{'first':receipt,'second':receipt}})
    callbacks = []
    install_contact_settling(SimpleNamespace(add_pair_suitability=lambda *args:callbacks.append(args[-1])),system,{'first':0,'second':1})
    first = SimpleNamespace(start=8,end=10,omitted=False)
    following = SimpleNamespace(start=10,end=12,omitted=False)
    assert callbacks and callbacks[0](first,following) == 0.
    following.start = 11
    assert callbacks[0](first, following) == 1.


def test_a_generated_contact_cannot_start_at_or_after_its_own_receipt_deadline(monkeypatch):
    from runpy import run_path
    from planner import MissionPlanner

    project = run_path('tutorials/scenarios/16_solar_monitor.py')['make_project']()
    domains = {}

    class ReachedSolver(BaseException):
        pass

    def solve(problem, options):
        domains.update({g.name:list(memoryview(problem.domain_columns(i)['start'])) for i,g in enumerate(intent.goals.get_items())})
        raise ReachedSolver

    monkeypatch.setattr(gds, 'greedy', solve)
    with MissionPlanner(project) as planner, pytest.raises(ReachedSolver):
        intent = planner.prepare(project.get_item('solar-world'))
        planner.schedule(intent)
    deadline=intent.scenario.config['system_transfers']['send-receiver-scan-1']['request']['deadline_s']
    assert max(domains['send-receiver-scan-1']) * intent.scenario.time_quantum_s < deadline


def test_large_antenna_grid_keeps_full_drive_checks_without_a_quadratic_prefilter():
    from types import SimpleNamespace
    from planner.plugins.scheduler.antenna.tracking.axis_limits import install_axis_limits
    recorded = []
    intent = demo_intent(scan_count=2)
    scene = intent.scenario
    problem = SimpleNamespace(horizon=50000, add_placement_suitability=lambda *args:recorded.append('single'),
        add_pair_suitability=lambda *args:recorded.append('pair'))
    install_axis_limits(problem,intent.goals.get_items(),scene.config['stations'],{},epoch=scene.epoch_utc,
                        eop=(0.,0.,0.),origin=0.,quantum=1.,max_pair_cells=2_000_000)
    assert recorded and set(recorded) == {'single'}


def test_saved_preferred_start_does_not_change_physical_suitability():
    from tests.planner.optimization.test_hard_precedence import intent
    proposal = intent(1)
    scheduler = GdsScheduler(physical_checks=False)
    before = scheduler.compile(proposal)[0].actions[0].suitability
    proposal.decisions['preferred_starts_s'] = {'scan-0': 6.}
    assert scheduler.compile(proposal)[0].actions[0].suitability == before


@pytest.mark.parametrize('archived_starts', [[], [3., 7.]])
def test_saved_schedule_does_not_seed_new_observations(monkeypatch, archived_starts):
    from planner.domain import ScheduleCandidate
    from tests.planner.optimization.test_hard_precedence import intent, plan
    proposal = intent(2)
    proposal.initial_schedule = (plan(proposal, archived_starts) if archived_starts else
        ScheduleCandidate(name='history', scenario=proposal.scenario, goals=proposal.goals))
    class ReachedSolver(BaseException):
        pass
    calls = []
    def capture(method, *args):
        calls.append((method, len(args)))
        raise ReachedSolver
    monkeypatch.setattr(gds, 'solve_gds', lambda *args: capture('solve_gds', *args))
    monkeypatch.setattr(gds, 'min_conflicts', lambda *args: capture('min_conflicts', *args))
    with pytest.raises(ReachedSolver):
        GdsScheduler(physical_checks=False).plan(proposal)
    assert calls == [('solve_gds', 2)]


def test_survey_restarts_do_not_put_proposed_start_times_in_the_plan(monkeypatch):
    from planner.plugins.scheduler.spacecraft.spacecraft_mission import plan_spectral_survey
    from runpy import run_path
    mission, survey, *_ = run_path('tutorials/spacecraft/06_spacecraft_spectral_survey.py')['build_survey_input']()
    old = {g.name: 30. for g in survey.goals.get_items()}
    survey.decisions['preferred_starts_s'] = old
    class ReachedSolver(BaseException):
        pass
    actions = []
    def inspect(self, candidate, feedback, **options):
        actions.extend(a.goal_id for a in candidate.actions)
        raise ReachedSolver
    monkeypatch.setattr(GdsScheduler, 'repair', inspect)
    with pytest.raises(ReachedSolver):
        plan_spectral_survey(mission, survey, restarts=1, initial_starts_s=[old])
    assert actions == []


@pytest.mark.parametrize('optional,preferences,objectives,method', [
    (False, [], [], 'greedy'),
    (False, [], [{'source':'planning','metric':'scheduled_time_s'}], 'greedy'),
    (True, [], [{'source':'planning','metric':'scheduled_time_s'}], 'solve_gds'),
    (False, ['avoid-daylight'], [], 'solve_gds'),
    (False, [], [{'source':'science','metric':'max_flux_std_jy'}], 'solve_gds'),
])
def test_native_feasibility_method_preserves_variable_scientific_objectives(optional, preferences, objectives, method):
    from types import SimpleNamespace
    from planner.plugins.scheduler.optimization.system_scheduler import SystemScheduler
    inputs = [SimpleNamespace(optional=optional)]
    assert SystemScheduler.method_for(inputs, preferences, objectives) == method


def test_space_ground_scan_waits_for_the_ground_station_to_acquire_a_source():
    import math
    from runpy import run_path
    from planner.physics.antenna.antenna import initial_drive_state, transition
    from planner.physics.astrometry.geometry import eop_values
    proposal = run_path('tutorials/scenarios/11_svlbi_image_example.py')['make_intent'](file_refs={})
    config = proposal.scenario.config
    station = config['stations'][0]
    required = min(transition(station, initial_drive_state(station), s, proposal.scenario.epoch_utc, 0.,
                              eop_values(config))['duration_s'] for s in config['sources'])
    problem, goals = GdsScheduler().compile(proposal)
    compiled = problem.compile()
    index = next(i for i, g in enumerate(goals) if g.name == 'svlbi-batch:science-0')
    first = min(memoryview(compiled.domain_columns(index)['start'])) * problem.slot_seconds
    assert first == math.ceil(required / problem.slot_seconds) * problem.slot_seconds


def test_requested_l1_observation_time_is_soft_and_the_primary_plan_has_no_unrequested_starts():
    from planner.plugins.outer.optimization.nsga import DecisionCodec
    from tests.planner.optimization.test_soft_preferences import intent

    base = intent()
    scheduler = GdsScheduler(physical_checks=False)
    plan = scheduler.plan(base)
    assert 'preferred_starts_s' not in plan.repaired_decisions
    proposal = DecisionCodec(base, [{'kind': 'preferred_start', 'goal_id': 'scan-0', 'bounds': [0., 8.]}]).decode([3.])
    compiled = scheduler.compile(proposal)[0].compile()
    slots = {p.start: p.log_suitability for p in compiled.domains[0]}
    assert set(slots) == set(range(9))
    assert slots[3] > slots[2] > slots[0]


def test_goal_declaration_survives_storage_and_permits_both_chronological_orders():
    from tests.planner.optimization.test_soft_preferences import at, intent
    proposal = intent(2)
    declared = ['scan-1', 'scan-0']
    proposal.provenance['system_program'] = {'goal_declaration_order': declared}
    problem, goals = GdsScheduler(physical_checks=False).compile(proposal, _execution_order=True)
    assert [g.name for g in goals] == declared
    native = problem.compile()
    for starts in ([0., 4.], [4., 0.]):
        indices = [at(domain, start) for domain, start in zip(native.domains, starts, strict=True)]
        assert native.evaluate_summary(indices).feasible


def test_space_ground_science_leaves_orbit_samples_for_its_configured_delay_model():
    from runpy import run_path
    proposal = run_path('tutorials/scenarios/11_svlbi_image_example.py')['make_intent'](file_refs={})
    problem, goals = GdsScheduler().compile(proposal)
    compiled = problem.compile()
    i = next(i for i, g in enumerate(goals) if g.name == 'svlbi-batch:science-3')
    latest = max(memoryview(compiled.domain_columns(i)['end'])) * problem.slot_seconds
    assert latest == proposal.scenario.horizon_s - 10.


def test_predicted_order_with_observation_windows_does_not_send_decoder_times(monkeypatch):
    from planner.domain import DynamicConstraintFeedback
    from tests.planner.optimization.test_hard_precedence import intent, plan

    proposal = intent(2)
    predicted = plan(proposal, [1., 5.])
    predicted.provenance['action_schema'] = 'goal-order-1.0'
    assert all(g.windows for g in proposal.goals.get_items())
    calls = []
    class ReachedSolver(BaseException):
        pass
    def capture(name, *args):
        calls.append((name, len(args)))
        raise ReachedSolver
    monkeypatch.setattr(gds, 'solve_gds', lambda *args: capture('solve_gds', *args))
    monkeypatch.setattr(gds, 'min_conflicts', lambda *args: capture('min_conflicts', *args))
    with pytest.raises(ReachedSolver):
        GdsScheduler(physical_checks=False).repair(predicted, DynamicConstraintFeedback(name='f'))
    assert calls == [('solve_gds', 2)]


def test_explicit_l1_preference_on_a_prepared_world_preserves_its_observational_contract():
    from runpy import run_path
    from planner import MissionPlanner
    from planner.domain.mission.program_origin import validate_program_origin
    from planner.plugins.outer.optimization.nsga import DecisionCodec
    project = run_path('tutorials/scenarios/13_single_dish_program.py')['make_project']()
    with MissionPlanner(project) as planner:
        intent = planner.prepare(project.get_item('radiometer-world'))
    validate_program_origin(intent)
    proposal = DecisionCodec(intent, [{'kind': 'preferred_start', 'goal_id': 'point-0', 'bounds': [3., 80.]}]).decode([32.])
    validate_program_origin(proposal)
    repeated = DecisionCodec(proposal, [{'kind': 'preferred_start', 'goal_id': 'point-0', 'bounds': [3., 80.]}]).decode([40.])
    validate_program_origin(repeated)
    assert len(repeated.scenario.config['constraints']) == len(intent.scenario.config['constraints']) + 1
    assert proposal.provenance['system_program']['goal_identities'] == intent.provenance['system_program']['goal_identities']


def test_shared_ground_stations_confirm_three_cycles_with_original_drive_and_budget(monkeypatch):
    from planner.presets.tracking import make_pair_experiment
    from soap_adapter.adapter import SoapAdapter
    from soap_adapter.simulator import SoapSimulator
    from soap_adapter.cache import CachedSoapSimulator

    # A repeated candidate may reuse native output. The accepted plan needs a fresh run.
    propagate = SoapAdapter.propagate
    backends = []

    def observe(adapter, *args, **kwargs):
        backends.append(adapter.simulator)
        return propagate(adapter, *args, **kwargs)

    monkeypatch.setattr(SoapAdapter, 'propagate', observe)
    planner, world = make_pair_experiment(rounds=3)
    # Three recordings total 1500 bytes. The buffer must be reused after a confirmed contact.
    storage = planner.project.get_item('transmitting-spacecraft').scenario.config['resources']['storage']
    storage['capacity_bytes'][0] = 1000.
    with planner:
        intent = planner.prepare(world)
        plan = planner.schedule(intent)
    assert plan.status == 'FEASIBLE' and not plan.violations
    assert len(plan.actions) == 12
    assert any(isinstance(item, CachedSoapSimulator) and item.hits for item in backends)
    assert isinstance(backends[-1], SoapSimulator) and not isinstance(backends[-1], CachedSoapSimulator)
    assert plan.diagnostics['physical_checks'] <= intent.scenario.config['system_planning']['max_checks'] == 6


def test_contacts_on_a_fractional_clock_keep_available_settling_time():
    from types import SimpleNamespace
    from planner.plugins.experiment.antenna.system_transfers import install_contact_settling
    receipt = {'target_id':'same','receiver':'network','station_id':'dish','request':{'duration_s':.8}}
    scene = {'scenario':'antennaarray','profile':{'twin':'antenna'},'config':{'stations':[{'station_id':'dish','settle_s':.2}]}}
    system = SimpleNamespace(horizon_s=50.,time_quantum_s=1.,config={'system_programs':{'network':{'intent':{'scenario':scene}}},
        'system_transfers':{'first':receipt,'second':receipt}})
    callbacks = []
    install_contact_settling(SimpleNamespace(add_pair_suitability=lambda *args:callbacks.append(args[-1])),system,{'first':0,'second':1})
    left = SimpleNamespace(start=8,end=9,omitted=False)
    right = SimpleNamespace(start=9,end=10,omitted=False)
    assert callbacks[0](left,right) == callbacks[0](right,left) == 1.
    right.start = left.start
    assert callbacks[0](left,right) == 0.


def test_ground_station_first_turn_depends_on_possible_predecessors():
    from planner.physics.antenna.antenna import DRIVE_TIME_TOLERANCE_S
    from planner.plugins.experiment.antenna.system_transfers import station_limits
    from planner.plugins.twin.antenna.antennaarray import AntennaTwin

    native = demo_intent(scan_count=2)
    first, second = native.goals.get_items()
    second.kind, second.target_id = 'receive', 'moving-carrier'
    mapping = {'sky': [first.name], 'contact': [second.name]}
    twin = AntennaTwin()
    mixed = list(station_limits(native, mapping, twin, []))
    assert len(mixed) == len(native.scenario.config['stations'])
    assert all(ready == settle - DRIVE_TIME_TOLERANCE_S for ready, settle, _ in mixed)
    fixed_first = list(station_limits(native, mapping, twin, [('sky', 'contact')]))
    assert all(ready > settle and set(uses) == {'sky', 'contact'} for ready, settle, uses in fixed_first)
    twin.trajectories = {'moving-carrier': object()}
    assert list(station_limits(native, mapping, twin, [])) == []
