"""Версионированные точечные исправления pinned SOAP v0.2.3 при сборке.

Upstream checkout не меняется. Проверяется SHA256 исходного файла, затем
исправляется его копия в staging. Receipt входит в паспорт native installation.
Исправляются индекс/единицы времени, преобразование команды scan в момент и
полнота telemetry. Патч propulsion исправляет импульс разгрузки, добавляет
ограниченный LP двигателей и размерностно согласованный расход/Δv.
Сборка tensor инерции осесимметричных маховиков исправлена в native input.
Вариационный attitude integrator и allocator маховиков остаются upstream.
"""

import hashlib
import os
from pathlib import Path
import subprocess


POLYGON_PATCH = Path(__file__).with_name("data") / "polygon-optics.patch"


def _apply_polygon_profile(source_dir):
    """Apply the console's polygon optics profile in the staged source tree."""
    root = Path(source_dir).resolve()
    files = [root / line.removeprefix("+++ b/") for line in POLYGON_PATCH.read_text().splitlines()
             if line.startswith("+++ b/")]
    before = {path: hashlib.sha256(path.read_bytes()).hexdigest() for path in files}
    # A staging directory can be inside the APS checkout or an independent Git clone.
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    env["GIT_CEILING_DIRECTORIES"] = str(root.parent)
    subprocess.run(["git", "apply", "--ignore-space-change", "--whitespace=nowarn", str(POLYGON_PATCH)],
                   cwd=root, env=env, check=True)
    return [{"file": path.name, "before_sha256": before[path],
             "after_sha256": hashlib.sha256(path.read_bytes()).hexdigest()} for path in files]


