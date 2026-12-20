"""W07: замороженные данные, family-level CI и отрицательные исходы; без научных jobs."""

from copy import deepcopy

import pytest

from planner.domain import DataProduct
from planner.errors import PlannerError
from planner.plugins.experiment.runs.results import compare_runs, read_run, run_product, validate_run
from planner.plugins.experiment.experiments import ExperimentProtocol, protocol_product, read_protocol
from tests.fixtures.experiment import definition, observation
from planner.storage.local_project_store import digest


def test_protocol_roundtrip_hash_and_revision_are_immutable():
    source = definition(); original = deepcopy(source)
    protocol = ExperimentProtocol.from_dict(source)
    assert source == original
    assert read_protocol(protocol_product(protocol)) == protocol
    exported = protocol.to_dict(); exported["inputs"]["cases"][0]["snapshot"]["literal"] = 999
    assert protocol.to_dict()["inputs"]["cases"][0]["snapshot"]["literal"] == 0
    with pytest.raises(PlannerError, match="EXPERIMENT_INPUT_CHANGED"):
        ExperimentProtocol.from_dict(exported)
    modified = protocol.to_dict(); modified["hypothesis"] = "A different question after viewing results"
    with pytest.raises(PlannerError, match="EXPERIMENT_PROTOCOL_CHANGED"):
        ExperimentProtocol.from_dict(modified)
    revised = protocol.revised(hypothesis=modified["hypothesis"])
    assert revised.content_hash != protocol.content_hash
    assert revised.to_dict()["revision"] == 2 and revised.to_dict()["parent_protocol_hash"] == protocol.content_hash


@pytest.mark.parametrize("change,code", [
    ("methods", "0411_EXPERIMENT_METHOD_INVALID"), ("metric_unit", "1608_UNIT_INVALID"),
    ("split", "0427_EXPERIMENT_SPLIT_LEAKAGE"), ("duplicate_input", "0427_EXPERIMENT_SPLIT_LEAKAGE"),
    ("seed", "0426_EXPERIMENT_SEED_INVALID"), ("pmf", "0429_EXPERIMENT_UNCERTAINTY_INVALID"),
    ("threads", "0404_EXPERIMENT_BUDGET_INVALID"), ("gpu", "0404_EXPERIMENT_BUDGET_INVALID"),
    ("fractional_bytes", "0404_EXPERIMENT_BUDGET_INVALID"), ("scope", "0415_EXPERIMENT_PROTOCOL_INVALID"),
])
def test_invalid_protocol_is_rejected_before_execution(change, code):
    value = definition()
    if change == "methods": value["methods"][1]["method_id"] = "reference"
    elif change == "metric_unit": value["metrics"][0]["unit"] = "not-a-unit"
    elif change == "split": value["partitions"]["train"] = ["a"]
    elif change == "duplicate_input": value["inputs"]["cases"][2]["snapshot"] = deepcopy(value["inputs"]["cases"][0]["snapshot"])
    elif change == "seed": value["uncertainty"]["seeds"] = [1, 1]
    elif change == "pmf": value["uncertainty"]["failure_strata"] = [{"stratum_id": "fault", "changes": [], "probability": 1., "source_ref": None}]
    elif change == "threads": value["compute_budget"]["blas_threads"] = 2
    elif change == "gpu": value["compute_budget"]["gpu_vram_bytes"] = 100
    elif change == "fractional_bytes": value["compute_budget"]["rss_bytes"] = 1024.0
    else: value["metrics"][0]["scope"] = "hardware_certified"
    with pytest.raises(PlannerError, match=code):
        ExperimentProtocol.from_dict(value)


def test_deterministic_strata_do_not_invent_probabilities():
    value = definition()
    value["uncertainty"]["failure_strata"] = [{"stratum_id": "fault", "changes": [], "probability": None, "source_ref": None}]
    assert ExperimentProtocol.from_dict(value).to_dict()["uncertainty"]["failure_strata"][0]["probability"] is None


def test_result_units_original_measurement_and_hash_survive_roundtrip():
    protocol = ExperimentProtocol.from_dict(definition())
    record = observation(protocol, value=1200., unit="ms")
    assert record["status"] == "VALID"
    assert record["metrics"]["duration"]["value"] == pytest.approx(1.2)
    assert record["metrics"]["duration"]["source_value"] == 1200.
    assert read_run(protocol, run_product(protocol, record)) == record
    modified = deepcopy(record); modified["metrics"]["duration"]["value"] = 0.
    with pytest.raises(PlannerError, match="EXPERIMENT_RESULT_CHANGED"):
        validate_run(protocol, modified)
    modified["record_hash"] = digest({key: val for key, val in modified.items() if key != "record_hash"})
    with pytest.raises(PlannerError, match="EXPERIMENT_RESULT_CHANGED"):
        validate_run(protocol, modified)


@pytest.mark.parametrize("change", ["missing", "rank", "prediction", "scope", "usage"])
def test_unknown_cannot_become_zero_or_valid(change):
    protocol = ExperimentProtocol.from_dict(definition())
    values = {}
    if change == "missing": values["metrics"] = {}
    elif change == "rank": values["metrics"] = {"duration": {"value": 4., "unit": "s", "source_ref": "fixture", "identifiable": False}}
    elif change == "prediction": values["metrics"] = {"duration": {"value": 4., "unit": "s", "source_ref": "fixture", "identifiable": True, "predicted": True}}
    elif change == "scope": values["verified_scopes"] = ["model_feasible"]
    else: values["resource_usage"] = {key: None for key in ("wall_time_s", "cpu_time_s", "peak_rss_bytes", "peak_gpu_vram_bytes", "simulator_calls", "disk_bytes")}
    record = observation(protocol, **values)
    assert record["status"] == "UNKNOWN"
    if change != "usage": assert record["metrics"]["duration"]["value"] is None
    assert validate_run(protocol, record) == record


