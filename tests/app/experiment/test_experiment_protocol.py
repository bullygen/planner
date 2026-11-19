"""W07: замороженные данные, family-level CI и отрицательные исходы; без научных jobs."""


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

__test__ = False
