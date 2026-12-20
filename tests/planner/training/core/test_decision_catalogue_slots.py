"""The S07 provider represents the same time grid as newly generated S06 episodes."""
import runpy
from pathlib import Path
from types import SimpleNamespace

from planner.domain import ObservationGoal


def test_windowless_episode_keeps_the_exact_teacher_starts():
    root = Path(__file__).resolve().parents[4]
    trajectory = runpy.run_path(str(root / 'external/learning/decision_transformer/aps_decision_transformer.py'))['trajectory']
    goal = ObservationGoal(name='scan', target_id='sky', kind='science_scan', duration_s=25., resources=['dish'])
    scene = SimpleNamespace(domain='antennaarray', horizon_s=320., time_quantum_s=5.,
        config={'sources': [{'source_id': 'sky', 'ra_rad': 1., 'dec_rad': .5}],
                'stations': [{'station_id': 'dish', 'settle_s': 2., 'max_az_speed_deg_s': 10.}]})
    intent = SimpleNamespace(snapshot=scene, blocks=[], initial_schedule=None, goals=SimpleNamespace(get_items=lambda: [goal]))
    episode = trajectory(intent, [{'goal_id': 'scan', 'target_id': 'sky', 'kind': 'science_scan',
                                  'start_s': 275., 'duration_s': 25., 'resources': ['dish']}])
    assert episode['slots'] == [55]
    assert episode['slot_counts'] == [60]


def test_repair_uses_the_predicted_times_and_preserves_the_original_slots(monkeypatch):
    import gds
    from planner.domain import Action, DynamicConstraintFeedback, ScheduleCandidate
    from planner.domain.plans import schedule_hash
    from planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler
    from tests.fixtures.antenna import demo_intent

    intent = demo_intent(scan_count=2)
    for goal in intent.goals.get_items():
        goal.windows = []
    # In both proposals the later scan overlaps. The second proposal also leaves
    # too little time at the end of the session for a second exposure.
    for starts in ([65., 60.], [275., 270.]):
        actions = [Action(name=g.name, goal_id=g.name, kind=g.kind, target_id=g.target_id,
                          resources=g.resources, parameters=g.parameters, duration_s=g.duration_s, start_s=start)
                   for g, start in zip(intent.goals.get_items(), starts)]
        proposal = ScheduleCandidate(name='slot-proposal', snapshot=intent.snapshot, goals=intent.goals,
            actions=actions, provenance={'decision_proposal':{'mode':'return_conditioned_slots',
                'slot_offsets':[int(t/5) for t in starts], 'fallback':{'used':False}}})
        initial = proposal.to_dict()
        candidate_starts = []
        repair = gds.solve_gds
        def verify_candidate(compiled, options, assignment):
            seconds = [compiled.placement(i, choice).start * 5. for i, choice in enumerate(assignment)]
            candidate_starts.extend(seconds)
            return repair(compiled, options, assignment)
        with monkeypatch.context() as patch:
            patch.setattr(gds, 'solve_gds', verify_candidate)
            result = GdsScheduler().repair(proposal, DynamicConstraintFeedback(name='test'))
        assert result.status == 'FEASIBLE'
        assert candidate_starts == starts
        first, second = sorted(result.actions, key=lambda a: a.start_s)
        assert first.get_end_s() <= second.start_s
        assert proposal.to_dict() == initial
        assert result.diagnostics['repair_receipt']['input_schedule_hash'] == schedule_hash(proposal)


def test_s07_prepares_windowless_session_without_changing_original():
    from planner.domain import MissionProject
    from tests.fixtures.observing_system import observing_system

    prepare = runpy.run_path('tutorials/scenarios/S07/variants.py')['prepare_new_session']
    planner, physical, world = observing_system()
    with planner:
        before = planner.project.to_dict()
        assert all('window_s' in row for row in world.data['observations'])
        session = MissionProject(name='session')
        session.add_item(physical.clone())
        session.add_item(world.clone())
        prepare(session)
        restored = MissionProject.from_dict(session.to_dict())
        scans = restored.get_item(world.name).data['observations']
        assert [row['duration_s'] for row in scans] == [20., 30.]
        assert all('window_s' not in row for row in scans)
        goals = restored.get_item(physical.name).goals.get_items()
        assert [goal.name for goal in goals] == ['scan-0']
        assert not goals[0].windows
        assert planner.project.to_dict() == before
