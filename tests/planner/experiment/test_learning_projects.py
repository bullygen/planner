"""Portable variants keep the physical configuration of the copied project."""

import json
from pathlib import Path
import runpy
import shutil

import pytest

from planner.errors import PlannerError

SCENARIOS = Path(__file__).resolve().parents[3] / 'tutorials/scenarios'


def copied(tmp_path, scenario, before, after):
    folder = shutil.copytree(SCENARIOS / scenario, tmp_path / 'project')
    path = folder / 'world.py'
    source = path.read_text()
    assert before in source
    path.write_text(source.replace(before, after, 1))
    return runpy.run_path(str(folder / 'main.py'))


def test_s06_separate_families_and_control_network(tmp_path):
    module = copied(tmp_path, 'S06', "'settle_s': 2.0", "'settle_s': 2.5")
    project = module['make_project'](scans=6)
    network = project.get_item('earth-rotation-session')
    assert network.scenario.config['stations'][0]['settle_s'] == 2.5
    assert len(network.goals.get_items()) == 6 and network.scenario.horizon_s == 960
    world = project.get_item('network-world').data
    assert world['horizon_s'] == 960 and len(world['observations']) == 6
    families = project.get_item('session-families').config['generation']['families']
    assert [len(row['intent']['goals']['items']) for row in families] == [6, 7, 6, 7, 6, 6, 10, 10]
    assert families[0]['intent']['scenario']['config']['stations'][0]['settle_s'] == 1
    with pytest.raises(PlannerError, match='EXAMPLE_SCAN_COUNT'):
        module['make_project'](scans=13)


def test_s07_packet_can_supply_a_different_training_corpus(tmp_path):
    module = copied(tmp_path, 'S07', "'settle_s': 2.0", "'settle_s': 2.5")
    project = module['make_project']()
    refs = project.get_item('earth-rotation-session').scenario.config['science']['delay_model']['file_refs']
    for name in ('training-trajectories', 'transfer-holdouts'):
        project.get_item(name).data['dataset_id'] = 'another-training-run'
    packet = tmp_path / 'inputs.json'
    packet.write_text(json.dumps(project.to_dict()))
    loaded = module['make_project'](packet=packet, file_refs=refs)
    assert loaded.get_item('training-trajectories').data['dataset_id'] == 'another-training-run'
    assert loaded.get_item('earth-rotation-session').scenario.config['stations'][0]['settle_s'] == 2.5


def test_s08_cli_overrides_only_requested_fields(tmp_path):
    module = copied(tmp_path, 'S08', 'panel_position_m=[-1.025, 4.0, 0.0]', 'panel_position_m=[-1.025, 3.2, 0.0]')

    def y(project, label):
        model = project.get_item('telescope-' + label)
        return model.scenario.config['soap_payload']['geometry']['polygons']['parameters'][1]['position'][1]

    assert y(module['make_project'](), 'trial') == 3.2
    compact = module['make_project'](compact=True)
    assert y(compact, 'trial') == 3.2 and y(compact, 'reference') == 2
    assert len(compact.get_item('screen-trial').data['observations']) == 1
    extended = module['make_project'](wheel_dumps=True, right_y_m=3.5)
    assert y(extended, 'trial') == 3.5 and y(extended, 'reference') == 2
    assert len(extended.get_item('telescope-trial').scenario.config['system_support_goal_ids']) == 4
    with pytest.raises(PlannerError, match='SUNSHADE_POSITION_INVALID'):
        module['make_project'](right_y_m=0.)


def test_s06_independent_intent_and_world_api():
    module = runpy.run_path(str(SCENARIOS / 'S06/main.py'))
    session = module['make_project']().get_item('earth-rotation-session')
    refs = session.scenario.to_dict()['config']['science']['delay_model']['file_refs']
    intent = module['make_intent'](file_refs=refs, scan_count=5, cadence_s=140., settle_s=1.)
    world = module['make_world'](intent)
    assert world.data['horizon_s'] == 700 and len(world.data['observations']) == 5


def test_s08_independent_intent_world_and_binding_api():
    module = runpy.run_path(str(SCENARIOS / 'S08/main.py'))
    intent = module['make_intent'](on_off=False, spectrum=False, wheel_dumps=False)
    world = module['make_world'](intent, 'single')
    assert world.name == 'single' and len(world.data['observations']) == 1
    bindings, _ = module['prepared_bindings'](module['make_project']())
    assert bindings['telescope'] == 'telescope-trial' and bindings['reference'] == 'screen-reference'
