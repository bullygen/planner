"""L1–L4 spacecraft: native насыщение, автоматическая разгрузка, раннее решение L1.

140 s synthetic case с моментом солнечного давления SOAP. Предел 0.9 N m s
искусственно снижен для короткой проверки; никакого flight вывода из него нет.
Второй случай использует большой предел и Pareto fuel / native wheel margin.
L4 подтверждает только completion трёхсекундной экспозиции, не SNR/Fisher.
"""

from planner.domain.simulation import native_result_view
import argparse
import json
from pathlib import Path
from planner import MissionPlanner
from planner.domain import MissionProject, TimeWindow
from planner.plugins.outer.optimization.nsga import DecisionCodec
from planner.plugins.outer.optimization.nsga import OuterOptimizer
from planner.storage.local_project_store import ProjectStore
from planner.storage.payloads import externalize
from planner.presets.spacecraft import build_spacecraft_input, resource_inputs


def build_dump_input():
    """Синтетический L2 поиск перед hard limit, с native моментом солнечного давления.

    Предел 0.9 N m s — явно искусственное ограничение этого короткого примера,
    не предел flight маховика. Начальный момент каждого ротора ниже него.
    Геометрия/SRP принадлежат установленному SOAP; модель момента в Python отсутствует.
    """
    from planner.domain import Goals

    source = build_propulsion_input()
    source.name = "automatic-dump-demo"
    config = source.snapshot.config
    initial = config["soap_payload"]["control_systems"]["reaction_wheels"]["parameters"][0]
    initial["initial_speed"] = [37.5, 12.5, -37.5, -12.5]
    config["soap_payload"]["forces"]["solar_pressure_torque"] = True
    config["wheel_momentum_limits_nms"] = [0.9] * 4
    config["transition"]["idle_hold_parameters"] = {"additional_power_w": 0.0}
    config["constraints"] = []
    config["momentum_management"] = {
        "start_grid_s": [120.0, 1.0],
        "duration_grid_s": [1.0, 20.0],
        "max_dumps": 1,
        "max_candidates": 20,
        "max_duration_updates": 3,
        "selection_order": "first_feasible_in_grid_order",
        "template": {
            "policy": {"offset_s": 70.0, "slope_s_per_mm_s": 14.0},
            "delta_v_measure": "total",
            "target_quaternion_wxyz": list(config["soap_payload"]["spacecraft"]["quaternion"]),
            "pointing_tolerance_rad": 0.0001,
            "wheel_residual_limits_nms": [0.0001] * 4,
            "angular_rate_limit_rad_s": 1e-06,
            "dump_power_w": 0.0,
            "stabilization_power_w": 0.0,
        },
    }
    science = source.goals.get("point-0").clone()
    # Учебный сеанс приёма идёт с 105 до 140 с. Внутри сеанса время экспозиции выбирает GDS.
    science.windows = [TimeWindow(name="observation-session", start_s=105.0, end_s=140.0)]
    science.parameters["pointing_tolerance_rad"] = 0.0001
    source.goals = Goals(name="science")
    source.goals.add(science)
    source.decisions["dump_start_indices"] = [-1]
    return source


