"""Каждый из девяти проектов можно скопировать и открыть отдельно от APS."""

import json
import runpy
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from planner.world_source import load_world_project


SCENARIOS = Path(__file__).resolve().parents[3] / "tutorials" / "scenarios"
PROJECTS = [f"S{i:02}" for i in range(1, 10)]


def test_scenarios_are_exactly_nine_projects():
    assert sorted(p.name for p in SCENARIOS.iterdir()) == PROJECTS


@pytest.mark.parametrize("name", PROJECTS)
def test_copy_standalone_project(name, tmp_path, monkeypatch):
    folder = tmp_path / "copy"
    folder.mkdir()
    for path in ("main.py", "world.py"):
        shutil.copy(SCENARIOS / name / path, folder)
    monkeypatch.chdir(tmp_path)
    main = folder / "main.py"
    assert sorted(folder.glob('*.json')) == []
    assert all(path.suffix == '.py' for path in folder.iterdir() if path.name != '__pycache__')
    assert all('_inputs.json' not in path.read_text() for path in folder.glob('*.py'))
    worlds = ["world.py"]
    module = runpy.run_path(str(main))
    project = module["make_project"]()
    from planner.program_source import experiment_program
    description = experiment_program(main.read_text())
    assert 'PROJECT_CODE' not in main.read_text() and '# aps:' not in main.read_text()
    assert [name + '.py' for name in sorted(description['physical_worlds'].values())] == sorted(worlds)
    for binding in description['sections']['program']['inputs'].values():
        assert project.get_item(binding['entity']).name == binding['entity']
    for generator in description.get('generators', {}).values():
        assert not generator.get('data_files')
        assert set(generator['files']) == {p.name for p in folder.glob('*.py')}
    expected = load_world_project(str(main), *worlds)
    assert project.to_dict() == expected.to_dict()
    result = subprocess.run(
        [sys.executable, "-I", str(main), "--help"], capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stderr
    assert "--help" in result.stdout


def test_standalone_command_exports_receiver_edited_in_world(tmp_path):
    folder = shutil.copytree(SCENARIOS / "S02", tmp_path / "my-dish")
    world = folder / "world.py"
    world.write_text(world.read_text().replace("1000.0 * u.Jy", "1.8 * u.kJy"))
    edited = runpy.run_path(str(world))["make_world"]()
    assert edited.receiver("radiometer").sefd.value == pytest.approx(1800)
    subprocess.run(
        [sys.executable, "-I", str(folder / "main.py"), "--output", "input.json"],
        cwd=tmp_path, check=True,
    )
    assert json.loads((tmp_path / "input.json").read_text()) == edited.project.get_item("spacecraft-demo").to_dict()


def test_repeated_training_inputs_are_declared_once_and_copied():
    from planner.world_source import _input_function, world_inputs_from_source
    scan = {'name': 'scan-1', 'values': list(range(100))}
    data = {'project_inputs': {'examples': [[scan], [scan, scan]]}}
    body = _input_function(data)
    assert body.count("'values'") == 1
    text = "def make_world():\n    world = World.draft('test', inputs=world_inputs())\n" + body
    restored = world_inputs_from_source(text)['project_inputs']
    assert restored == data['project_inputs']
    restored['examples'][0][0]['values'].clear()
    assert restored['examples'][1][0] == scan


def test_svlbi_seed_change_does_not_rebuild_instrument_layout(tmp_path):
    folder = shutil.copytree(SCENARIOS / "S01", tmp_path / "my-project")
    world = folder / 'world.py'
    world.write_text(world.read_text().replace('Интерферометр космос–Земля', 'My array'))
    project = runpy.run_path(str(folder / 'main.py'))['make_project'](seed=771)
    assert project.get_item('space-ground-array').data['system_id'] == 'My array'
    assert project.get_item('svlbi-demo').seed == 771


def test_constellation_default_uses_edited_world(tmp_path):
    folder = shutil.copytree(SCENARIOS / "S05", tmp_path / "my-project")
    world = folder / 'world.py'
    world.write_text("raise ValueError('Edited world')\n")
    result = subprocess.run([sys.executable, "-I", str(folder / "main.py")], capture_output=True, text=True)
    assert result.returncode != 0 and 'Edited world' in result.stderr


def test_selected_receiver_and_session_options_keep_physical_settings():
    dish = runpy.run_path(str(SCENARIOS / 'S02/main.py'))['make_project']
    short = dish(on_off=False, wheel_dumps=False, spectrum=False)
    assert len(short.get_item('radiometer-world').data['observations']) == 1
    assert short.get_item('radiometer-world').data['horizon_s'] == short.get_item('spacecraft-demo').scenario.horizon_s
    assert 'line_spectrum' not in short.get_item('spacecraft-demo').scenario.config['science']['radiometer']
    pair = runpy.run_path(str(SCENARIOS / 'S05/main.py'))['make_project']
    quick = pair(acquisition_s=0.)
    assert quick.get_item('two-spacecraft').data['horizon_s'] == 20.