def apply_patches(source_dir):
    """Отказаться от применения к неизвестному исходнику или повторной обработки."""
    path = Path(source_dir) / "attitude_integrator.cpp"
    original = path.read_bytes()
    before = hashlib.sha256(original).hexdigest()
    expected = "f076e7126abcb99234bb95d28e643fc2e29b29a0ee0e903222da879b885d281e"
    if before != expected:
        raise RuntimeError("SOAP native patch: исходный attitude_integrator.cpp не совпадает с pinned v0.2.3")
    content = original.decode().replace("\r\n", "\n")
    replacements = [
        # elapsed_time здесь — число шагов, а target.start_time-time — секунды.
        ("elapsed_time = (int)std::round(-1.0 * (target.start_time - time));",
         "elapsed_time = (int)std::round((time - target.start_time) / step);"),
        # Текущее действие исполняется на [start,end); следующий target нельзя
        # выбирать за один шаг до его конца (setTarget* пишет по target_index-1).
        ("if (elapsed_time + 1 >= end_of_current_target)",
         "if (elapsed_time >= end_of_current_target)"),
        # getNextTarget возвращает sentinel без валидных time/duration. Его
        # индекс не существует в all_modes, и счётчики из него не вычисляются.
        ("auto target = sat.getNextTarget();\n\tsat.target_index++;",
         "auto target = sat.getNextTarget();\n"
         "\tif (target.mode == \"none\") {\n"
         "\t\tmode = \"none\";\n"
         "\t\tend_of_current_target = std::numeric_limits<int>::max();\n"
         "\t\telapsed_time = 0;\n"
         "\t\ttarget_acquired = true;\n"
         "\t\treturn 0;\n"
         "\t}\n\tsat.target_index++;"),
        # Новый режим нужно инициализировать ДО исполнения шага. Иначе первый
        # slew после stop читает ещё не заданные 3-векторы профиля маховиков,
        # что даёт #21 даже для штатной четырёхмаховичной конфигурации.
        # Следующая команда приобретает параметры, но не исполняется в gap.
        ("\tsat.discharge('m');",
         "\tif (elapsed_time >= end_of_current_target) {\n"
         "\t\tint res = acquire_target(sat, time, step, torque);\n"
         "\t\tif (res) return;\n"
         "\t}\n\n\tsat.discharge('m');"),
    ]
    for old, new in replacements:
        if content.count(old) != 1:
            raise RuntimeError("SOAP native patch: изменился однозначный контекст исправления")
        content = content.replace(old, new)
    patched = content.replace("\n", "\r\n").encode()
    output_path = Path(source_dir) / "integrator.cpp"
    output_original = output_path.read_bytes()
    output_before = hashlib.sha256(output_original).hexdigest()
    if output_before != "78b76ba6a39e28231474054db0acf994ee15884c2b624521fa651bba16da7752":
        raise RuntimeError("SOAP native patch: integrator.cpp не совпадает с pinned v0.2.3")
    # Fixed-step ветка должна публиковать реальный конечный отсчёт, даже если
    # interval не кратен output_step. Adaptive ветка уже содержит эту проверку.
    output_text = output_original.decode()
    if output_text.count("if (elapsed_time >= output_time - 1e-9)") != 1:
        raise RuntimeError("SOAP native patch: изменился контекст terminal telemetry")
    output_text = output_text.replace("if (elapsed_time >= output_time - 1e-9)",
                                      "if ((elapsed_time >= output_time - 1e-9) || (elapsed_time >= interval - 1e-9))")
    # В input.cpp SOAP добавляет инерцию маховиков к корпусу. Нельзя получать
    # omega делением ang_* на исходные три spacecraft.inertia_tensor.
    # getAngularVelocity хранит лишь входное значение: setAngularMomentum
    # его не обновляет. Решаем I_native * omega = H_native через native solve,
    # с полным собранным tensor, не воспроизводя его сборку в Python.
    header = ""
    for axis in "xyz":
        header += (f'\tos << "\\t\\t- omega_{axis}:\\n";\r\n'
                   f'\tos << "\\t\\t\\tdescription: body angular velocity {axis} from native state\\n";\r\n'
                   '\tos << "\\t\\t\\tunits: rad / s\\n";\r\n')
    # omega вставляется перед center_of_pressure, чтобы совпасть с data rows.
    header_point = '\tif (Torques::account_for_solar_pressure)\r\n\t{\r\n\t\tos << "\\t\\t- center_of_pressure:'
    if output_text.count(header_point) != 1:
        raise RuntimeError("SOAP native patch: изменился порядок telemetry columns")
    output_text = output_text.replace(header_point, header + header_point)
    row = "telemetry << satellite->getThrustersMomentum() << '\\t' << satellite->getAngularMomentum()"
    if output_text.count(row) != 2:
        raise RuntimeError("SOAP native patch: изменился контекст angular velocity rows")
    velocity = ("([&]() { Matrix inertia = satellite->getInertiaTensor(); "
                "PositionVector velocity = satellite->getAngularMomentum(); "
                "solve(inertia, velocity); return velocity; })()")
    output_text = output_text.replace(row, row + " << '\\t' << " + velocity)
    output_patched = output_text.encode()
    scan_path = Path(source_dir) / "satellite.cpp"
    scan_original = scan_path.read_bytes()
    scan_before = hashlib.sha256(scan_original).hexdigest()
    if scan_before != "1cdd7b2d47b42d28a74540f552d654580c35fdb999410bdbd2ce8c6ce9c563ce":
        raise RuntimeError("SOAP native patch: satellite.cpp не совпадает с pinned v0.2.3")
    scan_text = scan_original.decode()
    if scan_text.count("oi.target_momentum = scan_velocities[i];") != 2:
        raise RuntimeError("SOAP native patch: изменился контекст scan command")
    # angular velocity [rad/s] не является momentum [N m s]. Знак соответствует
    # getTargetMomentum и последующей компенсации маховиками: H_body = I*omega,
    # а положительная добавка H_wheels уменьшает H_body.
    scan_patched = scan_text.replace("oi.target_momentum = scan_velocities[i];",
        "oi.target_momentum = -1.0 * mul(inertia_tensor, scan_velocities[i]);").encode()
    control_path = Path(source_dir) / "control.cpp"
    control_original = control_path.read_bytes()
    control_before = hashlib.sha256(control_original).hexdigest()
    if control_before != "14c6c88ce086b098b638fd2d6f549b2c7054bdc9148bf847ee3474f5faf6efb4":
        raise RuntimeError("SOAP native patch: control.cpp не совпадает с pinned v0.2.3")
    control_text = control_original.decode()
    if control_text.count("speed = 3.0 * angle / 2.0 * time;") != 1:
        raise RuntimeError("SOAP native patch: изменился контекст slew speed")
    # Пиковая скорость выбранного upstream профиля имеет размерность angle/time.
    # Следующая итерация upstream уже делит angle на time; начальная не должна
    # случайно зависеть от того, превысит ли ошибочный первый пик wheel limit.
    control_patched = control_text.replace("speed = 3.0 * angle / 2.0 * time;",
                                          "speed = 3.0 * angle / (2.0 * time);").encode()
    path.write_bytes(patched)
    output_path.write_bytes(output_patched)
    scan_path.write_bytes(scan_patched)
    control_path.write_bytes(control_patched)
    orbit_files = _patch_orbit_grid(source_dir)
    from soap_adapter.native_propulsion import patch_propulsion
    propulsion_files = patch_propulsion(source_dir)
    return {"id": "soap-v0.2.3-polygon-optics-v1", "files": [
                {"file": path.name, "before_sha256": before, "after_sha256": hashlib.sha256(patched).hexdigest()},
                {"file": output_path.name, "before_sha256": output_before, "after_sha256": hashlib.sha256(output_patched).hexdigest()},
                {"file": scan_path.name, "before_sha256": scan_before, "after_sha256": hashlib.sha256(scan_patched).hexdigest()},
                {"file": control_path.name, "before_sha256": control_before, "after_sha256": hashlib.sha256(control_patched).hexdigest()},
                *orbit_files, *propulsion_files, *_apply_polygon_profile(source_dir)],
            "patch_implementation_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}


def _patch_orbit_grid(source_dir):
    """Читать подготовленную орбиту один раз и выбирать точный конец шага.

Преобразование данных OEM в GCRS и интерполяцию Эрмита выполняет Python-адаптер. Native не подставляет будущую
строку и не экстраполирует. Двухчастный Julian date сохраняется при арифметике
Time, чтобы длительные сетки не накапливали округление одного большого JD.
"""
    expected = {
        'orbit_integrator.cpp': '78e0dcf62870e6c0ba8793d579409a96c81b34fb9560e857930057cf93a3ae53',
        'orbit_integrator.h': '6839656f599023dd246976ea376e3c06214741a2c63573d32a9ba905620ff320',
        'date_time.cpp': 'cb340790aacc573a049b34481a4880b1990406a45fa4298bdd95dd02f8af7df7',
    }
    texts = {}
    for name, sha in expected.items():
        raw = (Path(source_dir) / name).read_bytes()
        if hashlib.sha256(raw).hexdigest() != sha:
            raise RuntimeError('SOAP orbit patch: исходник не совпадает с pinned v0.2.3: ' + name)
        texts[name] = raw.decode().replace('\r\n', '\n')
    header = texts['orbit_integrator.h']
    marker = '\tint getNextState(Satellite&, Time&);'
    if header.count(marker) != 1:
        raise RuntimeError('SOAP orbit patch: изменился header')
    texts['orbit_integrator.h'] = header.replace(marker, '''\tstd::string loaded_orbit_filename;
\tstd::vector<Time> orbit_times;
\tstd::vector<StateVector> orbit_states;
\tint getNextState(Satellite&, Time&);''')
    source = texts['orbit_integrator.cpp']
    start = source.index('int OrbitIntegrator::getNextState(')
    stop = source.index('\nvoid OrbitIntegrator::integrationMethod', start)
    source = source[:start] + r'''int OrbitIntegrator::getNextState(Satellite& sat, Time& t)
{
    // The adapter supplies unique samples on the exact integration grid.
    // Retain a table per integrator; rewinds use binary search, not a stale cursor.
    if (loaded_orbit_filename != sat.getOrbitFilename())
    {
        orbit_times.clear();
        orbit_states.clear();
        std::ifstream input(sat.getOrbitFilename());
        std::string line;
        bool body = false;
        while (std::getline(input, line))
        {
            if (!line.empty() && line.back() == '\r') line.pop_back();
            if (!body) { if (line == "META_STOP") body = true; continue; }
            if (line.empty()) continue;
            std::istringstream row(line);
            std::string stamp, extra;
            double x, y, z, vx, vy, vz;
            if (!(row >> stamp >> x >> y >> z >> vx >> vy >> vz) || (row >> extra))
            {
                std::cerr << "#ORBIT_FORMAT Invalid orbit row\n";
                return 1;
            }
            try {
                Time point(stamp);
                if ((!orbit_times.empty() && !(point > orbit_times.back())) ||
                    !std::isfinite(x) || !std::isfinite(y) || !std::isfinite(z) ||
                    !std::isfinite(vx) || !std::isfinite(vy) || !std::isfinite(vz))
                {
                    std::cerr << "#ORBIT_FORMAT Nonfinite or unordered orbit row\n";
                    return 1;
                }
                orbit_times.push_back(point);
                orbit_states.push_back(StateVector(std::vector<double>{x, y, z, vx, vy, vz}));
            } catch (...) {
                std::cerr << "#ORBIT_FORMAT Invalid orbit timestamp\n";
                return 1;
            }
        }
        if (!body || orbit_times.size() < 2) {
            std::cerr << "#ORBIT_FORMAT Missing orbit metadata or samples\n";
            return 1;
        }
        loaded_orbit_filename = sat.getOrbitFilename();
    }
    auto distance = [](const Time& left, const Time& right) {
        double l1, l2, r1, r2;
        iauDtf2d("UTC", left.getYear(), left.getMonth(), left.getDay(), left.getHours(), left.getMinutes(), left.getSeconds(), &l1, &l2);
        iauDtf2d("UTC", right.getYear(), right.getMonth(), right.getDay(), right.getHours(), right.getMinutes(), right.getSeconds(), &r1, &r2);
        return std::fabs(((l1 - r1) + (l2 - r2)) * 86400.0);
    };
    auto found = std::lower_bound(orbit_times.begin(), orbit_times.end(), t);
    size_t index = static_cast<size_t>(found - orbit_times.begin());
    // Microsecond tolerance only covers native decimal-date roundoff.
    if (index < orbit_times.size() && distance(orbit_times[index], t) <= 1e-6) {}
    else if (index > 0 && distance(orbit_times[index - 1], t) <= 1e-6) --index;
    else {
        std::cerr << "#ORBIT_GRID No exact orbit sample at requested step\n";
        return 1;
    }
    sat.setUpdateState(orbit_states[index]);
    sat.requestUpdate();
    return 0;
}
''' + source[stop:]
    old = '\t\tif (getNextState(sat, t))'
    if source.count(old) != 1:
        raise RuntimeError('SOAP orbit patch: изменился контекст end-of-step')
    texts['orbit_integrator.cpp'] = source.replace(old, '\t\tTime target_time = t + t_final;\n\t\tif (getNextState(sat, target_time))')
    clock = texts['date_time.cpp']
    for old, new, count in [
        ('double jd = utc1 + utc2 + dt / 86400.0;', 'double delta_days = dt / 86400.0;', 2),
        ('iauJd2cal(jd, 0.0,', 'iauJd2cal(utc1, utc2 + delta_days,', 2),
    ]:
        if clock.count(old) != count:
            raise RuntimeError('SOAP orbit patch: изменился контекст Time')
        clock = clock.replace(old, new)
    old = '\tos << time.year << \'-\' << time.month << \'-\' << time.day << "T" << time.hours << ":" << time.minutes << ":" << time.seconds;'
    if clock.count(old) != 1:
        raise RuntimeError('SOAP orbit patch: изменился контекст вывода UTC')
    # Не печатать секунды как 7e-12 и не получать "...:60" из округления
    # конца минуты. SOFA нормализует календарный перенос при заданной точности.
    clock = clock.replace(old, '''    double utc1, utc2;
    iauDtf2d("UTC", time.year, time.month, time.day, time.hours, time.minutes, time.seconds, &utc1, &utc2);
    int year, month, day, fields[4];
    iauD2dtf("UTC", 9, utc1, utc2, &year, &month, &day, fields);
    char fill = os.fill('0');
    os << std::setw(4) << year << '-' << std::setw(2) << month << '-' << std::setw(2) << day
       << 'T' << std::setw(2) << fields[0] << ':' << std::setw(2) << fields[1]
       << ':' << std::setw(2) << fields[2] << '.' << std::setw(9) << fields[3];
    os.fill(fill);''')
    texts['date_time.cpp'] = clock
    receipts = []
    for name, content in texts.items():
        raw = content.replace('\n', '\r\n').encode()
        (Path(source_dir) / name).write_bytes(raw)
        receipts.append({'file': name, 'before_sha256': expected[name], 'after_sha256': hashlib.sha256(raw).hexdigest()})
    return receipts
