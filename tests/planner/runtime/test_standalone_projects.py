"""Каждый из девяти проектов можно скопировать и открыть отдельно от APS."""

import ast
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
    for path, symbol in [(main, 'run_experiment'), (folder / 'world.py', 'make_world')]:
        tree = ast.parse(path.read_text())
        assert [node.name for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)] == [symbol]
        assert all(isinstance(node, (ast.ImportFrom, ast.Import, ast.FunctionDef)) for node in tree.body)
        assert not any(isinstance(node, (ast.ClassDef, ast.AsyncFunctionDef, ast.Lambda)) for node in ast.walk(tree))
    from planner.client.project_inputs import create_project, load_experiment
    project = create_project(load_experiment(main))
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


def test_direct_execution_uses_the_world_once(tmp_path, monkeypatch):
    from planner.client import project_inputs
    for name in ('main.py', 'world.py'):
        shutil.copy(SCENARIOS / 'S02' / name, tmp_path / name)
    world = tmp_path / 'world.py'
    world.write_text(world.read_text().replace("1000.0 * u.Jy", "1.8 * u.kJy"))
    edited = runpy.run_path(str(world))["make_world"]()
    assert edited.receiver("radiometer").sefd.value == pytest.approx(1800)
    calls = []
    def record(project, calculate, **options):
        calls.append(project.get_item("spacecraft-demo").to_dict())
    monkeypatch.setattr(project_inputs, 'run_local_experiment', record)
    runpy.run_path(str(tmp_path / 'main.py'), run_name='__main__')
    assert calls == [edited.project.get_item("spacecraft-demo").to_dict()]


def test_svlbi_seed_change_does_not_rebuild_instrument_layout(tmp_path):
    folder = shutil.copytree(SCENARIOS / "S01", tmp_path / "my-project")
    world = folder / 'world.py'
    world.write_text(world.read_text().replace('Интерферометр космос–Земля', 'My array'))
    project = runpy.run_path(str(folder / 'variants.py'))['make_variant'](seed=771)
    assert project.get_item('space-ground-array').data['system_id'] == 'My array'
    assert project.get_item('svlbi-demo').seed == 771


def test_constellation_default_uses_edited_world(tmp_path):
    folder = shutil.copytree(SCENARIOS / "S05", tmp_path / "my-project")
    world = folder / 'world.py'
    world.write_text("raise ValueError('Edited world')\n")
    result = subprocess.run([sys.executable, "-I", str(folder / "main.py")], capture_output=True, text=True)
    assert result.returncode != 0 and 'Edited world' in result.stderr


def test_selected_receiver_and_session_options_keep_physical_settings():
    dish = runpy.run_path(str(SCENARIOS / 'S02/variants.py'))['make_variant']
    short = dish(on_off=False, wheel_dumps=False, spectrum=False)
    assert len(short.get_item('radiometer-world').data['observations']) == 1
    assert short.get_item('radiometer-world').data['horizon_s'] == short.get_item('spacecraft-demo').scenario.horizon_s
    assert 'line_spectrum' not in short.get_item('spacecraft-demo').scenario.config['science']['radiometer']
    pair = runpy.run_path(str(SCENARIOS / 'S05/variants.py'))['make_variant']
    quick = pair(acquisition_s=0.)
    assert quick.get_item('two-spacecraft').data['horizon_s'] == 20.
