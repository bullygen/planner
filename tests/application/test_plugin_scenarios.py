"""Сценарные границы плагинов: явное описание и запрет несовместимого профиля."""

import os
import subprocess
import sys

import pytest

from mission_planner.app.registry import default_registry
from mission_planner.errors import PlannerError
from fixtures.antenna import demo_intent


def test_shared_registry_keeps_learned_engines_bound_to_each_project():
    """Повторное создание Python workflow не мутирует registry или ссылки другого project."""
    from mission_planner.app.manipulator import MissionPlanner
    from mission_planner.domain import MissionProject
    registry = default_registry()
    first = MissionPlanner(MissionProject(name="first"), registry=registry)
    second = MissionPlanner(MissionProject(name="second"), registry=first.registry)
    assert registry.context.project is None
    for kind in ("scheduler", "outer"):
        assert first.registry.get(kind, "learned").context is first.engine_context
        assert second.registry.get(kind, "learned").context is second.engine_context


def test_registry_rejects_cross_scenario_science_and_twin():
    """Математическое имя fisher не делает конкретный ПВЗ engine универсальным."""
    registry = default_registry()
    scenario = demo_intent().scenario
    assert registry.resolve("twin", scenario).spec.scenarios == ["antennaarray"]
    scenario.profile.observation, scenario.profile.science = "eop", "fisher"
    scenario.scenario = "svlbi"
    for kind in ("twin", "observation", "science"):
        with pytest.raises(PlannerError, match="ENGINE_SCENARIO_MISMATCH"):
            registry.resolve(kind, scenario)
    scenario.profile.twin = "soap"
    scenario.profile.observation = "visibility"
    scenario.profile.science = "image"
    for kind in ("twin", "observation", "science"):
        assert "svlbi" in registry.resolve(kind, scenario).spec.scenarios
    assert all(engine["scenarios"] for engine in registry.describe())


@pytest.mark.parametrize("scheduler", ["gds", "antenna_windows"])
def test_antenna_workflow_never_imports_spacecraft_resources(scheduler):
    """Проверка отдельным процессом исключает влияние уже импортированных тестами modules."""
    script = """
import sys
from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import MissionProject
from fixtures.antenna import demo_intent
project = MissionProject(name='isolation')
intent = demo_intent(scan_count=4)
intent.scenario.profile.scheduler = sys.argv[1]
intent.scenario.config['antenna_windows'] = {'window_duration_s': 120.}
project.add_item(intent)
assert MissionPlanner(project).evaluate(intent).feasible
assert 'mission_planner.plugins.twin.spacecraft.spacecraft_resources' not in sys.modules
assert 'mission_planner.plugins.twin.spacecraft._resource_core' not in sys.modules
assert 'ariadna' not in sys.modules
"""
    from pathlib import Path
    import mission_planner
    environment = dict(os.environ, PYTHONPATH=os.pathsep.join((str(Path(mission_planner.__file__).resolve().parents[1]), str(Path(__file__).resolve().parents[1]))))
    result = subprocess.run([sys.executable, "-c", script, scheduler], capture_output=True, text=True, env=environment, timeout=30)
    assert result.returncode == 0, result.stderr
