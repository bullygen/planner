"""Show calibration values, limits and assumptions in Python and retain named provenance."""

from collections import Counter
from copy import deepcopy
import json
from math import isfinite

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
        raise PlannerError("WORLD_MEASUREMENT_SOURCE", "Укажите реестр измерений и его параметры")
    record = material[name]
    if any(
        not isinstance(fields, dict) or fields.keys() - values.keys()
        for fields in (limits or {}, choices or {}, unknown or {})
    ):
        raise PlannerError("WORLD_MEASUREMENT_BINDING", "Привяжите границы и условия к указанному измерению")
    if isinstance(assumptions, dict) and assumptions.keys() - values.keys():
        raise PlannerError("WORLD_MEASUREMENT_BINDING", "Привяжите допущение к указанному измерению")
    rows = []
    for key, value in values.items():
        if key not in record["parameters"]:
            raise PlannerError("WORLD_MEASUREMENT_SOURCE", "Укажите параметр из источника калибровки")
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
    # Astropy would turn an integer count with a physical unit into a float.
    if unit == "1" and type(number) in (int, float):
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
    values, limits, headers = {}, {}, []
    for row in rows:
        if not isinstance(row, dict) or not physical <= row.keys():
            return None
        key, unit = row["parameter_id"], row.get("unit")
        if not isinstance(key, str) or key in values or not isinstance(unit, str):
            return None
        if not isinstance(row["model_assumptions"], list):
            return None
        value, bounds = row["value"], row["parameter_bounds"]
        if bounds is not None and not isinstance(bounds, list):
            return None
        numbers = ([] if value is None else [value]) + (bounds or [])
        if any(type(number) is not float and not (unit == "1" and type(number) is int) for number in numbers):
            return None  # Полная запись сохраняет целочисленный тип величины с размерностью.
        try:
            values[key] = "None" if value is None else _quantity(value, unit)
            if bounds is not None:
                limits[key] = "[" + ", ".join(_quantity(v, unit) for v in bounds) + "]"
        except (ValueError, TypeError):
            return None
        headers.append({k: v for k, v in row.items() if k not in physical})
    keys = values.keys()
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
    for argument, entries in (("values", values), ("limits", limits)):
        if entries:
            lines.append(tab + argument + "={")
            lines.extend(tab + "    " + f"{k!r}: {v}," for k, v in entries.items())
            lines.append(tab + "},")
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


def _screen_faces(config):
    return config.get('soap_payload', {}).get('geometry', {}).get('polygons', {}).get('parameters', [])


def _screen_geometry(state, configuration):
    if not isinstance(state, dict) or not {'width_m', 'height_m', 'right_polygon_index'} <= state.keys():
        return None
    faces = _screen_faces(configuration)
    right = state['right_polygon_index']
    if type(right) is not int or not 0 < right < len(faces) or any(not isinstance(faces[i], dict) for i in (0, right)):
        return None
    dimensions = {}
    for key in ('width_m', 'height_m'):
        value = state[key]
        if isinstance(value, u.Quantity):
            value = float(value.to_value(u.m))
        if type(value) not in (int, float) or not isfinite(value) or value <= 0:
            return None
        dimensions[key] = value
    return dimensions, dimensions['width_m'] * dimensions['height_m'], faces


def screen(state, configuration, *, authored):
    """Use each screen section's dimensions for its geometric area unless the face has its own area."""
    geometry = _screen_geometry(state, configuration)
    if geometry is None:
        return None
    dimensions, area, faces = geometry
    for i in (0, state['right_polygon_index']):
        face = faces[i]
        if authored:
            face.setdefault('area', area)
        elif face.get('area') == area:
            del face['area']
    physical = ('right_polygon_index', 'mass_model', 'shadow_model', 'thermal_qualification')
    return {**dimensions, **{key: state[key] for key in physical if key in state}}


