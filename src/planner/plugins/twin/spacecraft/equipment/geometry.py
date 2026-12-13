"""L3 spacecraft/svlbi: ограничения ориентации и геометрия downlink по SOAP trace.

ВИРК-М — прибор КА; механическая видимость не подтверждает динамику привода.
Модель антенн наземного планировщика сюда не включена.
"""

import numpy as np

from planner.domain import Violation
from planner.errors import PlannerError
from planner.physics.astrometry.geometry import eop_values
from planner.physics.spacecraft.orientation import orientation_margins_batch
from planner.physics.spacecraft.orientation import virk_geometry_batch
from planner.physics.spacecraft.orientation import validate_orientation_configuration
from planner.physics.spacecraft.orientation import direction_rate_lower_bound


GEOMETRY_BATCH_SIZE = 4096


def geometry_trace(schedule, rows):
    """Проверить все опубликованные точки; grid resolution остаётся в provenance."""
    config, errors = schedule.scenario.config, []

    def fail(code, message, row=None, action=None, observed=None):
        """Причина и время используются execution mask и L2 repair."""
        errors.append(Violation(name=f"geometry-{len(errors)}", code=code, message=message,
                                activity_ids=[action.name] if action else [], observed=observed,
                                time_range=[row["time_s"], row["time_s"]] if row else []))

    if not rows:
        fail("1495_TELEMETRY_MISSING", "Нет эфемерид и ориентации КА")
        return errors
    orientation = config.get("orientation")
    if not isinstance(orientation, dict):
        fail("0844_ORIENTATION_INPUT_MISSING", "Нужны оси телескопа, угловые пределы и описание экрана")
        return errors
    if orientation.get("frame") != "geometric_ICRF" or orientation.get("ephemeris") != "astropy_builtin":
        fail("0846_ORIENTATION_MODEL_UNSUPPORTED", "Укажите поддерживаемую геометрическую ICRF модель и её область применимости")
        return errors
    try:
        validate_orientation_configuration(orientation)
    except PlannerError as error:
        fail(error.code, error.message)
        return errors
    provenance = orientation.get("provenance", {})
    if not schedule.scenario.sandbox and (not isinstance(provenance, dict) or provenance.get("shield_geometry_confirmed") is not True
                                          or not orientation["shield_face_constraints"]):
        fail("1195_SHIELD_GEOMETRY_UNCONFIRMED", "Production требует подтверждённой геометрии асимметричного экрана")
    if not schedule.scenario.sandbox and any(value > 80 for value in orientation["max_anti_body_angle_deg"].values()):
        fail("0843_ORIENTATION_INPUT_INVALID", "Проектные пределы Sun/Earth/Moon не могут быть ослаблены выше 80° в production")
        return errors
    eop = eop_values(config)
    downlinks = [a for a in schedule.actions if a.kind.startswith("downlink")]
    previous_directions = {}  # Одна опора на link/action, включая границу пакетов.
    # Ограничить временные массивы; каждый исходный отсчёт проверяется один раз.
    # Это пакетный вызов тех же Astropy/ERFA функций, без прореживания trace.
    for begin in range(0, len(rows), GEOMETRY_BATCH_SIZE):
        batch = rows[begin:begin + GEOMETRY_BATCH_SIZE]
        offsets = np.array([r["time_s"] for r in batch])
        quaternions = np.array([[r[f"quat_{axis}"] for axis in "wxyz"] for r in batch])
        positions = np.array([[r[f"coord_{axis}"] for axis in "xyz"] for r in batch]) * 1000.
        # Допуск нормы совпадает с публичным контрактом adapter.outputs._final_state.
        # SciPy сам нормирует quaternion; испорченную строку нельзя так скрыть.
        if (not np.isfinite(offsets).all() or not np.isfinite(quaternions).all() or not np.isfinite(positions).all()
                or not np.allclose(np.linalg.norm(quaternions, axis=1), 1., atol=1e-3, rtol=0)):
            fail("0847_ORIENTATION_TELEMETRY_INVALID", "Нужны конечные время/координаты и единичные native кватернионы")
            continue
        try:
            values = orientation_margins_batch(quaternions, positions, schedule.scenario.epoch_utc, offsets, orientation, dut1_s=eop[2])
        except (PlannerError, ValueError) as error:
            fail("0847_ORIENTATION_TELEMETRY_INVALID", "Не удалось определить геометрию по native отсчётам", observed=str(error))
            continue
        connections = [[] for _ in batch]
        for action in downlinks:
            selected = np.flatnonzero((action.start_s <= offsets) & (offsets <= action.get_end_s()))
            if not len(selected):
                continue
            links = action.parameters.get("ground_links", [])
            if not links:
                for index in selected:
                    connections[index].append((action, None))
            for link_index, link in enumerate(links):
                try:
                    views = virk_geometry_batch(quaternions[selected], positions[selected], link["station_ecef_m"],
                        schedule.scenario.epoch_utc, offsets[selected], eop, link["mount"])
                    if not schedule.scenario.sandbox and views[0]["max_direction_rate_deg_s"] > .25:
                        raise PlannerError("VIRK_CONFIGURATION_INVALID", "Production предел направления ВИРК-М не может превышать 0.25 deg/s")
                except (KeyError, TypeError, ValueError, PlannerError) as error:
                    fail("1624_VIRK_CONFIGURATION_INVALID", "Неверная геометрия или пределы ВИРК-М", action=action, observed=str(error))
                    continue
                for index, view in zip(selected, views):
                    key = (action.name, link_index)
                    view.update(action_id=action.name, link_index=link_index, direction_rate_status="insufficient_samples")
                    current = (float(offsets[index]), view["direction_mount"])
                    previous = previous_directions.get(key)
                    if previous is not None:
                        try:
                            rate = direction_rate_lower_bound(previous[1], current[1], current[0] - previous[0])
                            view["minimum_mean_direction_rate_deg_s"] = rate
                            view["direction_rate_interval_s"] = [previous[0], current[0]]
                            view["direction_rate_status"] = ("exceeded" if rate > view["max_direction_rate_deg_s"] + 1e-12
                                                              else "necessary_bound_satisfied")
                        except PlannerError as error:
                            fail(error.code, error.message, batch[index], action)
                    previous_directions[key] = current
                    connections[index].append((action, view))
        for index, row in enumerate(batch):
            margins = {key: float(array[index]) for key, array in values.items()}
            row.update(margins)
            if any(value < 0 for value in margins.values()):
                fail("0845_ORIENTATION_LIMIT", "Нарушен угловой предел телескопа/экрана", row, observed=margins)
            for action, view in connections[index]:
                if view is None:
                    fail("0324_DOWNLINK_GEOMETRY_MISSING", "Downlink требует станций и конфигурации ВИРК-М", row, action)
                    continue
                row.setdefault("downlink_geometry", []).append(view)
                if not view["radio_visible"] or not view["mechanically_visible"]:
                    fail("0326_DOWNLINK_NOT_VISIBLE", "Станция вне радиовидимости или механических пределов ВИРК-М", row, action, view)
                if view["direction_rate_status"] == "exceeded":
                    fail("0740_MOUNT_DIRECTION_RATE_LIMIT", "Требуемая средняя скорость направления ВИРК-М уже превышает предел", row, action, view)
                    errors[-1].time_range = view["direction_rate_interval_s"]
                # Механическая геометрия не подтверждает неизвестный привод.
                if not schedule.scenario.sandbox:
                    fail("0742_MOUNT_DYNAMICS_UNKNOWN", "Динамический запас привода ВИРК-М не подтверждён", row, action)
    if any('axis_drive' in link.get('mount', {}) for action in downlinks for link in action.parameters.get('ground_links', [])):
        from planner.plugins.twin.spacecraft.radio.transmitter_axes import tracker_trace
        errors.extend(tracker_trace(schedule, rows, eop))
    return errors
