"""Training §§29/36: общий value/ranking для optimizer и публичного L1 запроса.

Только внешние masks/teacher проверяют структуру; predictions не являются
измеренными objectives. Истинный archive передаётся отдельно от прогнозов.
"""

import numpy as np
from pymoo.operators.survival.rank_and_crowding.metrics import calc_crowding_distance
from pymoo.util.nds.non_dominated_sorting import NonDominatedSorting

from mission_planner.errors import PlannerError
from mission_planner.plugins.training.graph_transformer.data.production import control_progress
from mission_planner.plugins.training.graph_transformer.environment.teachers import (
    prepare_teacher,
    run_teacher,
)
from mission_planner.plugins.training.graph_transformer.model.graph import build_graph


def preference_vector(preferences, objective_specs):
    """Явные веса в обратных единицах objectives; None сохраняет crowding."""
    import math
    if preferences is None:
        return None
    names = [spec['name'] for spec in objective_specs]
    try:
        valid = (isinstance(preferences, dict) and bool(preferences) and set(preferences) <= set(names)
                 and all(type(value) in (int, float) and math.isfinite(value) and value >= 0 for value in preferences.values())
                 and any(preferences.values()))
    except OverflowError:
        valid = False
    if not valid:
        raise PlannerError('MODEL_PREFERENCE_REQUIRED', 'Задайте конечные неотрицательные веса известных objectives')
    return [preferences.get(name, 0.) for name in names]


def rank_predictions(scores, eligible, archive=(), preferences=None):
    """pymoo fronts/crowding, либо явные предпочтения внутри каждого front.

    Archive влияет на fronts/diversity, но его элементы никогда не выдаются
    как новые proposals. Все координаты здесь уже направлены на минимизацию.
    """
    if not scores:
        return []
    matrix = np.asarray([*scores, *archive], dtype=float)
    if matrix.ndim != 2 or not np.isfinite(matrix).all():
        raise PlannerError('MODEL_PREDICTION_INVALID', 'Для ранжирования нужны конечные векторы одной размерности')
    ranked = []
    for front in NonDominatedSorting().do(matrix):
        if preferences is None:
            values = -calc_crowding_distance(matrix[front])
        else:
            with np.errstate(over='ignore', invalid='ignore'):
                values = matrix[front] @ np.asarray(preferences, dtype=float)
            if not np.isfinite(values).all():
                raise PlannerError('MODEL_PREDICTION_INVALID', 'Переполнение заданных objective preferences')
        ranked.extend(eligible[int(front[local])] for local in np.argsort(values, kind='stable')
                      if int(front[local]) < len(eligible))
    return ranked


def screen_candidates(planner, bundle, candidates, count, *, total, seed, generation, configuration,
                      objective_specs, archive=(), preferences=None):
    """Последовательный проход: число intent/graph/plan в RAM не растёт с pool."""
    from mission_planner.plugins.training.graph_transformer.inference.engine import value_prediction
    eligible, scores, records = [], [], []
    tolerance = configuration.get('ood_range_tolerance', 0.)
    for index, candidate in enumerate(candidates):
        control_progress(planner, stage='l1_value_screening', generation=generation, completed=index, total=total)
        graph = build_graph(candidate, plugins=planner.registry.application_plugins())
        maximum = configuration.get('max_nodes')
        if maximum is not None and len(graph['node_features']) > maximum:
            raise PlannerError('INFERENCE_BUDGET', 'Graph кандидата превышает max_nodes')
        ood = bundle.ood(graph, range_tolerance=tolerance)
        record = {'index': index, 'ood': ood, 'structural_feasible': None, 'prediction': None}
        reason = 'L1_CANDIDATE_OOD' if ood['detected'] else None
        if not reason:
            prepared, metadata = prepare_teacher(planner, candidate, seed=candidate.seed, physical_checks=False)
            plan = run_teacher(prepared)
            record['teacher'] = metadata
            record['structural_feasible'] = plan.status == 'FEASIBLE'
            if plan.status == 'FEASIBLE':
                try:
                    prediction = value_prediction(bundle, candidate, plan, graph, role='l1_values',
                                                  plugins=planner.registry.application_plugins())
                    metrics = prediction.get('metrics') if isinstance(prediction, dict) else None
                    if (not isinstance(metrics, dict) or any(type(metrics.get('objective:' + spec['name'])) not in (int, float)
                            or not np.isfinite(metrics['objective:' + spec['name']]) for spec in objective_specs)):
                        raise PlannerError('MODEL_PREDICTION_INVALID', 'Нужны конечные прогнозы всех objectives L1')
                except PlannerError as error:
                    if error.code not in ('MODEL_INFERENCE_FAILED', 'MODEL_PREDICTION_INVALID'):
                        raise
                    reason = error.code
                if not reason:
                    record['prediction'] = prediction
                    eligible.append(index)
                    scores.append([metrics['objective:' + spec['name']] * (1 if spec['direction'] == 'min' else -1)
                                   for spec in objective_specs])
        records.append(record)
        if reason:
            return None, {'fallback_reason': reason, 'screening': records, 'generation': generation}
    if len(records) != total:
        raise PlannerError('OUTER_SELECTION_INVALID', 'Число кандидатов изменилось во время отбора')
    try:
        ranked = rank_predictions(scores, eligible, archive, preferences)
    except PlannerError as error:
        if error.code != 'MODEL_PREDICTION_INVALID':
            raise
        return None, {'fallback_reason': error.code, 'screening': records, 'generation': generation}
    exploit = max(0, count - int(np.ceil(count * configuration['exploration_fraction'])))
    selected = ranked[:exploit]
    used = set(selected)
    remaining = [index for index in range(total) if index not in used]
    rng = np.random.default_rng(seed + generation)
    selected.extend(int(index) for index in rng.choice(remaining, size=count-len(selected), replace=False))
    return selected, {'screening': records, 'selected_indices': selected, 'generation': generation,
                      'exploration_count': count - min(exploit, len(ranked))}
