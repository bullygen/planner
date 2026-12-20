"""Native сертификаты SOAP для spacecraft/svlbi; не заменяют flight приёмку.

Проверяется исполняемый бинарный файл на аналитически заданной кинематике
постоянной body angular velocity. Динамика, возмущения и маховики — из SOAP.
"""

import json
from copy import deepcopy
from datetime import timedelta
from pathlib import Path

import numpy as np
from scipy.spatial.transform import Rotation

from soap_adapter.actions import SoapAction
from soap_adapter.errors import SoapUnavailableError
from soap_adapter.issues import parse_soap_issues
from soap_adapter.outputs import inspect_artifacts
from soap_adapter.outputs import parse_table
from soap_adapter.outputs import parse_timestamp
from soap_adapter.payload import prepare_payload
from soap_adapter.payload import with_actions
from soap_adapter.runner import SoapRunner


def _compare(actual, expected, code, units, *, atol, rtol=0.):
    if not np.allclose(actual, expected, atol=atol, rtol=rtol):
        deviation = np.max(np.abs(np.asarray(actual) - expected))
        raise SoapUnavailableError(code, f"max deviation {deviation:g} {units}, atol={atol:g}, rtol={rtol:g}")


def _check_propulsion_residuals(momentum, coarse_kg, refined_kg):
    if not momentum < 1e-8:
        raise RuntimeError(f"2269_SOAP_WHEEL_RESIDUAL: {momentum:g} N m s, expected < 1e-8")
    difference = abs(coarse_kg - refined_kg)
    if not difference < 1e-8:
        raise RuntimeError(f"2237_SOAP_FUEL_STEP_DEPENDENCE: {difference:g} kg, expected < 1e-8")