def test_resource_budget_is_checked_from_measurement_not_claimed_check():
    protocol = ExperimentProtocol.from_dict(definition())
    usage = observation(protocol)["resource_usage"]
    usage["simulator_calls"] = 1
    result = observation(protocol, resource_usage=usage)
    assert result["status"] == "INVALID"
    assert result["checks"]["compute_budget"]["exceeded"] == ["simulator_calls"]


def test_pairing_uses_family_means_not_correlated_repeats():
    protocol = ExperimentProtocol.from_dict(definition())
    records = []
    for case, improvement in (("a1", 1.), ("a2", 3.), ("b1", 5.)):
        for seed in (1, 2):
            records.extend([observation(protocol, case, "reference", seed),
                            observation(protocol, case, "candidate", seed, value=10. - improvement)])
    from unittest.mock import patch
    from planner.plugins.experiment import experiments
    fresh = ExperimentProtocol.from_dict(protocol.to_dict())
    with patch.object(experiments, "MetricDefinition", wraps=experiments.MetricDefinition) as metric:
        analysis = compare_runs(fresh, records)
        assert metric.call_count <= 1
    comparison = analysis["comparisons"][0]
    assert analysis["matrix_complete"]
    assert comparison["complete_pairs"] == comparison["expected_pairs"] == 6
    assert comparison["improvement"]["families"] == 2
    assert comparison["improvement"]["mean"] == pytest.approx(3.5)  # family a: 2, family b: 5
    assert not analysis["research_conclusion_supported"] and not analysis["manuscript_ready"]
    with pytest.raises(PlannerError, match="EXPERIMENT_DUPLICATE_RUN"):
        compare_runs(protocol, records + [records[0]])


def test_invalid_and_incomparable_runs_remain_visible_without_conditioned_success():
    protocol = ExperimentProtocol.from_dict(definition())
    baseline = observation(protocol)
    candidate = observation(protocol, method_id="candidate", status="INVALID")
    analysis = compare_runs(protocol, [baseline, candidate])
    result = analysis["comparisons"][0]
    assert analysis["run_status_counts"] == {"VALID": 1, "INVALID": 1}
    assert result["complete_pairs"] == 0 and result["improvement"]["mean"] is None
    assert result["excluded"] == {"run_not_valid": 1, "missing_run": 5}
    assert result["conditional_on_joint_validity"]
    candidate = observation(protocol, method_id="candidate", provenance={"model_identity": "different-model"})
    assert compare_runs(protocol, [baseline, candidate])["comparisons"][0]["excluded"]["model_not_comparable"] == 1


def test_readers_reject_weakened_user_schema_and_foreign_protocol():
    protocol = ExperimentProtocol.from_dict(definition())
    product = protocol_product(protocol)
    raw = product.to_dict(); raw["data_schema"] = {}; raw["data"]["hypothesis"] = "tampered"
    with pytest.raises(PlannerError, match="EXPERIMENT_PROTOCOL_CHANGED"):
        read_protocol(DataProduct.from_dict(raw))
    with pytest.raises(PlannerError, match="EXPERIMENT_RESULT_CHANGED"):
        validate_run(protocol.revised(hypothesis="new"), observation(protocol))


def test_extreme_finite_values_do_not_silently_produce_infinite_statistics():
    from planner.physics.statistics.statistics import family_interval
    result = family_interval([1e308, 1e308], .95)
    assert result["mean"] == 1e308 and result["interval"] == [1e308, 1e308]
    result = family_interval([-1e308, 1e308], .95)
    assert result["mean"] == 0. and result["interval"] is None
    assert result["interval_unavailable_reason"] == "numeric_range_exceeded"
    protocol = ExperimentProtocol.from_dict(definition())
    report = compare_runs(protocol, [observation(protocol, value=-1e308),
                                    observation(protocol, method_id="candidate", value=1e308)])
    assert report["comparisons"][0]["excluded"]["numeric_range_exceeded"] == 1


def test_missing_metric_cannot_hide_behind_a_recomputed_hash():
    protocol = ExperimentProtocol.from_dict(definition())
    record = observation(protocol); record["metrics"].clear()
    record["record_hash"] = digest({key: value for key, value in record.items() if key != "record_hash"})
    with pytest.raises(PlannerError, match="EXPERIMENT_METRIC_INVALID"):
        validate_run(protocol, record)


def test_publish_validated_protocol_only_rechecks_on_read(monkeypatch):
    from unittest.mock import Mock
    from planner.plugins.experiment import experiments

    check = Mock(wraps=experiments._validated)
    monkeypatch.setattr(experiments, "_validated", check)
    protocol = ExperimentProtocol.from_dict(definition())
    product = protocol_product(protocol)
    assert check.call_count == 1
    product.data["hypothesis"] = "Changed after publication"
    with pytest.raises(PlannerError, match="EXPERIMENT_PROTOCOL_CHANGED"):
        read_protocol(product)
    assert check.call_count == 2
