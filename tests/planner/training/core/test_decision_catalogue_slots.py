"""The S07 provider represents the same time grid as newly generated S06 episodes."""
import runpy
from pathlib import Path
from types import SimpleNamespace

from planner.domain import ObservationGoal


def test_windowless_episode_keeps_the_exact_teacher_starts():
    root = Path(__file__).resolve().parents[4]
    trajectory = runpy.run_path(str(root / 'external/learning/decision_transformer/aps_decision_transformer.py'))['trajectory']
    goal = ObservationGoal(name='scan', target_id='sky', kind='science_scan', duration_s=25., resources=['dish'])
    scene = SimpleNamespace(scenario='antennaarray', horizon_s=320., time_quantum_s=5.,
        config={'sources': [{'source_id': 'sky', 'ra_rad': 1., 'dec_rad': .5}],
                'stations': [{'station_id': 'dish', 'settle_s': 2., 'max_az_speed_deg_s': 10.}]})
    intent = SimpleNamespace(scenario=scene, blocks=[], initial_schedule=None, goals=SimpleNamespace(get_items=lambda: [goal]))
    episode = trajectory(intent, [{'goal_id': 'scan', 'target_id': 'sky', 'kind': 'science_scan',
                                  'start_s': 275., 'duration_s': 25., 'resources': ['dish']}])
    assert episode['slots'] == [55]
    assert episode['slot_counts'] == [60]


def test_repair_uses_the_predicted_times_and_preserves_the_original_slots(monkeypatch):
    import gds
    from planner.domain import Action, DynamicConstraintFeedback, ScheduleCandidate
    from planner.domain.plans import schedule_hash
    from planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler
    from tests.planner.fixtures.antenna import demo_intent

    intent = demo_intent(scan_count=2)
    for goal in intent.goals.get_items():
        goal.windows = []
    # In both proposals the later scan overlaps. The second proposal also leaves
    # too little time at the end of the session for a second exposure.
    for starts in ([65., 60.], [275., 270.]):
        actions = [Action(name=g.name, goal_id=g.name, kind=g.kind, target_id=g.target_id,
                          resources=g.resources, parameters=g.parameters, duration_s=g.duration_s, start_s=start)
                   for g, start in zip(intent.goals.get_items(), starts)]
        proposal = ScheduleCandidate(name='slot-proposal', scenario=intent.scenario, goals=intent.goals,
            actions=actions, provenance={'decision_proposal':{'mode':'return_conditioned_slots',
                'slot_offsets':[int(t/5) for t in starts], 'fallback':{'used':False}}})
        initial = proposal.to_dict()
        candidate_starts = []
        repair = gds.min_conflicts
        def verify_candidate(compiled, assignment, options):
            seconds = [compiled.placement(i, choice).start * 5. for i, choice in enumerate(assignment)]
            candidate_starts.extend(seconds)
            assert seconds[0] >= seconds[1] + actions[1].duration_s
            return repair(compiled, assignment, options)
        with monkeypatch.context() as patch:
            patch.setattr(gds, 'min_conflicts', verify_candidate)
            result = GdsScheduler().repair(proposal, DynamicConstraintFeedback(name='test'))
        assert result.status == 'FEASIBLE'
        assert (candidate_starts[1] == 60. if starts[1] == 60. else candidate_starts[1] < starts[1])
        assert proposal.to_dict() == initial
        assert result.diagnostics['repair_receipt']['input_schedule_hash'] == schedule_hash(proposal)


def test_s07_reads_a_saved_world_whose_schema_required_scan_windows(monkeypatch):
    from planner.domain import MissionProject
    from tests.planner.antenna.system_program_cases import observing_system

    root = Path(__file__).resolve().parents[4]
    monkeypatch.syspath_prepend(str(root / 'external/learning/decision_transformer'))
    prepare = runpy.run_path(str(root / 'tutorials/scenarios/19_decision_transformer.py'))['prepare_new_session']
    _, physical, world = observing_system()
    physical, world = physical.clone(), world.clone()
    physical.name, world.name = 'earth-rotation-session', 'network-world'
    required = world.data_schema['properties']['observations']['items']['required']
    if 'window_s' not in required:
        required.append('window_s')
    archived = MissionProject(name='legacy-training-packet')
    archived.add_item(physical)
    archived.add_item(world)
    original = archived.to_dict()
    current = prepare(MissionProject.from_dict(original))
    restored = MissionProject.from_dict(current.to_dict()).get_item('network-world')
    assert all('window_s' not in scan for scan in restored.data['observations'])
    assert 'window_s' in archived.get_item('network-world').data['observations'][0]