def certify_propulsion(executable, payload, source_dir, files_dir, directory):
    """Разгрузка, ограничения двигателя и аналитический баланс импульса/топлива.

    Все внешние силы выключены. Два шага и общий поворот сопел проверяют
    размерности и связанную трёхосевую задачу LP; это не flight acceptance.
    """
    directory = Path(directory)
    directory.mkdir()
    receipts = []
    max_residual = 0.
    for name, step, turn, failure in [("one_second", 1., False, None), ("quarter_second", .25, False, None),
            ("coupled_axes", .25, True, None), ("missing_engines", .5, False, "missing"),
            ("thrust_limit", .5, False, "thrust"), ("empty_tanks", .5, False, "fuel"),
            ("prescribed_balanced", .25, True, None), ("prescribed_unbalanced", .25, False, "orbit")]:
        run = directory / name
        run.mkdir()
        requested = deepcopy(payload)
        requested["simulation"].update(interval=24., step=step, output_step=step)
        requested["simulation"].pop("orbit_file", None)
        requested["spacecraft"]["angular_velocity"] = [0., 0., 0.]
        requested["forces"] = {key: False for key in requested["forces"]}
        wheel = requested["control_systems"]["reaction_wheels"]["parameters"][0]
        wheel.update(initial_speed=[100., -50., 25., -75.], dump_speed=.2)
        rotation = Rotation.from_rotvec([.2, -.3, .4]) if turn else Rotation.identity()
        engines = []
        for axis in range(3):
            for lever_sign in (-1, 1):
                for exhaust_sign in (-1, 1):
                    if failure == "orbit" and lever_sign == -1:
                        continue
                    position, velocity = np.zeros(3), np.zeros(3)
                    position[(axis + 2) % 3] = lever_sign
                    velocity[(axis + 1) % 3] = exhaust_sign * 2000.
                    engines.append({"position": rotation.apply(position).tolist(),
                        "effective_exhaust_velocity_body_m_s": rotation.apply(velocity).tolist(),
                        "propellant_mass_kg": 0. if failure == "fuel" else 2.,
                        "max_thrust_n": 1e-9 if failure == "thrust" else 2.})
        if failure != "missing":
            requested["control_systems"]["pulse_engines"] = {"count": len(engines), "parameters": engines}
        if name.startswith("prescribed_"):
            # Линейная OEM при выключенных внешних силах: разгрузка разрешена
            # лишь при нулевом суммарном поступательном импульсе всех сопел.
            epoch = parse_timestamp(requested["simulation"]["start_time"])
            position = np.asarray(requested["spacecraft"]["state_vector"][:3])
            velocity = np.asarray(requested["spacecraft"]["state_vector"][3:])
            rows = ["CCSDS_OEM_VERS = 2.0", "META_START", "CENTER_NAME = EARTH",
                    "REF_FRAME = GCRF", "TIME_SYSTEM = UTC", "META_STOP"]
            for t in np.arange(0., 24. + step / 2., step):
                stamp = (epoch + timedelta(seconds=float(t))).replace(tzinfo=None).isoformat(timespec="microseconds")
                rows.append(" ".join([stamp, *map(str, [*(position + t * velocity), *velocity])]))
            orbit = run / "prescribed.oem"
            orbit.write_text("\n".join(rows) + "\n")
            requested["simulation"]["orbit_file"] = str(orbit.absolute())
        actions = [SoapAction.stop(0., 1.), SoapAction.dump(1., 20.), SoapAction.stop(21., 3.)]
        prepared, _ = prepare_payload(with_actions(requested, actions), source_dir=source_dir, run_dir=run, files_dir=files_dir)
        input_path = run / "input.json"
        input_path.write_text(json.dumps(prepared, indent=2))
        outcome = SoapRunner(executable).run(input_path, prepared, timeout_seconds=120)
        (run / "stdout.txt").write_text(outcome.stdout)
        (run / "stderr.txt").write_text(outcome.stderr)
        issues = parse_soap_issues(outcome.stdout, outcome.stderr, exit_code=outcome.exit_code)
        report = inspect_artifacts(run, prepared)
        success = not any(i.severity == "error" for i in issues) and report.complete
        receipt = {"case": name, "step_s": step, "success": success, "expected_failure": failure,
                   "issues": [i.to_dict() for i in issues]}
        receipts.append(receipt)
        (directory / "receipt.json").write_text(json.dumps(receipts, indent=2))
        if failure:
            if success or not any(i.code == "THRUSTER_ALLOCATION" for i in issues):
                raise RuntimeError("2225_SOAP_CERTIFICATE_DIAGNOSTIC: native propulsion: expected explicit refusal: " + name)
            continue
        if not success:
            raise RuntimeError("2226_SOAP_CERTIFICATE_RUN_FAILED: native propulsion failed: " + name + ": " + str(issues + report.issues))
        telemetry, ephemeris = parse_table(run / "telemetry.txt"), parse_table(run / "ephemeris.txt")
        epoch = parse_timestamp(prepared["simulation"]["start_time"])
        times = np.array([(t - epoch).total_seconds() for t in telemetry.timestamps])
        masses = np.asarray(telemetry.column("mass_kg"))
        fuel = np.asarray(telemetry.column("propellant_used_kg"))
        per_engine = np.asarray([telemetry.column(f"thr_{i+1}") for i in range(len(engines))]).T
        burned = float(fuel[-1])
        if burned <= 0 or np.any(np.diff(fuel) < -1e-12) or not np.allclose(masses + fuel, masses[0], atol=1e-9, rtol=0):
            raise RuntimeError(f"2244_SOAP_MASS_BALANCE: {name}, burned={burned} kg, max deviation={np.max(abs(masses + fuel - masses[0]))} kg")
        _compare(per_engine.sum(axis=1), np.diff(np.r_[0., fuel]), "2236_SOAP_FUEL_ALLOCATION", "kg", atol=1e-12, rtol=1e-9)
        arm = np.array([np.cross(e["position"], e["effective_exhaust_velocity_body_m_s"]) for e in engines])
        positive_exhaust_angular_impulse = per_engine @ arm
        # At t=1 the initial hold is finished; body momentum remains zero.
        observed = np.flatnonzero(abs(times - 1.) < 1e-7)
        if not len(observed):
            raise RuntimeError(f"1230_SOAP_TRACE_INCOMPLETE: {name}, t=1 s absent")
        before = int(observed[0])
        initial_h = np.array([telemetry.column("rw_" + a)[before] for a in "xyz"])
        final_h = np.array([telemetry.column("rw_" + a)[-1] for a in "xyz"])
        # Исходный запас H проверяется по входным скоростям, а не только по
        # телеметрии: ошибочная сборка инерции не должна себя подтверждать.
        axes = _wheel_axes(wheel)
        _compare(initial_h, axes @ (np.asarray(wheel["initial_speed"]) * wheel["inertia"][2]), "2242_SOAP_INITIAL_MOMENTUM", "N m s", atol=1e-8, rtol=0)
        _compare(positive_exhaust_angular_impulse.sum(axis=0), initial_h - final_h, "2219_SOAP_ANGULAR_IMPULSE", "N m s", atol=1e-8, rtol=0)
        residual = max(abs(telemetry.column(f"rw_{i+1}")[-1]) for i in range(4))
        max_residual = max(max_residual, residual)
        angular_rate = max(max(abs(np.asarray(telemetry.column("omega_" + a)))) for a in "xyz")
        if angular_rate > 1e-7:
            raise RuntimeError(f"2221_SOAP_BODY_HOLD: {angular_rate} rad/s")
        ve = np.array([e["effective_exhaust_velocity_body_m_s"] for e in engines])
        impulse = -(per_engine @ ve)
        dm = per_engine.sum(axis=1)
        previous_mass = np.r_[masses[0], masses[:-1]]
        scales = np.zeros_like(dm)
        nonzero = dm > 0
        scales[nonzero] = -np.log1p(-dm[nonzero] / previous_mass[nonzero]) / dm[nonzero]
        body_dv = impulse * scales[:, None]
        attitude = Rotation.from_quat(prepared["spacecraft"]["quaternion"], scalar_first=True)
        expected_dv = attitude.apply(body_dv).sum(axis=0)
        recorded_dv = np.array([telemetry.column("delta_v_" + a + "_m_s")[-1] for a in "xyz"])
        actual_dv = np.array([ephemeris.column("vel_" + a)[-1] - prepared["spacecraft"]["state_vector"][i+3]
                              for i, a in enumerate("xyz")]) * 1000.
        _compare(recorded_dv, expected_dv, "2231_SOAP_DELTA_V", "m/s", atol=1e-9, rtol=0)
        _compare(actual_dv, expected_dv, "2232_SOAP_EPHEMERIS_DELTA_V", "m/s", atol=1e-8, rtol=0)
        if name.startswith("prescribed_"):
            _compare(recorded_dv, 0., "2250_SOAP_PRESCRIBED_DELTA_V", "m/s", atol=1e-12, rtol=0)
        receipt.update(propellant_used_kg=burned, delta_v_icrf_m_s=recorded_dv.tolist(),
                       max_angular_rate_rad_s=float(angular_rate), final_wheel_momentum_nms=final_h.tolist())
        (directory / "receipt.json").write_text(json.dumps(receipts, indent=2))
    # Grid refinement must not invent step-dependent fuel for this held fixture.
    _check_propulsion_residuals(max_residual, receipts[0]["propellant_used_kg"], receipts[1]["propellant_used_kg"])
    return receipts


