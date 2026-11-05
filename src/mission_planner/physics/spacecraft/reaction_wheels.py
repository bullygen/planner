"""Физика L3 spacecraft/svlbi: импульсное заклинивание сбалансированного ротора.

Модель мгновенного внутреннего торможения при нулевом внешнем импульсе.
I_locked включает инерцию всех роторов, h_i = J_i * Omega_i относится к
вращению относительно корпуса. Исправные двигатели не создают импульса
за нулевое время. Основа: Basilisk REACTIONWHEELSTATEEFFECTOR, §1.2.1,
уравнения (2)–(4). Вывод и границы: docs/scenarios/spacecraft/WHEEL_FAILURE.md.
Это самостоятельный физический переход, не реализация события внутри SOAP.
"""

import numpy as np

from mission_planner.errors import PlannerError


def _array(value, shape, field):
    """Не преобразовывать строковые числа и bool в физические измерения."""
    try:
        result = np.asarray(value)
        if result.shape != shape or result.dtype.kind not in 'iuf':
            raise ValueError()
        if any(isinstance(item, (bool, np.bool_)) for item in np.asarray(value, dtype=object).flat):
            raise ValueError()
        result = result.astype(float)
        if not np.all(np.isfinite(result)):
            raise ValueError()
    except (TypeError, ValueError, OverflowError) as error:
        raise PlannerError('WHEEL_STATE_INVALID', 'Нужны конечные физические величины заданной размерности', field=field) from error
    return result


def seize_balanced_wheel(*, locked_inertia_kg_m2, axes_body, axial_inertias_kg_m2,
                        angular_velocity_body_rad_s, relative_momenta_nms, locked, wheel_index):
    """Вернуть состояние после заклинивания одного ротора, не меняя входы.

    Все оси и векторы заданы в одной системе корпуса относительно центра масс.
    axes_body: N строк по три компоненты единичной оси; locked: N флагов.
    Для уже заклиненного ротора относительный момент должен быть ровно нулевым.
    Повтор события для него возвращает неизменное состояние без второго импульса.

    Для исправных роторов Delta(h_j) = -J_j g_j^T Delta(omega).
    Поэтому (I_locked - sum_healthy J_j g_j g_j^T) Delta(omega) = h_k g_k.
    Положительную определённость проверяем для эффективной инерции ДО события,
    чтобы нельзя было скрыть невалидную механическую сборку самим заклиниванием.
    """
    if not isinstance(locked, (list, tuple)) or not locked or any(type(flag) is not bool for flag in locked):
        raise PlannerError('WHEEL_STATE_INVALID', 'locked требует непустого списка логических состояний роторов')
    count = len(locked)
    if type(wheel_index) is not int or not 0 <= wheel_index < count:
        raise PlannerError('WHEEL_STATE_INVALID', 'Индекс ротора выходит за пределы массива')
    inertia = _array(locked_inertia_kg_m2, (3, 3), 'locked_inertia_kg_m2')
    axes = _array(axes_body, (count, 3), 'axes_body')
    axial = _array(axial_inertias_kg_m2, (count,), 'axial_inertias_kg_m2')
    omega = _array(angular_velocity_body_rad_s, (3,), 'angular_velocity_body_rad_s')
    momenta = _array(relative_momenta_nms, (count,), 'relative_momenta_nms')
    if (not np.all(axial > 0) or not np.allclose(np.linalg.norm(axes, axis=1), 1., rtol=0., atol=1e-12)
            or not np.allclose(inertia, inertia.T, rtol=1e-12, atol=0.)):
        raise PlannerError('WHEEL_STATE_INVALID', 'Нужны положительные осевые инерции, единичные оси и симметричный tensor')
    if any(flag and momenta[i] != 0. for i, flag in enumerate(locked)):
        raise PlannerError('WHEEL_STATE_INVALID', 'У заклиненного ротора относительное вращение должно быть нулевым')

    free = np.logical_not(locked)
    # Никакого удаления массы/инерции отказавшего узла. Вычитается только
    # связь со степенями свободы вращающихся роторов, а не физический tensor.
    effective = inertia - (axes[free].T * axial[free]) @ axes[free]
    try:
        np.linalg.cholesky(effective)
    except np.linalg.LinAlgError as error:
        raise PlannerError('WHEEL_INERTIA_INVALID', 'Эффективная инерция корпуса не положительно определена') from error

    after_locked = list(locked)
    after = momenta.copy()
    delta = np.zeros(3)
    if not locked[wheel_index]:
        axis = axes[wheel_index]
        effective += axial[wheel_index] * np.outer(axis, axis)
        delta = np.linalg.solve(effective, momenta[wheel_index] * axis)
        after_locked[wheel_index] = True
        healthy = np.logical_not(after_locked)
        after[healthy] -= axial[healthy] * (axes[healthy] @ delta)
        after[wheel_index] = 0.

    updated_omega = omega + delta
    # Замкнутая формула потери энергии не вычитает две большие энергии
    # вращения всей системы и не зависит от произвольной скорости корпуса.
    dissipation = (0. if locked[wheel_index] else .5 *
        (momenta[wheel_index]**2 / axial[wheel_index] - momenta[wheel_index] * (axes[wheel_index] @ delta)))
    before_total = inertia @ omega + axes.T @ momenta
    after_total = inertia @ updated_omega + axes.T @ after
    if not all(np.all(np.isfinite(v)) for v in (updated_omega, after, dissipation, before_total, after_total)):
        raise PlannerError('WHEEL_STATE_INVALID', 'Переполнение при расчёте импульсного перехода')
    return {'angular_velocity_body_rad_s': updated_omega.tolist(),
            'relative_momenta_nms': after.tolist(), 'locked': after_locked,
            'angular_velocity_jump_rad_s': delta.tolist(), 'dissipated_energy_j': float(dissipation),
            'total_momentum_before_nms': before_total.tolist(), 'total_momentum_after_nms': after_total.tolist()}
