"""Portable variants keep the physical configuration of the copied project."""

import json
from pathlib import Path
import runpy
import shutil

import pytest

from planner.errors import PlannerError
from planner.world_source import load_world_project, with_world_inputs, world_inputs_from_source

EXAMPLES = Path(__file__).resolve().parents[3] / 'tutorials/scenarios'


def copied(tmp_path, snapshot, before, after):
    folder = shutil.copytree(EXAMPLES / snapshot, tmp_path / 'project')
    path = folder / 'world.py'
    source = path.read_text()
    assert before in source
    path.write_text(source.replace(before, after, 1))
    return runpy.run_path(str(folder / 'variants.py'))


def test_s06_separate_families_and_control_network(tmp_path):
    module = copied(tmp_path, 'S06', "'settle_s': 2.0", "'settle_s': 2.5")
    project = module['make_variant'](scans=6)
    network = project.get_item('earth-rotation-session')
    assert network.snapshot.config['stations'][0]['settle_s'] == 2.5
    assert len(network.goals.get_items()) == 6 and network.snapshot.horizon_s == 960
    world = project.get_item('network-world').data
    assert world['horizon_s'] == 960 and len(world['observations']) == 6
    families = project.get_item('session-families').config['generation']['families']
    assert [len(row['intent']['goals']['items']) for row in families] == [6, 7, 6, 7, 6, 6, 10, 10]
    assert families[0]['intent']['snapshot']['config']['stations'][0]['settle_s'] == 1
    with pytest.raises(PlannerError, match=r'^[0-9]{4}_OBSERVATION_COUNT_INVALID') as invalid:
        module['make_variant'](scans=13)
    assert invalid.value.details == {'field': 'scans', 'example': 'S06', 'actual': 13, 'expected': [4, 12]}
    with pytest.raises(PlannerError, match=r'^[0-9]{4}_DELAY_MODEL_SOURCE_CONFLICT'):
        module['make_variant'](ephemeris_path=tmp_path / 'absent', file_refs={})


def test_s07_packet_can_supply_a_different_training_corpus(tmp_path):
    module = copied(tmp_path, 'S07', "'settle_s': 2.0", "'settle_s': 2.5")
    project = load_world_project(module['__file__'])
    refs = project.get_item('earth-rotation-session').snapshot.config['science']['delay_model']['file_refs']
    for name in ('training-trajectories', 'transfer-holdouts'):
        project.get_item(name).data['dataset_id'] = 'another-training-run'
    packet = tmp_path / 'inputs.json'
    packet.write_text(json.dumps(project.to_dict()))
    loaded = module['make_variant'](packet=packet, file_refs=refs)
    assert loaded.get_item('training-trajectories').data['dataset_id'] == 'another-training-run'
    assert loaded.get_item('earth-rotation-session').snapshot.config['stations'][0]['settle_s'] == 2.5


def test_s08_script_overrides_only_requested_fields(tmp_path):
    module = copied(tmp_path, 'S08', '[-1.025, 4.0, 0.0]', '[-1.025, 3.2, 0.0]')

    def y(project):
        model = project.get_item('telescope-trial')
        return model.snapshot.config['soap_payload']['geometry']['polygons']['parameters'][1]['position'][1]

    assert y(load_world_project(module['__file__'])) == 3.2
    compact = module['make_variant'](compact=True)
    assert y(compact) == 3.2
    assert len(compact.get_item('screen-trial').data['observations']) == 1
    extended = module['make_variant'](wheel_dumps=True, right_y_m=3.5)
    assert y(extended) == 3.5
    assert len(extended.get_item('telescope-trial').snapshot.config['system_support_goal_ids']) == 4
    with pytest.raises(PlannerError, match='SUNSHADE_POSITION_INVALID'):
        module['make_variant'](right_y_m=0.)
    with pytest.raises(PlannerError, match='SUNSHADE_DUMPS_UNAVAILABLE'):
        module['make_variant'](compact=True, wheel_dumps=True)


@pytest.mark.parametrize('snapshot', ['S06', 'S07'])
def test_s06_s07_training_project_requires_only_two_files(tmp_path, snapshot):
    from planner import MissionPlanner

    for name in ('main.py', 'world.py'):
        shutil.copyfile(EXAMPLES / snapshot / name, tmp_path / name)
    program = runpy.run_path(str(tmp_path / 'main.py'))
    project = load_world_project(program['__file__'])
    with MissionPlanner(project) as planner:
        session = planner.prepare(project.get_item('network-world'))
        assert len(session.goals.get_items()) == 4
    assert 'L1_SEARCH' not in program and 'next_population' not in program
    variants = runpy.run_path(str(EXAMPLES / snapshot / 'variants.py'))
    search = variants['search_parameters']
    assert search['execution_kind'] == 'trainer'
    assert variants['propose_next']([{'values': search['initial'][0], 'metrics': {'sigma_s': 1e-5}}])


