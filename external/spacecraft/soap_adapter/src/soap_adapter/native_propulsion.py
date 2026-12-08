"""Нативная модель импульсных двигателей SOAP для spacecraft и svlbi.

Линейная программа HiGHS распределяет топливо. Уравнение ракеты даёт
приращение скорости при постоянных расходах и ориентации на шаге.
Модель переводит вектор скорости из связанной системы в ICRF, а величину
скорости из м/с в км/с. Изменения вносятся во временную копию исходников.
"""

import hashlib
from pathlib import Path


WHEEL_INPUT = r'''                        // Axisymmetric rotors: I = It*1 + (Iz-It)*n*n^T.
                        // Positions refer to the same body origin as spacecraft.inertia_tensor.
                        if (std::abs(inertia_diag[0] - inertia_diag[1]) > 1e-12
                            || inertia_diag[0] <= 0 || inertia_diag[2] <= 0
                            || inertia_diag[2] > 2. * inertia_diag[0] + 1e-12)
                            throw std::runtime_error("Reaction wheel requires physical axisymmetric inertia");
                        const PositionVector first_location = location;
                        const PositionVector angles_vector({std::sin(alpha), std::cos(alpha), std::sin(beta), std::cos(beta)});
                        for (int i=0; i<4; ++i) {
                            PositionVector unit({0., 0., 0., 0.}); unit[i] = 1.;
                            z_axis = Control::combineReactionWheelsBlockMomentum(unit, angles_vector, apex);
                            const double azimuth = i * M_PI / 2.;
                            PositionVector local_location({first_location[0],
                                std::cos(azimuth)*first_location[1] - std::sin(azimuth)*first_location[2],
                                std::sin(azimuth)*first_location[1] + std::cos(azimuth)*first_location[2]});
                            if (apex == "X") location = local_location;
                            else if (apex == "Y") location = PositionVector({local_location[2], local_location[0], local_location[1]});
                            else location = PositionVector({local_location[1], local_location[2], local_location[0]});
                            reaction_wheels[i] = ReactionWheel(location, alpha, beta, z_axis,
                                Matrix(3,3,{{inertia_diag[0],0.,0.},{0.,inertia_diag[1],0.},{0.,0.,inertia_diag[2]}}),
                                angvel[i], limit, mass, apex, dump_speed, acc_speed);
                            reaction_wheels[i].setNormal(z_axis);
                            for (int row=0; row<3; ++row) for (int col=0; col<3; ++col) {
                                const double diagonal = row == col ? 1. : 0.;
                                sat_inertia[row][col] += inertia_diag[0] * diagonal
                                    + (inertia_diag[2]-inertia_diag[0]) * z_axis[row] * z_axis[col]
                                    + mass * (location.dot(location)*diagonal - location[row]*location[col]);
                            }
                        }
'''


