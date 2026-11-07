"""§38 training: Spearman и калибровка L1/L2 на закреплённых measured holdouts.

Только сохранённые labels соответствующего сценария; L3/L4 повторно не
вызываются. SQLite хранит predictions по одному episode; полный dataset в RAM
не собирается. SciPy считает ранги одной family/метрики за раз внутри квоты.
"""

import json
import math
import sqlite3
from collections import defaultdict

import numpy as np
from scipy.stats import spearmanr

from mission_planner.errors import PlannerError
from mission_planner.plugins.training.core.storage import by_role, iter_records, publish_records, read_json
from mission_planner.plugins.training.graph_transformer.data.production import control_progress, restore_plan
from mission_planner.storage.local_project_store import digest

PROBABILITIES = {"p_structural_feasible": "structural_feasible", "p_simulation_success": "simulation_success"}


def diagnostic_configuration(configuration):
    """Квоты и bins фиксируются до просмотра результатов, вместе с benchmark config."""
    options = configuration.get("diagnostics", {})
    quotas = options.get("max_episodes_per_split", {key: configuration["max_ranking_pairs"] for key in ("test", "ood_test")})
    bins = options.get("calibration_bins", [index / 10 for index in range(11)])
    if (not isinstance(quotas, dict) or set(quotas) != {"test", "ood_test"}
            or any(type(value) is not int or not 1 <= value <= 100000 for value in quotas.values())
            or not isinstance(bins, list) or len(bins) < 2
            or any(type(value) not in (int, float) or not math.isfinite(value) for value in bins)
            or bins[0] != 0 or bins[-1] != 1 or any(a >= b for a, b in zip(bins, bins[1:]))):
        raise PlannerError("BENCHMARK_DIAGNOSTICS_INVALID", "Нужны test/OOD quotas и возрастающие calibration bins от 0 до 1")
    return {"max_episodes_per_split": dict(quotas), "calibration_bins": list(bins)}


class Calibration:
    """Binary Brier и reliability bins: mean(p), fraction(y=1), без выдуманного CI."""

    def __init__(self, bins):
        self.bins = bins
        self.counts = np.zeros(len(bins) - 1, dtype=np.int64)
        self.probabilities = np.zeros(len(bins) - 1)
        self.positives = np.zeros(len(bins) - 1)
        self.squared_error = 0.

    def add(self, probability, observed):
        if type(observed) is not bool or type(probability) not in (int, float) or not math.isfinite(probability) or not 0 <= probability <= 1:
            raise PlannerError("BENCHMARK_PREDICTION_INVALID", "Нужны конечная вероятность [0,1] и измеренный bool label")
        index = min(len(self.counts) - 1, int(np.searchsorted(self.bins, probability, side="right")) - 1)
        self.counts[index] += 1
        self.probabilities[index] += probability
        self.positives[index] += observed
        self.squared_error += (probability - observed) ** 2

    def result(self):
        count = int(self.counts.sum())
        return {"episodes": count, "positive_labels": int(self.positives.sum()),
                "brier": self.squared_error / count if count else None,
                "bins": [{"lower": self.bins[i], "upper": self.bins[i + 1], "count": int(n),
                          "mean_predicted": float(self.probabilities[i] / n) if n else None,
                          "fraction_positive": float(self.positives[i] / n) if n else None}
                         for i, n in enumerate(self.counts)],
                "scope": "descriptive_episode_frequencies; dependence_inside_family_not_ignored_for_inference"}


def rank_summary(predicted, observed):
    """Spearman rho по полным измеренным парам; constant/малый ряд не становится 0."""
    x, y = np.asarray(predicted, dtype=float), np.asarray(observed, dtype=float)
    if x.shape != y.shape or x.ndim != 1 or not np.isfinite(x).all() or not np.isfinite(y).all():
        raise PlannerError("BENCHMARK_PREDICTION_INVALID", "Некорректные measured/predicted пары")
    reason = "fewer_than_two_pairs" if len(x) < 2 else "constant_series" if len(np.unique(x)) < 2 or len(np.unique(y)) < 2 else None
    return {"pairs": len(x), "spearman_rho": float(spearmanr(x, y).statistic) if reason is None else None, "unavailable_reason": reason}


def _rows(database, where="", parameters=()):
    for encoded, checksum in database.execute("SELECT payload,sha256 FROM samples " + where, parameters):
        value = json.loads(encoded)
        if digest(value) != checksum:
            raise PlannerError("CACHE_CORRUPTED", "Изменены сохранённые diagnostic predictions")
        yield value


