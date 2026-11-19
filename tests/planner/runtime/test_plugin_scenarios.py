"""Сценарные границы плагинов: явное описание и запрет несовместимого профиля."""

import os
import subprocess
import sys

import pytest

from planner.runtime.registry import default_registry
from planner.errors import PlannerError
from tests.planner.fixtures.antenna import demo_intent


def test_shared_registry_keeps_learned_engines_bound_to_each_project():
    """Повторное создание Python workflow не мутирует registry или ссылки другого project."""
    from planner import MissionPlanner
    from planner.domain import MissionProject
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
    script = "\nimport sys\nfrom planner import MissionPlanner\nfrom planner.domain import MissionProject\nfrom tests.planner.fixtures.antenna import demo_intent\nproject = MissionProject(name='isolation')\nintent = demo_intent(scan_count=4)\nintent.scenario.profile.scheduler = sys.argv[1]\nintent.scenario.config['antenna_windows'] = {'window_duration_s': 120.}\nproject.add_item(intent)\nassert MissionPlanner(project).evaluate(intent).feasible\nassert 'planner.plugins.twin.spacecraft.spacecraft_resources' not in sys.modules\nassert 'planner.plugins.twin.spacecraft._resource_core' not in sys.modules\nassert 'ariadna' not in sys.modules\n"
    from pathlib import Path
    import planner
    environment = dict(os.environ, PYTHONPATH=os.pathsep.join((str(Path(planner.__file__).resolve().parents[1]), str(Path(__file__).resolve().parents[1]))))
    result = subprocess.run([sys.executable, "-c", script, scheduler], capture_output=True, text=True, env=environment, timeout=30)
    assert result.returncode == 0, result.stderr