def _wheel_axes(wheel):
    """Аналитические единичные оси четырёхмаховичной пирамиды SOAP, столбцы 3×4."""
    alpha, beta = np.radians(wheel["angles"])
    s, c, sb, cb = np.sin(alpha), np.cos(alpha), np.sin(beta), np.cos(beta)
    axes = np.array([[s, s, s, s], [-c*cb, c*sb, c*cb, -c*sb], [-c*sb, -c*cb, c*sb, c*cb]])
    permutation = {"X": [0, 1, 2], "Y": [2, 0, 1], "Z": [1, 2, 0]}[wheel["pyramid_apex"]]
    return axes[permutation]


def certify_wheel_inertia(executable, payload, source_dir, files_dir, directory):
    """Полный Iω с ненулевыми плечами, произвольными углами и тремя apex.

    Аналитический tensor: It·1 + (Iz−It) nnᵀ + m[(r·r)1−rrᵀ].
    Сравниваем с native H корпуса при заданной scan angular velocity.
    """
    directory = Path(directory)
    directory.mkdir()
    receipts = []
    for apex in "XYZ":
        run = directory / apex
        run.mkdir()
        requested = deepcopy(payload)
        requested["simulation"].update(interval=4., step=.25, output_step=.25)
        requested["simulation"].pop("orbit_file", None)
        requested["forces"] = {key: False for key in requested["forces"]}
        requested["spacecraft"]["angular_velocity"] = [0., 0., 0.]
        wheel = requested["control_systems"]["reaction_wheels"]["parameters"][0]
        wheel.update(angles=[23., 37.], location=[.2, -.1, .3], pyramid_apex=apex,
                     initial_speed=[0., 0., 0., 0.], inertia=[.013, .013, .02388])
        axes = _wheel_axes(wheel)
        expected = np.diag(requested["spacecraft"]["inertia_tensor"])
        permutation = {"X": [0, 1, 2], "Y": [2, 0, 1], "Z": [1, 2, 0]}[apex]
        for index, axis in enumerate(axes.T):
            local = Rotation.from_rotvec([index * np.pi / 2., 0., 0.]).apply(wheel["location"])
            r = local[permutation]
            expected += .013 * np.eye(3) + (.02388 - .013) * np.outer(axis, axis)
            expected += wheel["mass"] * (np.dot(r, r) * np.eye(3) - np.outer(r, r))
        rate = [2e-5, -3e-5, 4e-5]
        prepared, _ = prepare_payload(with_actions(requested, [SoapAction.scan(0., 4., rate)]),
            source_dir=source_dir, run_dir=run, files_dir=files_dir)
        path = run / "input.json"
        path.write_text(json.dumps(prepared, indent=2))
        outcome = SoapRunner(executable).run(path, prepared, timeout_seconds=120)
        (run / "stdout.txt").write_text(outcome.stdout)
        (run / "stderr.txt").write_text(outcome.stderr)
        issues = parse_soap_issues(outcome.stdout, outcome.stderr, exit_code=outcome.exit_code)
        if any(i.severity == "error" for i in issues) or not inspect_artifacts(run, prepared).complete:
            raise RuntimeError("2226_SOAP_CERTIFICATE_RUN_FAILED: native wheel inertia certificate failed: " + str(issues))
        telemetry = parse_table(run / "telemetry.txt")
        momentum = np.array([telemetry.column("ang_" + a) for a in "xyz"]).T
        # До конца scan конечная скорость задана, переход к none не участвует.
        error = float(np.max(np.abs(momentum[:-1] - expected @ rate)))
        if error > 1e-9:
            raise RuntimeError(f"2268_SOAP_WHEEL_MOMENTUM: native wheel inertia mismatch: {apex}: {error} N m s")
        receipts.append({"apex": apex, "expected_inertia_kg_m2": expected.tolist(), "max_momentum_error_nms": error})
    (directory / "receipt.json").write_text(json.dumps(receipts, indent=2))
    return receipts


