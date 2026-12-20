"""Мгновенный физический переход 1–4 роторов; без SOAP и временного прогона."""

from copy import deepcopy

import numpy as np
import pytest

from planner.errors import PlannerError
from planner.physics.spacecraft.reaction_wheels import seize_balanced_wheel


def energy(inertia, axes, axial, omega, momenta):
    """Кинетическая энергия из суммы locked, cross и относительного вращения."""
    omega, momenta = np.asarray(omega), np.asarray(momenta)
    return .5 * omega @ inertia @ omega + momenta @ axes @ omega + .5 * np.sum(momenta**2 / axial)


def fixture():
    axes = np.array([[1., 1., 1.], [1., -1., -1.], [-1., 1., -1.], [-1., -1., 1.]]) / np.sqrt(3.)
    axial = np.array([2., 3., 4., 5.])
    base = np.array([[10., 2., 1.], [2., 12., -1.], [1., -1., 15.]])
    return dict(locked_inertia_kg_m2=(base + (axes.T * axial) @ axes).tolist(),
                axes_body=axes.tolist(), axial_inertias_kg_m2=axial.tolist(),
                angular_velocity_body_rad_s=[.1, -.2, .3], relative_momenta_nms=[6., -3., 8., -5.],
                locked=[False]*4, wheel_index=0)


@pytest.mark.parametrize('momentum', [-6., 0., 6.])
def test_one_rotor_matches_inelastic_coaxial_angular_momentum_balance(momentum):
    result = seize_balanced_wheel(locked_inertia_kg_m2=np.diag([12., 13., 14.]),
        axes_body=[[1., 0., 0.]], axial_inertias_kg_m2=[2.], angular_velocity_body_rad_s=[.1, 0., 0.],
        relative_momenta_nms=[momentum], locked=[False], wheel_index=0)
    assert result['angular_velocity_body_rad_s'] == pytest.approx([.1+momentum/12., 0., 0.])
    assert result['relative_momenta_nms'] == [0.]
    assert result['dissipated_energy_j'] == pytest.approx(.5*momentum**2*(1/2.-1/12.))
    assert result['total_momentum_after_nms'] == pytest.approx(result['total_momentum_before_nms'])


@pytest.mark.parametrize('wheel_index', range(4))
def test_seizure_conserves_total_and_healthy_axial_momenta_and_dissipates_energy(wheel_index):
    parameters = fixture(); parameters['wheel_index'] = wheel_index
    original = deepcopy(parameters)
    result = seize_balanced_wheel(**parameters)
    assert parameters == original
    assert result['total_momentum_after_nms'] == pytest.approx(result['total_momentum_before_nms'], abs=1e-13)
    axes = np.asarray(parameters['axes_body']); axial = np.asarray(parameters['axial_inertias_kg_m2'])
    before_absolute = np.asarray(parameters['relative_momenta_nms']) + axial * (axes @ parameters['angular_velocity_body_rad_s'])
    after_absolute = np.asarray(result['relative_momenta_nms']) + axial * (axes @ result['angular_velocity_body_rad_s'])
    healthy = np.arange(4) != wheel_index
    assert after_absolute[healthy] == pytest.approx(before_absolute[healthy], abs=1e-13)
    assert result['relative_momenta_nms'][wheel_index] == 0.
    inertia = np.asarray(parameters['locked_inertia_kg_m2'])
    before_energy = energy(inertia, axes, axial, parameters['angular_velocity_body_rad_s'], parameters['relative_momenta_nms'])
    after_energy = energy(inertia, axes, axial, result['angular_velocity_body_rad_s'], result['relative_momenta_nms'])
    assert before_energy - after_energy == pytest.approx(result['dissipated_energy_j'], abs=1e-13)
    assert result['dissipated_energy_j'] > 0.


def test_sequential_locks_and_replayed_event_preserve_total_without_a_second_impulse():
    parameters = fixture()
    original = seize_balanced_wheel(**parameters)['total_momentum_before_nms']
    for index in range(4):
        parameters['wheel_index'] = index
        result = seize_balanced_wheel(**parameters)
        for key in ('relative_momenta_nms', 'angular_velocity_body_rad_s', 'locked'):
            parameters[key] = result[key]
        assert result['total_momentum_after_nms'] == pytest.approx(original)
        repeat = seize_balanced_wheel(**parameters)
        assert repeat['angular_velocity_jump_rad_s'] == [0.]*3 and repeat['dissipated_energy_j'] == 0.
        assert repeat['relative_momenta_nms'] == parameters['relative_momenta_nms']
    assert parameters['locked'] == [True]*4
    assert parameters['relative_momenta_nms'] == [0.]*4


def test_rotation_of_coordinate_frame_rotates_result_without_changing_energy():
    from scipy.spatial.transform import Rotation
    parameters = fixture(); result = seize_balanced_wheel(**parameters)
    rotation = Rotation.from_rotvec([.3, -.7, .1]).as_matrix()
    parameters['locked_inertia_kg_m2'] = rotation @ parameters['locked_inertia_kg_m2'] @ rotation.T
    parameters['axes_body'] = np.asarray(parameters['axes_body']) @ rotation.T
    parameters['angular_velocity_body_rad_s'] = rotation @ parameters['angular_velocity_body_rad_s']
    rotated = seize_balanced_wheel(**parameters)
    assert rotated['angular_velocity_body_rad_s'] == pytest.approx(rotation @ result['angular_velocity_body_rad_s'])
    assert rotated['relative_momenta_nms'] == pytest.approx(result['relative_momenta_nms'])
    assert rotated['dissipated_energy_j'] == pytest.approx(result['dissipated_energy_j'])


@pytest.mark.parametrize('defect', ['axis', 'asymmetry', 'singular', 'negative_inertia', 'locked_nonzero', 'index', 'bool', 'mixed_bool', 'nonfinite'])
def test_invalid_physical_state_is_rejected(defect):
    parameters = fixture()
    if defect == 'axis': parameters['axes_body'][0] = [2., 0., 0.]
    elif defect == 'asymmetry': parameters['locked_inertia_kg_m2'][0][1] += 1.
    elif defect == 'singular': parameters['locked_inertia_kg_m2'] = np.eye(3)
    elif defect == 'negative_inertia': parameters['axial_inertias_kg_m2'][0] = -1.
    elif defect == 'locked_nonzero': parameters['locked'][0] = True
    elif defect == 'index': parameters['wheel_index'] = 4
    elif defect == 'bool': parameters['wheel_index'] = True
    elif defect == 'mixed_bool': parameters['relative_momenta_nms'][0] = True
    else: parameters['relative_momenta_nms'][0] = float('nan')
    with pytest.raises(PlannerError, match='1630_WHEEL_INERTIA_INVALID' if defect == 'singular' else '1633_WHEEL_STATE_INVALID'):
        seize_balanced_wheel(**parameters)
