"""Public tutorial inputs leave scan placement to the scheduler."""
import runpy
from pathlib import Path

TUTORIALS = Path(__file__).resolve().parents[3] / 'tutorials'


def test_ground_targets_cover_the_session_without_assigned_windows():
    build = runpy.run_path(str(TUTORIALS / 'antenna/09_antenna_recovery.py'))['build_antenna_input']
    intent = build(scan_count=2)
    assert len(intent.goals.get_items()) == 2
    assert all(not goal.windows for goal in intent.goals.get_items())


def test_two_receiver_program_declares_exposures_without_assigned_starts():
    build = runpy.run_path(str(TUTORIALS / 'antenna/19_instruments.py'))['build_goals']
    observations = build(count=2)
    assert [row['instrument_ids'] for row in observations] == [['receiver_a', 'receiver_b']] * 2
    assert all('window_s' not in row for row in observations)


def test_two_receiver_reference_noise_is_shared_between_the_selected_exposures():
    import math
    import pytest
    from planner import MissionPlanner
    from planner.integration import notebook_plugins

    example = runpy.run_path(str(TUTORIALS / 'antenna/19_instruments.py'))
    project = example['build_project'](count=3)
    source = project.get_item('carrier-and-instruments')
    inputs = source.scenario.config['system_instruments']['receiver_a']['measurement_model']['parameters']
    inputs.update(mode='difference', on=['common-exposure', 'exposure-00001'], reference='exposure-00002')
    with MissionPlanner(project, plugins=notebook_plugins(example['OBSERVER'], example['ESTIMATOR'])) as planner:
        execution, (first, second) = example['run_experiment'](planner, project)
    assert execution.success
    records = {row['action_id']: row for row in first['records']}
    on, other, off = (records[next(a.name for a in execution.executed_actions if a.goal_id == name)]
                      for name in [*inputs['on'], inputs['reference']])
    assert first['metrics']['flux_difference'] == pytest.approx((on['flux_jy'] + other['flux_jy']) / 2 - off['flux_jy'])
    assert first['metrics']['flux_difference_sigma'] == pytest.approx(math.sqrt(1.5) * off['sigma_jy'])
    assert first['units']['flux_difference'] == 'Jy' and 'flux' in second['metrics']