def test_s06_control_changes_preserve_world_edits_and_training_families(tmp_path):
    from planner import MissionPlanner

    original = (EXAMPLES / 'S06/world.py').read_text()
    inputs = world_inputs_from_source(original)
    edited = original.replace("'max_az_speed_deg_s': 10.0", "'max_az_speed_deg_s': 8.0", 1)
    (tmp_path / 'world.py').write_text(with_world_inputs(edited, inputs))
    change = runpy.run_path(str(EXAMPLES / 'S06/variants.py'))['control_session']
    project = load_world_project(tmp_path / 'main.py')
    assert project.get_item('session-families').to_dict() == inputs['project_inputs']['session-families']
    families = project.get_item('session-families').fingerprint()
    change(project, 1., scan_count=5, cadence_s=140., seed=8, source_order=(1, 0))
    assert project.get_item('session-families').fingerprint() == families
    with MissionPlanner(project) as planner:
        session = planner.prepare(project.get_item('network-world'))
        assert session.snapshot.horizon_s == 700 and session.seed == 8
        station = session.snapshot.config['stations'][0]
        assert station['settle_s'] == 1 and station['max_az_speed_deg_s'] == 8
        sources = session.snapshot.config['sources']
        targets = [sources[i]['source_id'] for i in (1, 0, 1, 0, 1)]
        assert [goal.target_id for goal in session.goals.get_items()] == targets


def test_s07_exposure_leaves_training_corpus_and_heldout_data_unchanged():
    from planner import MissionPlanner

    project = load_world_project(EXAMPLES / 'S07/main.py')
    records = [project.get_item(name) for name in ('training-trajectories', 'transfer-holdouts')]
    before = [item.fingerprint() for item in records]
    change = runpy.run_path(str(EXAMPLES / 'S07/variants.py'))['change_exposure']
    change(project, 20.)
    assert [item.fingerprint() for item in records] == before
    with MissionPlanner(project) as planner:
        session = planner.prepare(project.get_item('network-world'))
        assert [goal.duration_s for goal in session.goals.get_items()] == [20.] * 4


def test_s08_reference_reuses_one_world_without_overwriting_trial():
    variants = runpy.run_path(str(EXAMPLES / 'S08/variants.py'))
    trial = runpy.run_path(str(EXAMPLES / 'S08/variants.py'))['make_variant'](right_y_m=3.7)
    model = trial.get_item('telescope-trial')
    model.snapshot.config['soap_payload']['geometry']['polygons']['parameters'][1]['normal'][:] = [0., 0., 1.]
    original = trial.to_dict()
    reference = variants['reference_project'](trial)
    polygons = reference.get_item(model.name).snapshot.config['soap_payload']['geometry']['polygons']['parameters']
    assert polygons[1]['position'][1] == 2. and polygons[1]['normal'] == [-1., 0., 0.]
    assert trial.to_dict() == original
    assert reference.get_item('screen-trial').to_dict() == trial.get_item('screen-trial').to_dict()


@pytest.mark.parametrize('snapshot', ['S06', 'S07'])
def test_s06_s07_script_and_study_use_renamed_world_and_model(tmp_path, snapshot):
    from planner import MissionPlanner

    folder = shutil.copytree(EXAMPLES / snapshot, tmp_path / 'project')
    path = folder / 'world.py'
    source = path.read_text()
    headers = world_inputs_from_source(source)
    headers['world_name'] = 'session-world'
    headers['model_headers']['my-antenna-model'] = headers['model_headers'].pop('earth-rotation-session')
    renamed = source.replace("World.draft('network-world'", "World.draft('session-world'")
    renamed = renamed.replace("name='earth-rotation-session'", "name='my-antenna-model'")
    path.write_text(with_world_inputs(renamed, headers))
    assert world_inputs_from_source(path.read_text()) == headers
    path = folder / 'main.py'
    path.write_text(path.read_text().replace("world = project.get_item('network-world')",
                                             "world = project.get_item('session-world')"))
    program = runpy.run_path(str(path))
    study = runpy.run_path(str(folder / 'variants.py'))
    if snapshot == 'S06':
        project = study['make_variant'](scans=5)
        study['control_session'](project, 3.)
    else:
        inputs = load_world_project(program['__file__'])
        packet = tmp_path / 'trajectories.json'
        packet.write_text(json.dumps(inputs.to_dict()))
        model = inputs.get_item('my-antenna-model')
        files = model.snapshot.config['science']['delay_model']['file_refs']
        project = study['make_variant'](packet=packet, file_refs=files)
        study['change_exposure'](project, 20.)
    with MissionPlanner(project) as planner:
        session = planner.prepare(project.get_item('session-world'))
        if snapshot == 'S06':
            assert len(session.goals.get_items()) == 5
            assert session.snapshot.config['stations'][0]['settle_s'] == 3.
        else:
            assert session.goals.get_items()[0].duration_s == 20.
