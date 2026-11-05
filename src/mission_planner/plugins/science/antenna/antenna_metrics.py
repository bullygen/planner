"""Антенная сеть: темп выполненных наблюдений и накопление информации ПВЗ.

Это отдельные размерные показатели, не произвольная сумма качества. Prefix GLS
сохраняет полную covariance задержек, в том числе межстанционные корреляции.
"""

import math

import numpy as np
from scipy.linalg import cho_factor, cho_solve, cholesky, solve_triangular

from mission_planner.errors import PlannerError
from mission_planner.physics.statistics.linear_gaussian import gaussian_prior_root
from mission_planner.physics.statistics.linear_gaussian import root_information
from mission_planner.physics.statistics.statistics import covariance_matrix


def _covered_seconds(intervals, horizon):
    """Мера объединения интервалов внутри горизонта, без двойного счёта перекрытий."""
    end, total = 0., 0.
    for left, right in sorted(intervals):
        left, right = max(0., left), min(horizon, right)
        if right > max(left, end):
            total += right - max(left, end)
            end = right
    return total


def observation_target(config):
    """Проверить явную единицу целевого темпа; отсутствие цели не означает ноль.

    Старые daily_scan_target поля не читались расчётом. Их следует заменить
    полями предметного контракта, чтобы не сохранять мнимо действующую настройку.
    """
    if any(key in config for key in ("daily_scan_target", "daily_scan_target_unit")):
        raise PlannerError("OBSERVATION_TARGET_INVALID", "Замените daily_scan_target/unit на target_observations_per_day и observation_unit")
    target, unit = config.get("target_observations_per_day"), config.get("observation_unit")
    if target is None and unit is None:
        return None, None
    if type(target) not in (int, float) or not math.isfinite(target) or target <= 0 or unit not in ("network_scan", "baseline_delay"):
        raise PlannerError("OBSERVATION_TARGET_INVALID", "Нужны положительный target_observations_per_day и observation_unit: network_scan или baseline_delay")
    return target, unit


def observation_speed(execution, records):
    """Показатели на сутки нормируются по горизонту, а не обещают суточный результат."""
    horizon = execution.schedule.scenario.horizon_s
    target, unit = observation_target(execution.schedule.scenario.config)
    ids = {row["scan_id"] for row in records}
    physical = [a for a in execution.executed_actions if a.kind == 'science_scan']
    physical_ids = {a.name for a in physical}
    scans = sorted((a for a in physical if a.name in ids), key=lambda a: a.start_s)
    from mission_planner.plugins.twin.antenna.antenna_execution import completed_history_actions
    planned = [a for a in [*completed_history_actions(execution.schedule.scenario), *execution.schedule.actions] if a.kind == 'science_scan']
    starts = [a.start_s for i, a in enumerate(scans) if i == 0 or a.target_id != scans[i - 1].target_id]
    switches = np.diff(starts)
    network_slew = {}
    # Потеря данных не превращает выполненное движение/наблюдение в простой.
    busy = [(a.start_s, a.get_end_s()) for a in physical]
    for row in execution.telemetry:
        if row.get("action_id") in physical_ids and "slew_duration_s" in row:
            key, duration = row["action_id"], row["slew_duration_s"]
            network_slew[key] = max(network_slew.get(key, 0.), duration)
            busy.append((row["slew_start_s"], row["slew_start_s"] + duration))
    return {
        "scans_total": len(planned), "physically_completed_scans": len(physical),
        "failed_scans": len(planned)-len(scans),
        "successful_scans": len(scans), "successful_baseline_delays": len(records),
        "successful_scans_per_day": len(scans) * 86400. / horizon,
        "successful_baseline_delays_per_day": len(records) * 86400. / horizon,
        "observations_target_fraction": (None if target is None else
            (len(scans) if unit == "network_scan" else len(records)) * 86400. / horizon / target),
        "median_source_switch_interval_s": float(np.median(switches)) if len(switches) else None,
        "p90_source_switch_interval_s": float(np.quantile(switches, .9)) if len(switches) else None,
        "science_duty_cycle": _covered_seconds([(a.start_s, a.get_end_s()) for a in scans], horizon) / horizon,
        "idle_fraction": 1. - _covered_seconds(busy, horizon) / horizon,
        "mean_slew_time_s": float(np.mean(list(network_slew.values()))) if network_slew else None,
    }


def eop_rank_cutoff(science):
    cutoff = science.get('fisher_rank_rtol', 1e-13)
    if type(cutoff) not in (int, float) or not math.isfinite(cutoff) or not 0 < cutoff < 1:
        raise PlannerError('SCIENCE_PARAMETERS_INVALID', 'fisher_rank_rtol должен лежать между 0 и 1')
    return cutoff


