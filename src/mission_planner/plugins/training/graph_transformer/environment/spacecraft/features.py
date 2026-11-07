"""Training features spacecraft/svlbi: явные исходные значения, без surrogate physics."""

import math


def state_features(configuration):
    """Отсутствующие величины не вычисляются; graph contract хранит missing flags."""
    resources = configuration.get("resources", {})
    spacecraft = configuration.get("soap_payload", {}).get("spacecraft", {})
    output = {}
    if "battery" in resources:
        output["battery_charge_ah"] = resources["battery"]["initial_charge_ah"]
        output["battery_reserve_margin_ah"] = output["battery_charge_ah"] - resources["battery"]["reserve_ah"]
    if "initial_propellant_kg" in resources:
        output["propellant_kg"] = resources["initial_propellant_kg"]
    if "storage" in resources:
        output["memory_free_bytes"] = sum(resources["storage"]["capacity_bytes"]) - sum(resources["storage"]["initial_used_bytes"])
    if resources.get("thermal") is not None:
        output["temperature_k"] = resources["thermal"]["initial_temperature_k"]
    for prefix, values in (("quaternion", spacecraft.get("quaternion", [])),
                           ("angular_velocity", spacecraft.get("angular_velocity", [])),
                           ("position_km", spacecraft.get("state_vector", [])[:3]),
                           ("velocity_km_s", spacecraft.get("state_vector", [])[3:])):
        output.update({f"{prefix}_{i}": value for i, value in enumerate(values)})
    return output


def telemetry_features(configuration, row):
    """Явные omega_* SOAP имеют приоритет перед преобразованием момента корпуса.

Для строки без omega_* используется H_body=I_body*omega_body: ang_* — момент
корпуса, не скорость/момент RW. SOAP payload задаёт диагональный inertia_tensor
в kg*m². Пропущенные/неконечные явные скорости не восстанавливаются по ang_*.
"""
    moments = [row.get("ang_" + axis) for axis in "xyz"]
    inertia = configuration.get("soap_payload", {}).get("spacecraft", {}).get("inertia_tensor", [])
    output = {}
    if any('omega_' + axis in row for axis in 'xyz'):
        output.update({f'angular_velocity_{i}': row['omega_' + axis]
                       for i, axis in enumerate('xyz') if type(row.get('omega_' + axis)) in (int, float)
                       and math.isfinite(row['omega_' + axis])})
    elif (len(inertia) == 3 and all(type(value) in (int, float) and math.isfinite(value) for value in moments)
            and all(type(value) in (int, float) and math.isfinite(value) and value > 0 for value in inertia)):
        output.update({f"angular_velocity_{i}": moment / diagonal for i, (moment, diagonal) in enumerate(zip(moments, inertia))})
    # Канонические каналы составного L3 и имена native SOAP принадлежат этому
    # адаптеру. Общий decoder не приписывает эти единицы телеметрии другого прибора.
    from mission_planner.plugins.training.graph_transformer.model.graph import STATE_FEATURES
    output.update({key: row[key] for key in STATE_FEATURES if key in row and row[key] is not None})
    for key, columns in (("quaternion", [f"quat_{axis}" for axis in "wxyz"]),
                         ("position_km", [f"coord_{axis}" for axis in "xyz"]),
                         ("velocity_km_s", [f"vel_{axis}" for axis in "xyz"])):
        if all(column in row for column in columns):
            output.update({f"{key}_{i}": row[column] for i, column in enumerate(columns)})
    wheels = [abs(value) for key, value in row.items() if key.startswith("rw_") and key[3:].isdigit()
              and type(value) in (int, float) and math.isfinite(value)]
    if wheels:
        output["wheel_momentum_max_nms"] = max(wheels)
    return output