def apply_screen_dimensions(original, edited):
    """Keep separately measured face areas when the instrument's section dimensions change on the board."""
    before = original.get('provenance', {}).get('screen')
    after = edited.get('provenance', {}).get('screen')
    if not isinstance(before, dict) or not isinstance(after, dict):
        return edited
    keys = ('width_m', 'height_m')
    if not all(key in before for key in keys) or all(before[key] == after.get(key) for key in keys):
        return edited
    old = _screen_geometry(before, original.get('snapshot', {}).get('config', {}))
    if old is None:
        return edited
    result = deepcopy(edited)
    config = result['snapshot']['config']
    faces = _screen_faces(config)
    _, area, old_faces = old
    for index in (0, before['right_polygon_index']):
        if index < len(faces) and old_faces[index].get('area') == area and faces[index].get('area') == area:
            del faces[index]['area']
    if screen(after, config, authored=True) is None:
        raise PlannerError('WORLD_SCREEN_DIMENSIONS', 'Укажите положительные размеры секции экрана и правую грань')
    return result


def configuration_records(config):
    """Associate transport fields with the selected model, named instrument or exact catalogue entry."""
    from planner.plugins.twin.spacecraft.telemetry.passport import BINDINGS
    binding = config.get('parameter_registry_binding')
    registry = config.get('parameter_registry')
    rows = registry.get('parameters') if isinstance(registry, dict) else None
    if binding is None or (isinstance(binding, dict) and binding.get('validity_scope') == 'structural'
                           and isinstance(rows, list) and rows
                           and all(isinstance(row, dict) and isinstance(row.get('parameter_id'), str)
                                   and row['parameter_id'] not in BINDINGS for row in rows)):
        yield 'registry_binding', config, 'parameter_registry_binding'
    science = config.get('science')
    if isinstance(science, dict) and isinstance(science.get('radiometer'), dict):
        yield 'radiometer', science['radiometer'], 'schema_version'
    instruments = config.get('system_instruments')
    for name, instrument in instruments.items() if isinstance(instruments, dict) else ():
        fields = instrument
        for key in ('measurement_model', 'science_config', 'solar'):
            fields = fields.get(key) if isinstance(fields, dict) else None
        if isinstance(fields, dict):
            yield 'solar/' + name, fields, 'schema_version'
            context = fields.get('context')
            if isinstance(context, dict) and context.get('instrument_id') == name:
                yield 'solar_context/' + name, context, 'schema_version'
    sources = config.get('sources')
    if not isinstance(sources, list):
        return
    counts = Counter(row['source_id'] for row in sources if isinstance(row, dict) and isinstance(row.get('source_id'), str))
    for row in sources:
        if not isinstance(row, dict) or not isinstance(row.get('source_id'), str) or counts[row['source_id']] != 1:
            continue
        origin = row.get('provenance')
        if not isinstance(origin, dict) or not isinstance(origin.get('source_url'), str) or type(origin.get('line')) is not int:
            continue
        # A catalogue checksum can vouch for a direction only while the author keeps that direction.
        fields = ('source_id', 'frame', 'ra_rad', 'dec_rad')
        if not all(key in row for key in fields):
            continue
        identity = [*(row[key] for key in fields), origin['source_url'], origin['line']]
        yield 'direction/' + json.dumps(identity, ensure_ascii=False), origin, 'source_sha256'


def mounted_receiver(name, native, model, world, role):
    """Use the declared instrument model in preference to a shared single-dish profile."""
    from .program import MountedReceiver
    config = model.snapshot.config
    entry = config.get('system_instruments', {}).get(native, {})
    if not entry.get('measurement_model') and 'radiometer' in config.get('science', {}):
        from planner.plugins.science.spacecraft.radiometer_model import MountedRadiometer
        return MountedRadiometer(name, native, model, world, role)
    return MountedReceiver(name, native, model, world, role)


def receiver_modes(world, configurations, *, extract):
    """Emit a single configure call only for modes with resolved exposure names."""
    from .program import check_mode
    modes = {}
    for binding in world.get('model_bindings', []):
        native = binding.get('object_id', '')
        config = configurations.get(binding.get('input_ref'))
        if not native.startswith('instrument:') or not config:
            continue
        name = binding['component_id']
        instruments = config.get('system_instruments', {})
        entry = instruments.get(native.removeprefix('instrument:'), {})
        parameters = (entry.get('measurement_model') or {}).get('parameters', {})
        if 'mode' not in parameters:
            continue
        try:
            check_mode(name, world.get('observations', []), parameters)
        except PlannerError:
            continue  # Keep unresolved links and other providers' data in the model.
        modes[name] = {key: parameters[key] for key in ('mode', 'on', 'reference') if key in parameters}
        if extract:
            for key in modes[name]:
                del parameters[key]
    return modes
