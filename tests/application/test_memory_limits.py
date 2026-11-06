"""Малые проверки сериализации и отказа до выделения памяти; без нагрузки."""

import hashlib

import pytest

from mission_planner.errors import PlannerError
from mission_planner.plugins.science.antenna.antenna_memory import require_eop_memory
from mission_planner.storage.local_project_store import atomic_json, digest, iter_json_bytes, json_bytes


def test_streamed_json_preserves_canonical_bytes_and_digest(tmp_path):
    value = {"язык": "русский", "values": [0., -0., 1e-30, 1e30, None, True, {"b": 2, "a": [3]}]}
    expected = json_bytes(value)
    assert b''.join(iter_json_bytes(value)) == expected
    assert digest(value) == hashlib.sha256(expected).hexdigest()
    destination = tmp_path / "record.json"
    atomic_json(destination, value)
    assert destination.read_bytes() == expected


def test_invalid_stream_preserves_previous_file_and_removes_temporary(tmp_path):
    destination = tmp_path / "record.json"
    atomic_json(destination, {"previous": True})
    before = destination.read_bytes()
    with pytest.raises(ValueError):
        atomic_json(destination, {"invalid": float('nan')})
    assert destination.read_bytes() == before
    assert sorted(p.name for p in tmp_path.iterdir()) == ["record.json"]


def test_covariance_preflight_uses_counts_without_allocating_matrix():
    small = require_eop_memory(6, [4, 4, 4], 10, {})
    full = require_eop_memory(6, [4, 4, 4], 10, {"retain_noise_components": True})
    assert 0 < small["estimated_bytes"] < full["estimated_bytes"] < 512 * 1024**2
    with pytest.raises(PlannerError, match="SCIENCE_MEMORY_BUDGET"):
        require_eop_memory(10**9, [10**9] * 3, 10, {})  # Только целочисленная арифметика.


@pytest.mark.parametrize("config", [{"memory_budget_bytes": -1}, {"retain_noise_components": "yes"}])
def test_invalid_memory_budget_rejected(config):
    with pytest.raises(PlannerError, match="SCIENCE_MEMORY_CONFIG"):
        require_eop_memory(1, [1], 3, config)


def test_diagnostic_retention_does_not_change_six_by_six_covariance():
    """Только генератор на шести строках: нет GDS, L3, суток или каталога."""
    import numpy as np
    from mission_planner.domain import Action, DynamicConstraintFeedback, ScheduleCandidate, TwinRunResult
    from mission_planner.plugins.science.astrometry.antennaarray import EopObservationEngine
    from mission_planner.scenarios.antenna.antennaarray import demo_intent
    intent = demo_intent(scan_count=2)
    actions = [Action(name=g.name, goal_id=g.name, kind=g.kind, target_id=g.target_id,
                      start_s=g.windows[0].start_s, duration_s=g.duration_s, resources=g.resources)
               for g in intent.goals.get_items()]
    plan = ScheduleCandidate(name="six-row-input", scenario=intent.scenario, goals=intent.goals, actions=actions)
    execution = TwinRunResult(name="provided-mask", schedule=plan, success=True, executed_actions=actions,
                              feedback=DynamicConstraintFeedback(name="fixture"))
    engine = EopObservationEngine()
    compact = engine.generate(execution)
    execution.schedule.scenario.config["science"]["retain_noise_components"] = True
    complete = engine.generate(execution)
    for field in ("covariance", "design", "residual"):
        np.testing.assert_array_equal(compact.arrays[field], complete.arrays[field])
    for key, component in compact.arrays["noise_components"].items():
        np.testing.assert_array_equal(component["clock_variance_s2"],
            np.diag(complete.arrays["noise_components"][key]["clock_covariance_s2"]))
    execution.schedule.scenario.config["science"]["memory_budget_bytes"] = 1
    with pytest.raises(PlannerError, match="SCIENCE_MEMORY_BUDGET"):
        engine.generate(execution)
