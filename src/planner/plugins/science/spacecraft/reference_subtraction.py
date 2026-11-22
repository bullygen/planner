"""Paired total-power measurements from the same receiver band.

One recorded OFF can be used by several ON integrations. Rows are selected
after L3 exposure, data-loss and delivery masks. Each difference estimates
the ON target's flux relative to the named reference target.
"""

from collections import defaultdict

import numpy as np

from planner.errors import PlannerError


def pair_rows(pairs, goals, rows, raw_parameters):
    """Resolve declared ON/OFF bindings against the actual usable L3 rows."""
    rows_by_goal = defaultdict(list)
    for i, row in enumerate(rows):
        rows_by_goal[row['goal_id'], row['band']].append(i)
    on_keys = {(p['on_goal'], p['band']) for p in pairs}
    off_keys = {(p['off_goal'], p['band']) for p in pairs}
    if len(on_keys) != len(pairs) or on_keys & off_keys:
        raise PlannerError('RADIOMETER_CONFIG_INVALID', 'Для ON нужна одна пара на полосу. Роли ON и OFF должны быть раздельны.')

    parameters, indices = [], {}
    selected, excluded = [], []
    for pair in pairs:
        on_goal, off_goal, band = pair['on_goal'], pair['off_goal'], pair['band']
        if on_goal not in goals or off_goal not in goals:
            raise PlannerError('RADIOMETER_CONFIG_INVALID', 'Цели ON и OFF должны присутствовать в программе', pair=pair)
        target, reference = goals[on_goal].target_id, goals[off_goal].target_id
        if target == reference or any(band not in (goals[g].parameters.get('bands') or []) for g in (on_goal, off_goal)):
            raise PlannerError('RADIOMETER_CONFIG_INVALID', 'Нужны разные направления и одна общая полоса ON/OFF', pair=pair)
        if (target, band) not in raw_parameters or (reference, band) not in raw_parameters:
            raise PlannerError('RADIOMETER_CONFIG_INVALID', 'Для обоих направлений нужна модель потока в выбранной полосе', pair=pair)
        key = target, reference, band
        if key not in indices:
            indices[key] = len(parameters)
            parameters.append({'target_id': target, 'reference_target_id': reference, 'band': band})
        on_rows, off_rows = rows_by_goal[on_goal, band], rows_by_goal[off_goal, band]
        if len(off_rows) > 1:
            raise PlannerError('RADIOMETER_CONFIG_INVALID', 'У выбранной цели OFF несколько экспозиций в полосе', pair=pair)
        if not on_rows or not off_rows:
            excluded.append({**pair, 'reason': 'on_unavailable' if not on_rows else 'off_unavailable'})
            continue

        j = off_rows[0]
        for i in on_rows:
            selected.append((i, j, indices[key]))
    return parameters, selected, excluded


def subtract(pairs, goals, rows, arrays, covariance):
    raw_parameters = {(p['target_id'], p['band']): value
                      for p, value in zip(arrays['parameter_names'], arrays['truth'], strict=True)}
    parameters, bindings, excluded = pair_rows(pairs, goals, rows, raw_parameters)
    truth = []
    for param in parameters:
        a = raw_parameters[param['target_id'], param['band']]
        b = raw_parameters[param['reference_target_id'], param['band']]
        truth.append(None if a is None or b is None else a - b)
    selected = []
    for i, j, index in bindings:
        obs, ref = rows[i], rows[j]
        selected.append({**obs, 'reference_observation_id': ref['observation_id'], 'reference_goal_id': ref['goal_id'],
            'reference_target_id': ref['target_id'], 'reference_exposure_s': ref['exposure_s'],
            'reference_usable_intervals_s': ref['usable_intervals_s'], 'parameter_index': index,
            'on_thermal_sigma_jy': obs['thermal_sigma_jy'], 'off_thermal_sigma_jy': ref['thermal_sigma_jy'],
            'thermal_sigma_jy': float(np.hypot(obs['thermal_sigma_jy'], ref['thermal_sigma_jy'])),
            'flux_measurement_jy': obs['flux_measurement_jy'] - ref['flux_measurement_jy']})

    # M has just two non-zero entries (+1, -1) per output. Index the four
    # terms of M C M^T to retain raw correlations without a dense M.
    on = np.asarray([i for i, _, _ in bindings], dtype=int)
    off = np.asarray([j for _, j, _ in bindings], dtype=int)
    cov = covariance[np.ix_(on, on)] + covariance[np.ix_(off, off)]
    cross = covariance[np.ix_(on, off)]
    cov -= cross + cross.T
    design = np.zeros((len(selected), len(parameters)))
    for i, row in enumerate(selected):
        design[i, row['parameter_index']] = 1.
    raw_data = {'records': rows, 'covariance': arrays['covariance'], 'parameter_names': arrays['parameter_names'],
                'excluded': arrays['excluded'], 'unknown_parameters': arrays['unknown_parameters']}
    return selected, {**arrays, 'raw_observations': raw_data, 'observable': 'on_minus_off_flux_density',
        'design': design.tolist(), 'covariance': cov.tolist(), 'measurements': [r['flux_measurement_jy'] for r in selected],
        'truth': truth, 'parameter_names': parameters, 'parameter_scales': [1.] * len(parameters),
        'excluded': excluded, 'unknown_parameters': [p for p, v in zip(parameters, truth, strict=True) if v is None]}