THRUSTER_METHOD = r'''bool Satellite::setThrustersMomentum(const PositionVector& request, double step)
{
    // request is the negative of the physical body torque, in N m.
    // limits store effective exhaust velocity vectors in body coordinates, m/s.
    auto fail = [](const char* message) {
        std::cerr << "#THRUSTER_ALLOCATION " << message << "\n";
        return false;
    };
    if (!std::isfinite(step) || step <= 0 || !std::isfinite(request.norm()))
        return fail("Invalid torque or integration step");
    need_for_update = true;
    if (request.norm() <= 1e-12) return true; // numerical torque tolerance, N m
    if (thrusters.empty()) return fail("Nonzero torque requires configured thrusters");
    HighsModel model;
    auto& lp = model.lp_;
    lp.num_col_ = static_cast<HighsInt>(thrusters.size());
    const bool prescribed_orbit = !getOrbitFilename().empty();
    lp.num_row_ = prescribed_orbit ? 6 : 3;
    lp.col_cost_.assign(thrusters.size(), 1.0); // minimize propellant mass, kg
    lp.col_lower_.assign(thrusters.size(), 0.0);
    lp.a_matrix_.format_ = MatrixFormat::kColwise;
    // HiGHS already initializes start_ to {0}; appending would shift every column.
    lp.a_matrix_.start_.assign(1, 0);
    for (int k=0; k<3; ++k) {
        lp.row_lower_.push_back(request[k] * step);
        lp.row_upper_.push_back(request[k] * step);
    }
    if (prescribed_orbit) for (int k=0; k<3; ++k) {
        lp.row_lower_.push_back(0.); lp.row_upper_.push_back(0.);
    }
    for (const auto& engine: thrusters) {
        const double ve = engine.getLimit().norm();
        if (!std::isfinite(ve) || ve <= 0 || !std::isfinite(engine.getMass()) || engine.getMass() < 0
            || !std::isfinite(engine.getMaxThrust()) || engine.getMaxThrust() <= 0)
            return fail("Invalid exhaust velocity, fuel or thrust limit");
        lp.col_upper_.push_back(std::min(engine.getMass(), engine.getMaxThrust() * step / ve));
        const auto arm = engine.getLocation().cross(engine.getLimit());
        for (int k=0; k<3; ++k) {
            if (!std::isfinite(arm[k])) return fail("Invalid thruster geometry");
            if (arm[k] != 0) {
                lp.a_matrix_.index_.push_back(k);
                lp.a_matrix_.value_.push_back(arm[k]);
            }
        }
        if (prescribed_orbit) for (int k=0; k<3; ++k) {
            if (engine.getLimit()[k] != 0) {
                lp.a_matrix_.index_.push_back(k + 3);
                lp.a_matrix_.value_.push_back(engine.getLimit()[k]);
            }
        }
        lp.a_matrix_.start_.push_back(static_cast<HighsInt>(lp.a_matrix_.value_.size()));
    }
    Highs allocator;
    allocator.setOptionValue("output_flag", false);
    allocator.setOptionValue("threads", 1);
    allocator.setOptionValue("parallel", "off");
    allocator.setOptionValue("primal_feasibility_tolerance", 1e-9);
    allocator.setOptionValue("dual_feasibility_tolerance", 1e-9);
    if (allocator.passModel(model) == HighsStatus::kError || allocator.run() != HighsStatus::kOk
        || allocator.getModelStatus() != HighsModelStatus::kOptimal)
        return fail("No feasible bounded thrust allocation");
    const auto& solution = allocator.getSolution().col_value;
    PositionVector angular_impulse({0., 0., 0.}), impulse({0., 0., 0.});
    double burned = 0.;
    for (size_t i=0; i<thrusters.size(); ++i) {
        const double dm = solution[i];
        if (!std::isfinite(dm) || dm < 0 || dm > lp.col_upper_[i] + 1e-12)
            return fail("Invalid fuel allocation");
        burned += dm;
        angular_impulse = angular_impulse + thrusters[i].getLocation().cross(thrusters[i].getLimit()) * dm;
        impulse = impulse - thrusters[i].getLimit() * dm;
    }
    if ((angular_impulse - request * step).norm() > std::max(1e-10, request.norm() * step * 1e-8)) {
        std::cerr << "#THRUSTER_ALLOCATION requested angular impulse=" << request * step
                  << "; allocated=" << angular_impulse << "; mass=" << burned << "\n";
        return fail("Angular impulse residual exceeds tolerance");
    }
    if (burned <= 0 || !std::isfinite(mass) || burned >= mass)
        return fail("Invalid spacecraft mass after burn");
    // A prescribed orbit cannot absorb an unmodelled translational impulse.
    if (!getOrbitFilename().empty() && impulse.norm() > 1e-10) {
        std::cerr << "#ORBIT_IMPULSE_UNSUPPORTED Nonzero thrust changes a prescribed orbit\n";
        return false;
    }
    const double new_mass = mass - burned;
    const PositionVector dv_body = impulse * (-std::log1p(-burned / mass) / burned);
    const PositionVector dv_inertial = quaternion * dv_body;
    for (size_t i=0; i<thrusters.size(); ++i) {
        thrusters[i].setStoredMomentum(solution[i]); // consumed kg in this step
        thrusters[i].setMass(thrusters[i].getMass() - solution[i]);
    }
    upd_pv = StateVector(upd_pv.getPosition(), upd_pv.getVelocity() + dv_inertial / 1000.);
    aps_propellant_used_kg += burned;
    aps_delta_v_m_s = aps_delta_v_m_s + dv_inertial;
    aps_delta_v_total_m_s += dv_inertial.norm();
    mass = new_mass;
    return true;
}
'''