def summarize(database, bins, metric_names, confidence):
    """Одна family и одна regression head за раз; bins накапливаются потоком."""
    from mission_planner.plugins.training.graph_transformer.evaluation.benchmark import family_interval
    result = {}
    for split in ("test", "ood_test"):
        calibration = {key: Calibration(bins) for key in PROBABILITIES}
        family_brier = {key: [] for key in PROBABILITIES}
        ranks, sizes, counts = {}, {}, defaultdict(int)
        families = [row[0] for row in database.execute("SELECT DISTINCT family FROM samples WHERE split=? ORDER BY family", (split,))]
        for family in families:
            local = {key: Calibration(bins) for key in PROBABILITIES}
            for row in _rows(database, "WHERE split=? AND family=?", (split, family)):
                counts["episodes"] += 1
                counts["ood_detected"] += int(row["ood"]["detected"])
                size = sizes.setdefault(str(row["n_goals"]), {"episodes": 0, "ood_detected": 0, "predicted": 0})
                size["episodes"] += 1
                size["ood_detected"] += int(row["ood"]["detected"])
                if row["prediction"] is None:
                    continue
                counts["predicted"] += 1
                size["predicted"] += 1
                for key, label in PROBABILITIES.items():
                    if row[label] is not None and row['prediction'][key] is not None:
                        calibration[key].add(row["prediction"][key], row[label])
                        local[key].add(row["prediction"][key], row[label])
            for key in PROBABILITIES:
                value = local[key].result()["brier"]
                if value is not None:
                    family_brier[key].append(value)
            ranks[family] = {}
            for metric in metric_names:
                pairs = ((row["prediction"]["metrics"][metric], row["measured"][metric])
                         for row in _rows(database, "WHERE split=? AND family=?", (split, family))
                         if row["prediction"] is not None and metric in row["prediction"]["metrics"] and metric in row["measured"])
                values = np.asarray(list(pairs), dtype=float).reshape((-1, 2))
                ranks[family][metric] = rank_summary(values[:, 0], values[:, 1])
        result[split] = {"counts": dict(counts), "families": len(families), "by_goal_count": sizes,
                        "calibration": {key: {**calibration[key].result(),
                            "family_brier_interval": family_interval(family_brier[key], confidence)} for key in PROBABILITIES},
                        "ranking_by_family": ranks,
                        "ranking_family_mean": {metric: family_interval([values[metric]["spearman_rho"] for values in ranks.values()
                            if values[metric]["spearman_rho"] is not None], confidence) for metric in metric_names}}
    return result


def evaluate_model_diagnostics(planner, bundle, dataset, configuration, *, directory):
    """Читать только test/OOD episodes; продолжение не повторяет сохранённый inference."""
    from mission_planner.plugins.training.graph_transformer.inference.engine import value_prediction
    options = diagnostic_configuration(configuration)
    role = "l1_values" if configuration.get("role") == "l1" else "l2_values"
    inference = configuration["learned_outer"] if role == "l1_values" else configuration["inference"]
    identity = digest({"dataset": dataset.manifest["dataset_id"], "weights": bundle.contract["weights_sha256"],
                       "role": role, "configuration": configuration})
    directory.mkdir(parents=True, exist_ok=True)
    database = sqlite3.connect(directory / ("diagnostics-" + identity[:24] + ".sqlite"))
    try:
        database.execute("PRAGMA cache_size=-2048")
        database.execute("CREATE TABLE IF NOT EXISTS samples (episode TEXT PRIMARY KEY, family TEXT, split TEXT, payload TEXT, sha256 TEXT)")
        database.execute("CREATE INDEX IF NOT EXISTS samples_group ON samples(split,family)")
        counts = defaultdict(int)
        for indexed in iter_records(planner, by_role(dataset, "episodes-index")):
            split = indexed["split"]
            if split not in options["max_episodes_per_split"] or counts[split] >= options["max_episodes_per_split"][split]:
                continue
            counts[split] += 1
            if database.execute("SELECT 1 FROM samples WHERE episode=?", (indexed["episode_id"],)).fetchone():
                continue
            control_progress(planner, stage="benchmark_model_diagnostics", completed=sum(counts.values()), split=split)
            episode = read_json(planner, indexed["reference"])
            if episode["split"] != split or episode["episode_id"] != indexed["episode_id"]:
                raise PlannerError("BENCHMARK_SPLIT_MISMATCH", "Index и episode имеют разные ID/split")
            record = read_json(planner, episode["plan_ref"])
            instance, intent, plan = restore_plan(planner, record)
            graph = instance["graph"]
            ood = bundle.ood(graph, range_tolerance=inference.get("ood_range_tolerance", 0.))
            prediction = None if ood["detected"] else value_prediction(bundle, intent, plan, graph, role=role, plugins=planner.registry.application_plugins())
            value = {"episode_id": episode["episode_id"], "family_id": episode["family_id"], "split": split,
                     "n_goals": len(graph["goal_ids"]), "n_nodes": len(graph["node_features"]), "ood": ood,
                     "prediction": prediction, "measured": episode["metrics"],
                     **{label: episode[label] for label in PROBABILITIES.values()}}
            database.execute("INSERT INTO samples VALUES (?,?,?,?,?)", (episode["episode_id"], episode["family_id"], split,
                             json.dumps(value, ensure_ascii=False, allow_nan=False), digest(value)))
            database.commit()
        metrics = summarize(database, options["calibration_bins"], bundle.contract["regression_heads"], configuration["confidence"])
        reference, count = publish_records(planner, "benchmark-model-predictions", _rows(database, "ORDER BY split,family,episode"))
        test = metrics["test"]
        covered = all(test["calibration"][key]["family_brier_interval"]["families"] >= configuration["minimum_test_families"] for key in PROBABILITIES)
        return {"schema": "model-diagnostics-1.0", "value_head": role, "configuration": options,
                "splits": metrics, "predictions_ref": reference.to_dict(), "episodes": count,
                "measured_test_family_coverage": covered,
                "interpretation": "holdout_descriptive_calibration_and_within_family_ranks; no_independent_episode_pvalues"}
    finally:
        database.close()
