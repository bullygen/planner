"""Show calibration values, limits and assumptions in Python and retain named provenance."""

from copy import deepcopy

from astropy import units as u

from planner.errors import PlannerError


def _scalar(value, unit):
    if isinstance(value, u.Quantity):
        return value.to_value(u.Unit(unit)).item()
    return value


def calibration(material, name, values, *, limits=None, choices=None, assumptions=None, unknown=None,
                status=None, fidelity=None, scope=None):
    """Build the same instrument registry from editable quantities and the named source records."""
    if name not in material or not isinstance(values, dict):
        raise PlannerError("WORLD_SOURCE_INVALID", "Укажите реестр измерений и его параметры")
    record = material[name]
    if any(
        not isinstance(fields, dict) or fields.keys() - values.keys()
        for fields in (limits or {}, choices or {}, unknown or {})
    ):
        raise PlannerError("WORLD_SOURCE_INVALID", "Привяжите границы и условия к указанному измерению")
    if isinstance(assumptions, dict) and assumptions.keys() - values.keys():
        raise PlannerError("WORLD_SOURCE_INVALID", "Привяжите допущение к указанному измерению")
    rows = []
    for key, value in values.items():
        if key not in record["parameters"]:
            raise PlannerError("WORLD_SOURCE_INVALID", "Укажите параметр из источника калибровки")
        fields = {**record["defaults"], **record["parameters"][key]}
        if status is not None:
            fields["calibration_status"] = status[key] if isinstance(status, dict) else status
        unit = fields["unit"]
        bounds = (limits or {}).get(key)
        rows.append(
            {
                **fields,
                "parameter_id": key,
                "value": _scalar(value, unit),
                "parameter_bounds": None if bounds is None else [_scalar(v, unit) for v in bounds],
                "allowed_values": (choices or {}).get(key),
                "unknown_reason": (unknown or {}).get(key),
                "model_assumptions": deepcopy(
                    assumptions.get(key, []) if isinstance(assumptions, dict) else assumptions or []
                ),
            }
        )
    registry = dict(record["registry"])
    if fidelity is not None:
        registry["model_fidelity"] = fidelity
    if scope is not None:
        registry["validity_scope"] = scope
    return {**registry, "parameters": rows}


def _quantity(number, unit):
    if unit == "1" or number is None:
        return repr(number)
    parsed = u.Unit(unit)
    symbol = "u." + unit if unit.isidentifier() and getattr(u, unit, None) == parsed else f"u.Unit({unit!r})"
    return f"{number!r} * {symbol}"


def calibration_source(registry, material, indent):
    """Render a measured registry when the scientific values and named records cover its original shape."""
    rows = registry.get("parameters", [])
    identity = registry.get("registry_id")
    physical = {
        "parameter_id",
        "value",
        "parameter_bounds",
        "allowed_values",
        "unknown_reason",
        "model_assumptions",
    }
    if not isinstance(identity, str) or not isinstance(rows, list) or not rows:
        return None
    if not all(
        isinstance(row, dict)
        and physical <= row.keys()
        and isinstance(row.get("unit"), str)
        and isinstance(row["model_assumptions"], list)
        for row in rows
    ):
        return None
    keys = [r["parameter_id"] for r in rows]
    if not all(isinstance(key, str) for key in keys) or len(set(keys)) != len(keys):
        return None
    if any(row["value"] is not None and type(row["value"]) not in (int, float) for row in rows):
        return None
    if any(
        row["parameter_bounds"] is not None
        and (
            not isinstance(row["parameter_bounds"], list)
            or any(
                type(v) not in (int, float) or type(v) is int and row["unit"] != "1"
                for v in row["parameter_bounds"]
            )
        )
        for row in rows
    ):
        return None
    try:
        expressions = [_quantity(row["value"], row["unit"]) for row in rows]
    except (ValueError, TypeError):
        return None
    # Preserve the numeric type of a stored count. Counts without a unit keep their native literal.
    if any(type(r["value"]) is int and r["unit"] != "1" for r in rows):
        return None
    headers = [{k: v for k, v in row.items() if k not in physical} for row in rows]
    qualifiers = {}
    if all(isinstance(header.get("calibration_status"), str) for header in headers):
        statuses = [header.pop("calibration_status") for header in headers]
        qualifiers["status"] = statuses[0] if all(v == statuses[0] for v in statuses) else dict(zip(keys, statuses))
    common = {k: v for k, v in headers[0].items() if all(k in h and h[k] == v for h in headers[1:])}
    registry_header = {k: v for k, v in registry.items() if k != "parameters"}
    for argument, key in (("fidelity", "model_fidelity"), ("scope", "validity_scope")):
        if isinstance(registry_header.get(key), str):
            qualifiers[argument] = registry_header.pop(key)
    source = {
        "registry": registry_header,
        "defaults": common,
        "parameters": {k: {f: v for f, v in h.items() if f not in common} for k, h in zip(keys, headers)},
    }
    name = identity
    suffix = 2
    while name in material and material[name] != source:
        name = f"{identity} {suffix}"
        suffix += 1
    material[name] = source
    tab = " " * (indent + 4)
    lines = ["world.calibration(", tab + f"name={name!r},"]
    lines.extend(tab + f"{key}={value!r}," for key, value in qualifiers.items())
    lines.append(tab + "values={")
    lines.extend(tab + "    " + f"{key!r}: {expression}," for key, expression in zip(keys, expressions))
    lines.append(tab + "},")
    limits = {
        r["parameter_id"]: "[" + ", ".join(_quantity(v, r["unit"]) for v in r["parameter_bounds"]) + "]"
        for r in rows
        if r["parameter_bounds"] is not None
    }
    if limits:
        lines.extend(
            [tab + "limits={", *(tab + "    " + f"{k!r}: {v}," for k, v in limits.items()), tab + "},"]
        )
    for arg, key in (("choices", "allowed_values"), ("unknown", "unknown_reason")):
        fields = {r["parameter_id"]: r[key] for r in rows if r[key] is not None}
        if fields:
            lines.append(tab + f"{arg}={fields!r},")
    assumptions = [r["model_assumptions"] for r in rows]
    if any(assumptions):
        common_notes = all(v == assumptions[0] for v in assumptions[1:])
        notes = assumptions[0] if common_notes else {k: v for k, v in zip(keys, assumptions) if v}
        lines.append(tab + f"assumptions={notes!r},")
    lines.append(" " * indent + ")")
    return "\n".join(lines)