def certify_scan_velocity(executable, payload, source_dir, files_dir, directory):
    """Обе ветки mergeAttitudeModes: scan перед stop и scan после stop.

H=I*omega; q(t)=q(start)*Exp(omega*(t-start)) при постоянной скорости в body
frame. Допуски 1e-7 rad и 1e-8 rad/s — numerical regression limits этой
конфигурации, не проектные требования точности прибора.
"""
    directory = Path(directory)
    directory.mkdir()
    receipts = []
    for name, start, rate, before, after in [
            ("scan_before_stop", 0., [2e-5, -3e-5, 4e-5], [], [SoapAction.stop(20.5, 3.)]),
            ("scan_after_stop", 2., [-2e-5, 3e-5, -4e-5], [SoapAction.stop(0., 1.5)], [])]:
        run_dir = directory / name
        run_dir.mkdir()
        requested = deepcopy(payload)
        requested["simulation"].update(interval=24., step=.25, output_step=.5)
        requested["spacecraft"]["angular_velocity"] = [0., 0., 0.]
        commanded = with_actions(requested, [*before, SoapAction.scan(start, 20., rate), *after])
        prepared, _ = prepare_payload(commanded, source_dir=source_dir, run_dir=run_dir, files_dir=files_dir)
        input_path = run_dir / "input.json"
        input_path.write_text(json.dumps(prepared, indent=2) + "\n")
        outcome = SoapRunner(executable).run(input_path, prepared, timeout_seconds=120)
        issues = parse_soap_issues(outcome.stdout, outcome.stderr, exit_code=outcome.exit_code)
        (run_dir / "stdout.txt").write_text(outcome.stdout)
        (run_dir / "stderr.txt").write_text(outcome.stderr)
        report = inspect_artifacts(run_dir, prepared)
        if any(issue.severity == "error" for issue in issues) or not report.complete:
            raise RuntimeError(f"2226_SOAP_CERTIFICATE_RUN_FAILED: native scan certificate failed: {name}: {issues + report.issues}")
        ephemeris, telemetry = parse_table(run_dir / "ephemeris.txt"), parse_table(run_dir / "telemetry.txt")
        epoch = parse_timestamp(prepared["simulation"]["start_time"])
        times = np.array([(t - epoch).total_seconds() for t in ephemeris.timestamps])
        actual = Rotation.from_quat(np.array([ephemeris.column(f"quat_{axis}") for axis in "wxyz"]).T, scalar_first=True)
        # Абсолютная reference из команды, включая удержание перед scan.
        # Преждевременное исполнение будущего scan в gap тоже нарушает тест.
        origin = Rotation.from_quat(prepared["spacecraft"]["quaternion"], scalar_first=True)
        at_start = origin
        if start != 0:
            positions = np.flatnonzero(abs(times - start) < 1e-9)
            if len(positions) != 1:
                raise RuntimeError("1230_SOAP_TRACE_INCOMPLETE: native scan certificate: нет точного отсчёта начала скана")
            at_start = actual[int(positions[0])]
        selected = (times >= start) & (times <= start + 20.)
        velocity_times = np.array([(t - epoch).total_seconds() for t in telemetry.timestamps])
        velocities = np.array([telemetry.column(f"omega_{axis}") for axis in "xyz"]).T
        active = (velocity_times >= start + .5) & (velocity_times < start + 20.)
        if not np.any(active) or not np.any(selected):
            raise RuntimeError("1230_SOAP_TRACE_INCOMPLETE: native scan certificate: не покрыт интервал наблюдения")
        expected = origin * Rotation.from_rotvec(np.outer(times[selected] - start, rate))
        pointing_error = float(np.max((expected.inv() * actual[selected]).magnitude()))
        rate_error = float(np.max(abs(velocities[active] - np.asarray(rate))))
        if pointing_error > 1e-7:
            raise RuntimeError(f"2256_SOAP_SCAN_POINTING: {name}: {pointing_error} rad")
        if rate_error > 1e-8:
            raise RuntimeError(f"2257_SOAP_SCAN_RATE: {name}: {rate_error} rad/s")
        stop_rate = float(np.max(abs(velocities[-1]))) if after else None
        if after and stop_rate > 1e-7:
            raise RuntimeError(f"2264_SOAP_STOP_RATE: {stop_rate} rad/s")
        receipts.append({"case": name, "commanded_body_velocity_rad_s": rate, "max_pointing_error_rad": pointing_error,
                         "max_velocity_error_rad_s": rate_error, "final_stop_velocity_rad_s": stop_rate,
                         "preparation_rotation_rad": float((origin.inv() * at_start).magnitude()),
                         "pointing_tolerance_rad": 1e-7, "velocity_tolerance_rad_s": 1e-8})
    (directory / "receipt.json").write_text(json.dumps(receipts, indent=2) + "\n")
    return receipts


