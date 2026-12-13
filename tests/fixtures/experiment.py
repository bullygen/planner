"""Synthetic protocols and measured inputs shared by planner and app checks."""

from planner.plugins.experiment.runs.results import run_record
from tests.fixtures.antenna import demo_intent


def definition():
    return {"schema_version": "experiment-protocol-1.0", "protocol_id": "laboratory-study", "revision": 1,
        "parent_protocol_hash": None, "hypothesis": "Literal candidate reduces declared duration",
        "experiment_family": "laboratory", "scenario_id": "laboratory", "scientific_goal": "Contract fixture, not a physical claim",
        "baseline_methods": ["reference"], "methods": [{"method_id": name, "configuration": {}} for name in ("reference", "candidate")],
        "inputs": {"catalogue": None, "orbit": None, "ground_network": None, "cases": [
            {"case_id": name, "family_id": family, "split": "test", "snapshot": {"literal": i, "source_kind": "synthetic"}}
            for i, (name, family) in enumerate((("a1", "a"), ("a2", "a"), ("b1", "b")))]},
        "parameter_registry": {}, "decision_variables": [], "constraints": [],
        "uncertainty": {"seeds": [1, 2], "families": ["a", "b"], "failure_strata": [], "parameter_intervals": [],
                        "pairing": "deterministic_inputs", "independence_assumption": "Declared independent synthetic families"},
        "metrics": [{"metric_id": "duration", "label": "Duration", "definition": "Literal test duration, no simulated physics",
                     "unit": "s", "direction": "min", "scope": "science_evaluated", "kind": "science",
                     "required": True, "requires_identifiable": True}],
        "fidelity_policy": {"levels": ["scientific_model"], "required_checks": ["independent_check", "compute_budget"], "promotion_rules": []},
        "partitions": {"train": [], "validation": [], "test": ["a", "b"], "ood_test": [], "hidden_benchmark": []},
        "compute_budget": {"wall_time_s": 10., "cpu_time_s": 10., "cpu_count": 1, "rss_bytes": 1024**2,
                           "gpu_count": 0, "gpu_vram_bytes": 0, "simulator_calls": 0, "disk_bytes": 1024**2, "blas_threads": 1},
        "resume_policy": "restart_case", "aggregation": {"confidence": .95, "independent_unit": "family",
            "baseline_pairings": [{"baseline": "reference", "candidate": "candidate"}], "ablations": [],
            "plots": ["duration"], "failure_policy": "report_separately"},
        "artifact_policy": {"formats": ["csv", "json", "tex", "svg", "pdf", "png"], "retain_failure_cases": True, "plotting_code": True}}


def protocol_definition():
    value = definition()
    value.update(protocol_id='antenna-queue-contract', experiment_family='intent_evaluation', scenario_id='antennaarray',
        hypothesis='An already feasible small case is unaffected by an unused repair allowance',
        scientific_goal='Pipeline contract with declared synthetic antenna inputs, not mission validation')
    # Два последовательных наблюдения достаточны для проверки сохранённого
    # плана, физического исполнения и привязки receipt. Масштаб поиска
    # проверяется отдельно; бюджет этого контрактного теста остаётся 30 s.
    intent = demo_intent(scan_count=2)
    value['inputs']['cases'] = [{'case_id': 'small', 'family_id': 'synthetic-family', 'split': 'test',
                                'snapshot': {'intent': intent.to_dict()}}]
    value['uncertainty'].update(seeds=[17], families=['synthetic-family'])
    value['partitions']['test'] = ['synthetic-family']
    value['methods'] = [{'method_id': name, 'configuration': {'scheduler': 'gds', 'repair_limit': repairs,
                         'gds': {'iterations': 4, 'restarts': 1, 'repair_steps': 8}}}
                        for name, repairs in [('reference', 0), ('candidate', 1)]]
    value['metrics'] = [
        {'metric_id': 'objective:scheduled_time', 'label': 'Scheduled scan time', 'definition': 'Total scheduled science-scan duration after L2/L3 validation',
         'unit': 's', 'direction': 'max', 'scope': 'model_feasible', 'kind': 'engineering', 'required': True, 'requires_identifiable': False},
        {'metric_id': 'compute:wall_time_s', 'label': 'Worker wall time', 'definition': 'Complete worker process lifetime',
         'unit': 's', 'direction': 'min', 'scope': 'structural', 'kind': 'compute', 'required': True, 'requires_identifiable': False}]
    value['aggregation']['plots'] = ['objective:scheduled_time']
    value['fidelity_policy']['required_checks'] = ['structural', 'dynamics', 'compute_budget']
    value['compute_budget'].update(wall_time_s=30., cpu_time_s=30., rss_bytes=512 * 1024**2, disk_bytes=16 * 1024**2)
    value['artifact_policy']['formats'] = ['json', 'csv']
    return value


def observation(protocol, case_id="a1", method_id="reference", seed=1, *, value=10., unit="s", **changes):
    case = next(row for row in protocol.to_dict()["inputs"]["cases"] if row["case_id"] == case_id)
    values = {"case_id": case_id, "method_id": method_id, "seed": seed, "observed_input_hash": case["input_hash"],
        "status": "VALID", "metrics": {"duration": {"value": value, "unit": unit,
            "source_ref": "literal-fixture", "identifiable": True}}, "verified_scopes": ["science_evaluated"],
        "checks": {"independent_check": {"status": "VALID", "source_ref": "literal-check"}},
        "resource_usage": {"wall_time_s": 1., "cpu_time_s": .1, "peak_rss_bytes": 1024,
                           "peak_gpu_vram_bytes": 0, "simulator_calls": 0, "disk_bytes": 1024},
        "provenance": {"source_kind": "synthetic", "model_identity": "literal-model-v1", "hardware_identity": "fixture"}}
    values.update(changes)
    return run_record(protocol, **values)
