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
    folder = shutil.copytree(SCENARIOS / name, tmp_path / "copy")
    monkeypatch.chdir(tmp_path)
    main = folder / "main.py"
    assert sorted(folder.glob('*.json')) == []
    assert all(path.suffix == '.py' for path in folder.iterdir() if path.name != '__pycache__')
    assert all('_inputs.json' not in path.read_text() for path in folder.glob('*.py'))
    worlds = ["world.py"]
    if name == "S08":
        worlds.insert(0, "reference_world.py")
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