def patch_propulsion(source_dir):
    """Применить после base/clock патчей, сохранив before/after каждого файла."""
    root = Path(source_dir)
    names = ("satellite.cpp", "satellite.h", "attitude_controller.h", "input.cpp",
             "attitude_integrator.cpp", "integrator.cpp", "control.cpp", "CMakeLists.txt")
    originals = {name: (root / name).read_bytes() for name in names}
    expected = {"satellite.h": "2ca3eade9759f278e712641bdbc14f3359a74176f5fa77f6abbf50f2ef0ba854",
                "attitude_controller.h": "5c674ef430b6812200b7cdddf3e67632e2934b412dc72d0d7f5db9062ba048b5",
                "input.cpp": "f839f082f9be6f33bc6f946adf2e294b44eae0c89d06ef3050c02beed1ba2e50",
                "CMakeLists.txt": "578bb3cb653bd3d0047b57c43b44e747e8756d11c8335c91d2bc45fa3076d418"}
    # Эти четыре файла base patch не меняет: exact upstream identity обязательна.
    for name, sha in expected.items():
        if hashlib.sha256(originals[name]).hexdigest() != sha:
            raise RuntimeError("SOAP propulsion patch: неверный upstream " + name)
    texts = {name: raw.decode().replace("\r\n", "\n") for name, raw in originals.items()}

    def replace(name, before, after, count=1):
        if texts[name].count(before) != count:
            raise RuntimeError("SOAP propulsion patch: изменился контекст " + name + ": " + before[:60])
        texts[name] = texts[name].replace(before, after)

    replace("satellite.cpp", '#include "stdafx.h"', '#include "stdafx.h"\n#include "Highs.h"')
    begin = texts["satellite.cpp"].index("void Satellite::setThrustersMomentum(")
    end = texts["satellite.cpp"].index("void Satellite::requestUpdate()", begin)
    texts["satellite.cpp"] = texts["satellite.cpp"][:begin] + THRUSTER_METHOD + texts["satellite.cpp"][end:]
    replace("satellite.cpp", "void Satellite::set_to_default()\n{", "void Satellite::set_to_default()\n{\n"
        "\taps_propellant_used_kg = 0.; aps_delta_v_total_m_s = 0.;\n"
        "\taps_delta_v_m_s = PositionVector({0., 0., 0.});")
    replace("satellite.h", "void setThrustersMomentum(", "bool setThrustersMomentum(")
    replace("satellite.h", "\tQuaternion quaternion;", "\tQuaternion quaternion;\n"
        "\tdouble aps_propellant_used_kg = 0.;\n"
        "\tPositionVector aps_delta_v_m_s = PositionVector({0., 0., 0.});\n"
        "\tdouble aps_delta_v_total_m_s = 0.;")
    replace("satellite.h", "Quaternion getQuaternion() const;", "Quaternion getQuaternion() const;\n"
        "\tdouble getPropellantUsedKg() const { return aps_propellant_used_kg; }\n"
        "\tPositionVector getDeltaVMs() const { return aps_delta_v_m_s; }\n"
        "\tdouble getDeltaVTotalMs() const { return aps_delta_v_total_m_s; }")
    replace("attitude_controller.h", "\tdouble mass;", "\tdouble mass;\n\tdouble max_thrust_n = 0.;")
    replace("attitude_controller.h", "\tdouble getMass() const;", "\tdouble getMass() const;\n"
        "\tdouble getMaxThrust() const { return max_thrust_n; }\n"
        "\tvoid setMaxThrust(double value) { max_thrust_n = value; }")
    old = 'limits = get_doubles(thr[i]["limits"], "pulse_engines.parameters["+std::to_string(i)+"].limits", 3);'
    replace("input.cpp", old, 'limits = get_doubles(thr[i]["effective_exhaust_velocity_body_m_s"], '
        '"pulse_engines effective_exhaust_velocity_body_m_s", 3);')
    # Restrict replacement to the pulse_engines input block, not correction engines.
    start = texts["input.cpp"].index('if (control_systems.isMember("pulse_engines")')
    end = texts["input.cpp"].index('if (control_systems.isMember("correction_engines")', start)
    block = texts["input.cpp"][start:end]
    block = block.replace('mass = thr[i]["mass"].asDouble();', 'mass = thr[i]["propellant_mass_kg"].asDouble();')
    block = block.replace('total_mass += mass;', '''const double max_thrust = thr[i]["max_thrust_n"].asDouble();
                        if (!thr[i].isMember("propellant_mass_kg") || !std::isfinite(mass) || mass < 0
                            || !std::isfinite(limits.norm()) || limits.norm() <= 0
                            || !std::isfinite(max_thrust) || max_thrust <= 0)
                            throw std::runtime_error("Invalid explicit propulsion contract");
                        thrusters[i].setMaxThrust(max_thrust);
                        total_mass += mass;''')
    texts["input.cpp"] = texts["input.cpp"][:start] + block + texts["input.cpp"][end:]
    # L3 spacecraft/svlbi: одинаковые роторы не меняют собственную инерцию
    # при обходе четырёх осей. Полный tensor складывается по теореме Штейнера.
    start = texts["input.cpp"].index('\t\t\t\t\t\tz_axis[0] = std::sin(alpha);')
    end = texts["input.cpp"].index('\t\t\t\t\t\tsat->setInertiaTensor(sat->getInertiaTensor() + sat_inertia);', start)
    texts["input.cpp"] = texts["input.cpp"][:start] + WHEEL_INPUT + texts["input.cpp"][end:]
    # Upstream Matrix::inverse допускает только строго диагональную матрицу.
    # В slew используем уже существующий native LU solve для полного Iω=H.
    replace("control.cpp", '#include<stdafx.h>', '#include<stdafx.h>\n'
        'static PositionVector aps_velocity_from_momentum(Matrix inertia, PositionVector momentum) {\n'
        '    solve(inertia, momentum); return momentum;\n}\n')
    replace("control.cpp", 'mul(sat.getInertiaTensor().inverse(), moms3d)',
            'aps_velocity_from_momentum(sat.getInertiaTensor(), moms3d)', count=5)
    # The angular rate along the unit slew axis also exists when its x component is zero.
    replace("control.cpp", "local_angvel[0] / axis[0]", "local_angvel.dot(axis)", count=4)
    replace("control.cpp", "aps_velocity_from_momentum(sat.getInertiaTensor(), moms3d)[0] / axis[0]",
            "aps_velocity_from_momentum(sat.getInertiaTensor(), moms3d).dot(axis)")
    replace("attitude_integrator.cpp", "sat.setAngularMomentum(initial_momentum);",
        "sat.setAngularMomentum(initial_momentum);\n"
        "\t\tinitial_momentum = initial_momentum + sat.getGyrostatsMomentum() + sat.getReactionWheelsBlockMomentum3d();")
    replace("attitude_integrator.cpp", "momentum_to_compensate += initial_momentum - torque * step;\n\t\tthrusters_momentum = momentum_to_compensate;",
        "momentum_to_compensate += sat.getAngularMomentum() - torque * step;\n"
        "\t\tthrusters_momentum = momentum_to_compensate / step;")
    replace("attitude_integrator.cpp", "\telapsed_time++;", "\tif (!sat.setThrustersMomentum(thrusters_momentum, step)) {\n"
        "\t\tintegration_error = true; return;\n\t}\n\telapsed_time++;")
    replace("attitude_integrator.cpp", "\tsat.setThrustersMomentum(thrusters_momentum, step);", "")
    marker = '\tos << "\\t\\t- omega_x:'
    replace("integrator.cpp", 'os << "\\t\\t- thr_:" << i+1 << "\\n";',
            'os << "\\t\\t- thr_" << i+1 << ":\\n";')
    idx = texts["integrator.cpp"].index(marker)
    header = ""
    for name, unit in [("mass_kg", "kg"), ("propellant_used_kg", "kg"),
                       ("delta_v_x_m_s", "m / s"), ("delta_v_y_m_s", "m / s"),
                       ("delta_v_z_m_s", "m / s"), ("delta_v_total_m_s", "m / s")]:
        header += f'\tos << "\\t\\t- {name}:\\n\\t\\t\\tdescription: cumulative native propulsion {name}\\n\\t\\t\\tunits: {unit}\\n";\n'
    texts["integrator.cpp"] = texts["integrator.cpp"][:idx] + header + texts["integrator.cpp"][idx:]
    replace("integrator.cpp", "<< satellite->getAngularMomentum() << '\\t' << ([&]()",
        "<< satellite->getAngularMomentum() << '\\t' << satellite->getMass() << '\\t' << satellite->getPropellantUsedKg()"
        " << '\\t' << satellite->getDeltaVMs() << '\\t' << satellite->getDeltaVTotalMs() << '\\t' << ([&]()", count=2)
    texts["CMakeLists.txt"] += '''
# APS: exact upstream HiGHS; static linkage survives atomic installation moves.
function(aps_link_propulsion_allocator)
  set(BUILD_SHARED_LIBS OFF)
  set(BUILD_TESTING OFF)
  set(BUILD_EXAMPLES OFF)
  set(FAST_BUILD ON)
  include(FetchContent)
  FetchContent_Declare(aps_highs GIT_REPOSITORY https://github.com/ERGO-Code/HiGHS.git
    GIT_TAG 364c83a51e44ba6c27def9c8fc1a49b1daf5ad5c)
  FetchContent_MakeAvailable(aps_highs)
  target_link_libraries(soap PRIVATE highs)
endfunction()
aps_link_propulsion_allocator()
'''
    receipts = []
    for name, value in texts.items():
        patched = value.replace("\n", "\r\n").encode()
        (root / name).write_bytes(patched)
        receipts.append({"file": name, "before_sha256": hashlib.sha256(originals[name]).hexdigest(),
                         "after_sha256": hashlib.sha256(patched).hexdigest()})
    return receipts