def build_propulsion_input(*, stabilization_s=70.0):
    """Синтетическая разгрузка и короткая экспозиция; не flight hardware profile.

    Начальные 70 s намеренно могут оказаться недостаточными по native Δv:
    это пример обратной связи, а не заранее правильного расписания.
    """
    from planner.plugins.scheduler.spacecraft.propulsion_actions import dump_and_stabilize
    import numpy as np

    source = build_spacecraft_input(exposure_s=3.0, scan_count=1)
    source.name = "dump-stabilization-demo"
    source.snapshot.horizon_s = 140.0
    config = source.snapshot.config
    payload = config["soap_payload"]
    payload["simulation"].update(interval=140.0, step=0.25, output_step=0.25)
    payload["forces"] = {key: False for key in payload["forces"]}
    wheel = payload["control_systems"]["reaction_wheels"]["parameters"][0]
    wheel.update(initial_speed=[100.0, -50.0, 25.0, -75.0], dump_speed=0.2)
    engines = []
    for axis in range(3):
        for lever in (-1.0, 1.0):
            for exhaust in (-1.0, 1.0):
                r, ve = (np.zeros(3), np.zeros(3))
                r[(axis + 2) % 3], ve[(axis + 1) % 3] = (lever, 2000.0 * exhaust)
                engines.append(
                    {
                        "position": r.tolist(),
                        "effective_exhaust_velocity_body_m_s": ve.tolist(),
                        "propellant_mass_kg": 2.0,
                        "max_thrust_n": 2.0,
                    }
                )
    payload["control_systems"]["pulse_engines"] = {"count": len(engines), "parameters": engines}
    config["resources"] = resource_inputs(140.0)
    config["resources"].update(initial_propellant_kg=24.0, propellant_reserve_kg=1.0)
    goals, constraints = dump_and_stabilize(
        name="recovery",
        dump_duration_s=20.0,
        stabilization_duration_s=stabilization_s,
        policy={"offset_s": 70.0, "slope_s_per_mm_s": 14.0},
        delta_v_measure="total",
        target_quaternion_wxyz=payload["spacecraft"]["quaternion"],
        pointing_tolerance_rad=1e-05,
        wheel_residual_limits_nms=[1e-06] * 4,
        angular_rate_limit_rad_s=1e-07,
        dump_power_w=0.0,
        stabilization_power_w=0.0,
    )
    science = source.goals.get_items()[0].clone()
    constraints.append({"name": "observe-after-recovery", "kind": "hard", "approval_state": "draft",
                        "expression": {"kind": "precedence", "before": "recovery:stabilize",
                                       "after": science.name, "min_gap_s": 0.}})
    goals.add(science)
    config["constraints"] = constraints
    source.goals = goals
    return source


# Параметры питания, накопителей, тепловой модели и топлива:
# battery: заряд/ёмкость/резерв в Ah, напряжение в V, КПД безразмерны;
# storage: ёмкости в byte, mapping связывает полосы приёмников с накопителями;
# formatter/base_power_w: мощности в W; числа здесь — явные допущения примера;
# solar_array: эффективная электрическая площадь 8.17 m^2 задана отдельно
# от геометрических панелей SOAP; для своего аппарата согласуйте эти входы.
# thermal: температуры K, теплоёмкость J/K, площадь радиатора m^2, потоки W;
# initial_propellant_kg/propellant_reserve_kg: начальная масса и резерв топлива.
def export_example(output, items):
    """Переносимый bundle с SHA blobs: полный native trace не дублируется в JSON."""
    store = ProjectStore(output.with_suffix(".store"))
    project_id = "automatic-momentum"
    if not store.project_path(project_id).exists():
        store.create(project_id, "Автоматическая разгрузка")
    project = MissionProject(name=project_id)
    project.create_item()
    project.get_item("metadata").title = "Автоматическая разгрузка"
    for item in items:
        if item.name not in {entry.name for entry in project.get_items()}:
            project.add_item(externalize(item, store, project_id))
    store.save(project_id, project)
    bundle = output.with_suffix(".tar.gz")
    store.export_bundle(project_id, bundle)
    return bundle