def eop_information_curve(data, *, noise_factor=None, whitened_design=None, retain_curve=True):
    """Первое достижение заданных sigma после завершения скана, с тем же prior.

    C=L Lᵀ, A_w=L⁻¹ A. Для хронологического prefix первых n наблюдений
    F_n=A_w[:n]ᵀ A_w[:n]+P⁻¹. Треугольность L гарантирует, что будущие
    строки не используются. Суммировать независимые baseline weights вместо
    полного C здесь нельзя. Отдельно проверяется достижение порога одним prior.
    """
    thresholds = data.scenario.config["science"].get("eop_sigma_thresholds")
    if type(retain_curve) is not bool:
        raise PlannerError('EOP_CURVE_INVALID', 'retain_curve должен быть boolean')
    names = ("sigma_xp_rad", "sigma_yp_rad", "sigma_ut1_s")
    if thresholds is None and not retain_curve:
        return {"status": "not_configured", "time_to_threshold_s": None, "curve": []}
    if thresholds is not None and (not isinstance(thresholds, dict) or set(thresholds) != set(names)
            or any(type(v) not in (int, float) or not 0 < v < math.inf for v in thresholds.values())):
        raise PlannerError("EOP_THRESHOLD_INVALID", "Задайте положительные sigma_xp_rad, sigma_yp_rad, sigma_ut1_s")
    if not data.records:
        return {"status": "no_observations", "time_to_threshold_s": None, "curve": []}
    if any('scan_end_s' not in row for row in data.records):
        if thresholds is not None:
            raise PlannerError('EOP_THRESHOLD_INVALID', 'Для времени достижения порога нужны времена завершения сканов')
        return {'status': 'timing_unavailable', 'time_to_threshold_s': None, 'curve': []}
    times = np.array([record["scan_end_s"] for record in data.records], dtype=float)
    if not np.isfinite(times).all() or np.any(times < 0):
        raise PlannerError("EOP_THRESHOLD_INVALID", "Для кривой нужны конечные времена завершения сканов")
    order = np.argsort(times, kind="stable")
    design = np.asarray(data.arrays["design"], dtype=float)[order]
    if noise_factor is not None and np.array_equal(order, np.arange(len(order))):
        matrix, lower = noise_factor
        # solve_triangular читает только указанную половину; не копировать N².
        factor = matrix if lower else matrix.T
    else:
        covariance = covariance_matrix(data.arrays["covariance"], positive_definite=True)
        factor = cholesky(covariance[np.ix_(order, order)], lower=True)
    whitened = (whitened_design if whitened_design is not None and np.array_equal(order, np.arange(len(order)))
                else solve_triangular(factor, design, lower=True))
    science = data.scenario.config['science']
    prior = science.get("prior_covariance_scaled")
    size = design.shape[1]
    prior_root, _ = gaussian_prior_root(size, covariance=prior, precision=science.get('prior_precision_scaled'),
                                       mean=science.get('prior_mean_scaled'))
    cutoff = eop_rank_cutoff(science)
    tolerance = math.sqrt(cutoff)
    posterior_root, data_root = prior_root, np.empty((0, size))
    scales = np.asarray(data.arrays["parameter_scales"][:3])
    curve, previous, reached = [], 0, None
    ordered_times = times[order]
    for end in np.unique(np.r_[0., ordered_times]).tolist():
        count = int(np.searchsorted(ordered_times, end, side="right"))
        if count > previous:
            block = whitened[previous:count]
            # R.T R preserves accumulated information without forming normal
            # equations for rank/covariance. QR works on at most m + block rows.
            posterior_root = np.linalg.qr(np.vstack((posterior_root, block)), mode='r')
            data_root = np.linalg.qr(np.vstack((data_root, block)), mode='r')
        rank, _, covariance_scaled = root_information(posterior_root, rank_rtol=tolerance)
        data_rank, _, _ = root_information(data_root, rank_rtol=tolerance)
        identifiable = covariance_scaled is not None
        sigmas, effective, logdet = None, None, None
        if identifiable:
            sigmas = dict(zip(names, (np.sqrt(np.diag(covariance_scaled)[:3]) * scales).tolist()))
            if retain_curve:
                # Marginal covariance EOP: обратная матрица совпадает с Schur
                # complement nuisance, который используется итоговым GLS.
                effective = cho_solve(cho_factor(covariance_scaled[:3, :3]), np.eye(3))
                logdet = float(np.linalg.slogdet(effective)[1])
        accepted = None if thresholds is None else sigmas is not None and all(sigmas[key] <= thresholds[key] for key in names)
        if accepted and reached is None:
            reached = end
        if retain_curve:
            curve.append({"time_s": end, "observations": count, "sigma": sigmas, "threshold_reached": accepted,
                          "fisher_eop_scaled": effective.tolist() if effective is not None else None,
                          "fisher_logdet_scaled": logdet, 'data_rank': data_rank, 'posterior_rank': rank,
                          'data_identifiable': data_rank == size, 'posterior_identifiable': identifiable})
        previous = count
    return {"status": "not_configured" if thresholds is None else "reached" if reached is not None else "not_reached",
            "schema_version": "eop-information-2.0", "time_to_threshold_s": reached,
            "thresholds": thresholds or {}, "prior_alone": reached == 0. and bool(np.all(times > 0.)), "curve": curve,
            "parameter_scales": scales.tolist(), "parameter_units": ['rad', 'rad', 's'],
            "includes_prior": prior is not None or science.get('prior_precision_scaled') is not None,
            'fisher_rank_rtol': cutoff, 'information_accumulation': 'whitened_prefix_QR', "curve_retained": retain_curve}