def certify_slew_boundary(executable, payload, source_dir, files_dir, directory):
    """При недостаточном времени расчёт отклоняет манёвр. Проверка выполняет stop, допустимый slew и заключительный stop.

Это regression для инициализации профиля на границе режимов. Предельное время
получает upstream; сертификат не подставляет собственную формулу slew duration.
"""
    directory = Path(directory)
    directory.mkdir()
    origin = Rotation.from_quat(payload["spacecraft"]["quaternion"], scalar_first=True)
    target = origin * Rotation.from_rotvec([0., 0., .01])
    receipts = []
    for duration, required_success in ((30., False), (120., True)):
        run_dir = directory / f"slew-{int(duration)}s"
        run_dir.mkdir()
        requested = deepcopy(payload)
        requested["simulation"].update(interval=duration + 20., step=.5, output_step=.5)
        requested["spacecraft"]["angular_velocity"] = [0., 0., 0.]
        actions = [SoapAction.stop(0., 10.), SoapAction.slew(10., duration, target.as_quat(scalar_first=True)),
                   SoapAction.stop(10. + duration, 10.)]
        prepared, _ = prepare_payload(with_actions(requested, actions), source_dir=source_dir, run_dir=run_dir, files_dir=files_dir)
        input_path = run_dir / "input.json"
        input_path.write_text(json.dumps(prepared, indent=2) + "\n")
        outcome = SoapRunner(executable).run(input_path, prepared, timeout_seconds=120)
        issues = parse_soap_issues(outcome.stdout, outcome.stderr, exit_code=outcome.exit_code)
        (run_dir / "stdout.txt").write_text(outcome.stdout)
        (run_dir / "stderr.txt").write_text(outcome.stderr)
        report = inspect_artifacts(run_dir, prepared)
        successful = not any(i.severity == "error" for i in issues) and report.complete
        if successful != required_success or not required_success and not any(i.code == "9" for i in issues):
            raise RuntimeError(f"2225_SOAP_CERTIFICATE_DIAGNOSTIC: native slew certificate: {duration}s: unexpected acceptance: {issues + report.issues}")
        error = rate = None
        if required_success:
            ephemeris, telemetry = parse_table(run_dir / "ephemeris.txt"), parse_table(run_dir / "telemetry.txt")
            epoch = parse_timestamp(prepared["simulation"]["start_time"])
            times = np.array([(t - epoch).total_seconds() for t in ephemeris.timestamps])
            positions = np.flatnonzero(abs(times - (10. + duration)) < 1e-9)
            if len(positions) != 1:
                raise RuntimeError("1230_SOAP_TRACE_INCOMPLETE: native slew certificate: нет точного конечного отсчёта")
            actual = Rotation.from_quat([ephemeris.column(f"quat_{axis}")[int(positions[0])] for axis in "wxyz"], scalar_first=True)
            error = float((target.inv() * actual).magnitude())
            rate = max(abs(telemetry.column(f"omega_{axis}")[-1]) for axis in "xyz")
            if error > 1e-6:
                raise RuntimeError(f"2260_SOAP_SLEW_POINTING: {error} rad")
            if rate > 1e-7:
                raise RuntimeError(f"2259_SOAP_SLEW_FINAL_RATE: {rate} rad/s")
        receipts.append({"duration_s": duration, "success": successful, "pointing_error_rad": error,
                         "final_velocity_rad_s": rate, "native_issues": [i.to_dict() for i in issues]})
    (directory / "receipt.json").write_text(json.dumps(receipts, indent=2) + "\n")
    return receipts