def main(output):
    source = build_dump_input()
    source.snapshot.profile.observation = "single_dish"
    source.snapshot.profile.science = "single_dish_completion"
    baseline = source.clone()
    baseline.name = "without-momentum-management"
    baseline.snapshot.config.pop("momentum_management")
    project = MissionProject(name="automatic-momentum")
    planner = MissionPlanner(project)
    rejected = planner.schedule(baseline)
    saturation = [v for v in rejected.violations if v.code == "1632_WHEEL_SATURATION"]
    assert rejected.status != "FEASIBLE" and saturation
    assert not any((v.code == "1631_WHEEL_INITIAL_LIMIT" for v in rejected.violations))
    project.add_item(source)
    automatic = planner.evaluate(source)
    assert automatic.feasible and automatic.twin.success
    dump = next((a for a in automatic.schedule.actions if a.kind == "momentum_dump"))
    stabilization = next((a for a in automatic.schedule.actions if a.kind == "stabilize_after_dump"))
    assert dump.start_s < min((v.time_range[0] for v in saturation))
    assert dump.duration_s == 20.0 and stabilization.duration_s > 70.0
    assert automatic.science.metrics["science_completion"] == 1.0
    receipt = {
        "baseline_status": rejected.status,
        "first_saturation_s": min((v.time_range[0] for v in saturation)),
        "initial_wheel_momenta_nms": [0.8955, 0.2985, -0.8955, -0.2985],
        "wheel_limit_nms": 0.9,
        "automatic_status": automatic.schedule.status,
        "native_success": automatic.twin.success,
        "actions": [a.to_dict() for a in automatic.schedule.actions],
        "momentum_search": automatic.schedule.diagnostics["momentum_search"],
        "momentum_dumps": automatic.twin.final_state["momentum_dumps"],
        "science_metrics": automatic.science.metrics,
        "soap_result": native_result_view(automatic.twin.provenance["soap_result"]),
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(receipt, ensure_ascii=False, indent=2))
    high_margin = source.clone()
    high_margin.name = "early-dump-tradeoff"
    high_margin.snapshot.config["wheel_momentum_limits_nms"] = [149.9664] * 4
    high_margin.snapshot.config["objectives"] = [
        {
            "name": "fuel_remaining",
            "source": "telemetry",
            "metric": "propellant_kg",
            "reduction": "min",
            "direction": "max",
            "unit": "kg",
        },
        {
            "name": "wheel_1_margin",
            "source": "telemetry",
            "metric": "wheel_1_margin_nms",
            "reduction": "min",
            "direction": "max",
            "unit": "N m s",
        },
    ]
    project.add_item(high_margin)
    variables = [{"kind": "decision", "path": ["dump_start_indices", 0], "type": "int", "bounds": [-1, 1]}]
    codec = DecisionCodec(high_margin, variables)
    no_early = planner.evaluate(codec.decode([-1.0]))
    early = planner.evaluate(codec.decode([1.0]))
    assert no_early.feasible and early.feasible
    assert not any((a.kind == "momentum_dump" for a in no_early.schedule.actions))
    assert len([a for a in early.schedule.actions if a.kind == "momentum_dump"]) == 1
    assert early.schedule.diagnostics["momentum_search"]["trigger"] == "outer_request"
    assert codec.repaired([1.0], early).tolist() == [1.0]
    assert no_early.objectives["fuel_remaining"] > early.objectives["fuel_remaining"]
    assert early.objectives["wheel_1_margin"] > no_early.objectives["wheel_1_margin"]
    directory = output.with_suffix("").with_name(output.stem + "-outer")
    optimized = OuterOptimizer().optimize(
        high_margin, variables, planner.evaluate, directory, generations=2, population=6
    )
    assert optimized["front"]
    receipt.update(
        early_choice={
            "without_dump": no_early.objectives,
            "with_dump": early.objectives,
            "repaired_decisions": early.schedule.repaired_decisions,
        },
        outer=optimized,
        applicability=[
            "synthetic 140 s, native solar-pressure torque, artificial 0.9 N m s limit",
            "multiple dumps verified separately by protocol tests; not a multiday mission acceptance",
            "L4 is Single Dish exposure completion proxy, not SNR or Fisher information",
            "Pareto uses measured fuel and wheel-1 margin; no normalized safety score",
        ],
    )
    bundle = export_example(
        output,
        [
            source,
            rejected,
            automatic.schedule,
            automatic.twin,
            automatic.science,
            automatic,
            high_margin,
            no_early,
            early,
        ],
    )
    receipt["portable_bundle"] = str(bundle)
    output.write_text(json.dumps(receipt, ensure_ascii=False, indent=2))
    print(
        json.dumps(
            {
                "status": automatic.schedule.status,
                "dump_start_s": dump.start_s,
                "stabilization_s": stabilization.duration_s,
                "first_saturation_s": receipt["first_saturation_s"],
                "early_tradeoff": receipt["early_choice"],
                "outer_front_count": len(optimized["front"]),
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output", type=Path, default=Path("build/certification/automatic-momentum-native.json")
    )
    main(parser.parse_args().output)