def certify_orbit_grid(executable, payload, source_dir, files_dir, directory):
    """Native orbit input: точный конец шага, дробный хвост, CRLF и явные отказы.

Заданная линейная таблица здесь служит проверкой чтения; это не модель
траектории аппарата. Час с шагом 60 s проверяет отсутствие накопления потери
точности JD. Отсутствующие отсчёты не заменяются следующей строкой.
"""
    from datetime import timedelta
    directory = Path(directory)
    directory.mkdir()
    receipts = []
    for name, step, duration, variant in [('subsecond', .5, 12.5, 'valid'),
            ('minute_steps', 60., 3600.5, 'valid'), ('missing_sample', 1., 3., 'missing'),
            ('missing_metadata', 1., 3., 'metadata')]:
        run = directory / name
        run.mkdir()
        requested = deepcopy(payload)
        requested['simulation'].update(interval=duration, step=step, output_step=step)
        if name == 'minute_steps':
            requested['simulation']['start_time'] = '2014-08-23T23:59:00'
        requested['forces'] = {key: False for key in requested['forces']}
        epoch = parse_timestamp(requested['simulation']['start_time'])
        count = int(np.ceil(duration / step)) + 1
        offsets = np.minimum(np.arange(count) * step, duration)
        initial = np.asarray([100000., 200000., 50000.])
        velocity = np.asarray([.125, -.25, .0625])
        rows = ['CCSDS_OEM_VERS = 2.0', 'META_START', 'CENTER_NAME = EARTH',
                'REF_FRAME = GCRF', 'TIME_SYSTEM = UTC', 'META_STOP']
        if variant == 'metadata':
            rows.remove('META_STOP')
        for offset in offsets:
            if variant == 'missing' and offset == 1.:
                continue
            position = initial + velocity * offset
            stamp = (epoch + timedelta(seconds=float(offset))).replace(tzinfo=None).isoformat(timespec='microseconds')
            rows.append(' '.join([stamp, *map(str, [*position, *velocity])]))
        orbit = run / 'prescribed.oem'
        orbit.write_bytes(('\r\n'.join(rows) + '\r\n').encode())
        requested['simulation']['orbit_file'] = str(orbit.resolve())
        requested['spacecraft']['state_vector'] = [*initial.tolist(), *velocity.tolist()]
        prepared, _ = prepare_payload(requested, source_dir=source_dir, run_dir=run, files_dir=files_dir)
        input_path = run / 'input.json'
        input_path.write_text(json.dumps(prepared, indent=2))
        outcome = SoapRunner(executable).run(input_path, prepared, timeout_seconds=120)
        (run / 'stdout.txt').write_text(outcome.stdout)
        (run / 'stderr.txt').write_text(outcome.stderr)
        issues = parse_soap_issues(outcome.stdout, outcome.stderr, exit_code=outcome.exit_code)
        errors = [issue for issue in issues if issue.severity == 'error']
        if variant != 'valid':
            expected = 'ORBIT_GRID' if variant == 'missing' else 'ORBIT_FORMAT'
            if not any(issue.code == expected for issue in errors):
                raise RuntimeError(f'2225_SOAP_CERTIFICATE_DIAGNOSTIC: native orbit certificate: missing expected {expected}: {errors}')
            receipts.append({'case': name, 'expected_failure': expected, 'observed_failure': True})
            continue
        report = inspect_artifacts(run, prepared)
        if errors or not report.complete:
            raise RuntimeError(f'2226_SOAP_CERTIFICATE_RUN_FAILED: native orbit certificate failed: {name}: {errors + list(report.issues)}')
        table = parse_table(run / 'ephemeris.txt')
        actual_times = np.array([(t - epoch).total_seconds() for t in table.timestamps])
        actual = np.array([table.column('coord_' + axis) for axis in 'xyz']).T
        speeds = np.array([table.column('vel_' + axis) for axis in 'xyz']).T
        position_error = float(np.max(abs(actual - (initial + actual_times[:, None] * velocity))))
        velocity_error = float(np.max(abs(speeds - velocity)))
        if len(actual_times) != len(offsets) or np.max(abs(actual_times - offsets)) > 2e-6:
            raise RuntimeError(f"1835_SOAP_REGRESSION_TIME: {name}, OEM times differ by more than 2e-6 s or row count differs")
        if position_error > 1e-6:
            raise RuntimeError(f"2245_SOAP_ORBIT_POSITION: {name}: {position_error} km")
        if velocity_error > 1e-10:
            raise RuntimeError(f"2246_SOAP_ORBIT_VELOCITY: {name}: {velocity_error} km/s")
        receipts.append({'case': name, 'rows': len(actual_times), 'max_position_error_km': position_error,
                         'max_velocity_error_km_s': velocity_error, 'position_tolerance_km': 1e-6})
    (directory / 'receipt.json').write_text(json.dumps(receipts, indent=2))
    return receipts
