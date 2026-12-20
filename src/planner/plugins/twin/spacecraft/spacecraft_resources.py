"""Ресурсы КА: документированные режимы форматтера и причинные C++ балансы.

Уровень L3. Варианты spacecraft/svlbi; для antennaarray этот модуль не нужен.
АКБ/тепловой баланс описывают КА. Таблица форматтера GP2–5 и групповые SSD
относятся к аппаратуре svlbi; обычный spacecraft задаёт свой inventory явно.

Память — bytes, скорость каналов — bit/s, ёмкость АКБ — Ah, температура — K.
Незаданные напряжение, тепловые коэффициенты или routing потоков не угадываются.
"""

import math
from copy import deepcopy
from functools import partial
from heapq import merge
from itertools import count, groupby, pairwise, takewhile

import numpy as np

from planner.domain import Violation
from planner.physics.instrumentation.instrument_bands import cryogenic_groups, declared_receiver_groups
from planner.physics.spacecraft.solar import solar_array_power
from planner.errors import PlannerError
from planner.plugins.twin.spacecraft import _resource_core
from planner.plugins.twin.spacecraft.equipment.hardware import (
    cryocooler_available, data_losses, disabled_bands, hardware_timeline,
    nonnegative, piecewise_value, profile_edges,
)
from planner.plugins.twin.spacecraft.radio.downlink import duplicate_groups, transfer_flows, transmitted_volumes
from planner.plugins.twin.spacecraft.telemetry.units import SOLAR_ARRAY
from planner.ports.schema import finite_number

AUTHORITATIVE_MODE_POWER_W = {
    ("GP2",): 640., ("GP3",): 1248., ("GP4",): 1248., ("GP5",): 1248.,
    ("GP2", "GP4", "GP5"): 3060., ("GP3", "GP4", "GP5"): 3624.,
}


def _routing(fractions, groups):
    if (len(fractions) != groups or any(not finite_number(x) or x < 0 for x in fractions)
            or not math.isclose(sum(fractions), 1., rel_tol=0., abs_tol=1e-12)):
        raise PlannerError("STORAGE_ROUTING_INVALID", "Конечные неотрицательные доли по группам должны давать 1")
    return np.asarray(fractions)


def formatter_power(configuration, bands):
    """Известная агрегатная таблица имеет приоритет над суммой одиночных режимов."""
    key = tuple(sorted(set(bands)))
    if len(key) != len(bands) or any(band not in declared_receiver_groups(configuration) for band in key):
        raise PlannerError("BAND_INVALID", "Неизвестный или повторный диапазон")
    explicit = configuration.get("authoritative_mode_power_w", {})
    label = "+".join(key)
    if label in explicit:
        return {"power_w": nonnegative(explicit[label], label), "status": "authoritative", "source": "project"}
    if key in AUTHORITATIVE_MODE_POWER_W:
        return {"power_w": AUTHORITATIVE_MODE_POWER_W[key], "status": "authoritative",
                "source": "vision_svlbi: аппаратные агрегаты; требует flight confirmation"}
    if not key:
        return {"power_w": nonnegative(configuration["idle_power_w"], "idle_power_w"), "status": "configured", "source": "project"}
    counts = configuration.get("component_counts_by_mode", {}).get(label)
    if counts is None:
        raise PlannerError("PHYSICAL_INPUT_MISSING", "Нужен component inventory неизвестного режима", mode=label)
    unit_power = configuration.get("component_unit_power_w", {})
    if not counts or any(name not in unit_power for name in counts):
        raise PlannerError("PHYSICAL_INPUT_MISSING", "Нужны состав режима и мощности всех его компонентов", mode=label)
    if any(type(value) is not int or value < 0 for value in counts.values()):
        raise PlannerError("PHYSICAL_INPUT_INVALID", "Количество устройств — целое неотрицательное число")
    power = sum(value * nonnegative(unit_power[name], name) for name, value in counts.items())
    return {"power_w": nonnegative(power, label),
            "status": "derived", "source": "component_inventory"}


def recording_rates(streams, groups, *, parameter_registry=None):
    """Сумма fs·nbits·nstreams·(1 real или 2 IQ), с явным распределением по SSD groups."""
    if type(groups) is not int or groups < 1:
        raise PlannerError("STORAGE_INVALID", "Число групп — положительное целое")
    rates = np.zeros(groups)
    for stream in streams:
        if stream.get('representation') == 'encoded':
            from planner.plugins.parameters import ParameterRegistry
            if parameter_registry is None or not isinstance(stream.get('rate_parameter'), str):
                raise PlannerError('RECORDING_RATE_UNKNOWN', 'Encoded поток требует rate_parameter и паспорт')
            registry = parameter_registry if isinstance(parameter_registry, ParameterRegistry) else ParameterRegistry.from_dict(parameter_registry)
            rate = registry.get(stream['rate_parameter']).require_value('bit/s') / 8
            if rate <= 0:
                raise PlannerError('SAMPLING_INVALID', 'Темп encoded потока должен быть положительным')
            routing = _routing(stream['group_fractions'], groups)
            overflow = 'Переполнение темпа записи'
        else:
            if stream["representation"] not in ("real", "iq") or type(stream["bits_per_sample"]) is not int or stream["bits_per_sample"] != 2:
                raise PlannerError("SAMPLING_INVALID", "Нужно явное real/IQ и двухбитовое квантование")
            routing = _routing(stream["group_fractions"], groups)
            fs, channels = stream["sample_rate_hz"], stream["streams"]
            if (not finite_number(fs) or fs <= 0
                    or type(channels) is not int or channels <= 0):
                raise PlannerError("SAMPLING_INVALID", "Частота дискретизации и число потоков положительны")
            rate = nonnegative(fs * stream["bits_per_sample"] * channels * (2 if stream["representation"] == "iq" else 1) / 8, "recording_rate")
            overflow = "Переполнение суммарной скорости записи"
        rates += routing * rate
        if not np.isfinite(rates).all():
            raise PlannerError("SAMPLING_INVALID", overflow)
    return rates


def resource_intervals(horizon_s, quantum_s, event_edges):
    """Слить регулярную сетку с событиями без массива/списка всех её узлов.

    Дополнительная память сетки O(1), событий O(N_events). Сама выходная
    телеметрия остаётся O(N_samples); общий лимит задания по-прежнему необходим.
    """
    regular = _regular_times(horizon_s, quantum_s)
    return _merge_events(horizon_s, regular, event_edges)


def _regular_times(horizon_s, quantum_s):
    if not math.isfinite(horizon_s) or horizon_s < 0 or not math.isfinite(quantum_s) or quantum_s <= 0:
        raise PlannerError("TIME_INVALID", "Нужны конечный горизонт ≥ 0 и шаг > 0")
    return takewhile(lambda instant: instant < horizon_s, (index * quantum_s for index in count()))


def _merge_events(horizon_s, regular, event_edges):
    events = sorted({0., horizon_s, *(t for t in event_edges if 0 <= t <= horizon_s)})
    return pairwise(instant for instant, _ in groupby(merge(regular, events)))


def _solar_profile(config, horizon_s):
    """Ровно один источник выработки: готовая мощность на шине либо фотоэлементы."""
    if ("solar_generation_w" in config) == ("solar_array" in config):
        raise PlannerError("SOLAR_INPUT_INVALID", "Задайте ровно один из solar_generation_w и solar_array")
    if "solar_generation_w" in config:
        return config["solar_generation_w"], {"status": "configured", "source": "explicit_bus_power_profile",
                                               "flight_value_confirmed": None}
    model = config["solar_array"]
    required = {*SOLAR_ARRAY, "illumination_model", "source", "flight_value_confirmed"}
    if (required - model.keys() or not isinstance(model["source"], str) or not model["source"].strip()
            or type(model["flight_value_confirmed"]) is not bool):
        raise PlannerError("SOLAR_INPUT_INVALID", "Нужны физические параметры СБ, профиль и явное происхождение")
    if model["source"] == "navigator_heritage" and model["flight_value_confirmed"]:
        raise PlannerError("SOLAR_INPUT_INVALID", "Heritage reference не является подтверждённым параметром аппарата")
    if model["illumination_model"] != "sun_tracking_unshadowed":
        raise PlannerError("SOLAR_INPUT_INVALID", "Модель предполагает постоянное слежение за Солнцем без затенения")
    parameters = {key: model[key] for key in SOLAR_ARRAY}
    irradiance = parameters.pop("solar_irradiance_w_m2")
    power = solar_array_power(irradiance, **parameters)
    if irradiance <= 0:
        raise PlannerError("SOLAR_INPUT_INVALID", "Поток незатенённого Солнца должен быть положительным")
    profile = [{"start_s": 0., "end_s": horizon_s, "value": power}] if horizon_s else []
    return profile, {"status": "derived", "source": model["source"],
                     "illumination_model": model["illumination_model"],
                     "flight_value_confirmed": model["flight_value_confirmed"]}


def prepare_resources(snapshot):
    """Проверить привязку и подсистемы до вызова SOAP или возврата UNKNOWN."""
    from planner.plugins.twin.spacecraft.equipment.battery import validate_battery
    from planner.plugins.twin.spacecraft.spacecraft_thermal import validate_thermal
    registry, battery = validate_battery(snapshot)
    return registry, battery, validate_thermal(snapshot), cryocooler_available(snapshot.config)


def spacecraft_resource_trace(schedule, **options):
    """Самостоятельный расчёт ресурсов с проверкой исходных данных."""
    return resource_trace(schedule, prepare_resources(schedule.snapshot), **options)


def record_violation(summary, violations, limit, sink, violation):
    """Полные счётчики и поток нарушений независимы от размера страницы."""
    summary["violation_records"] += 1
    for counts, key in ((summary["violation_counts"], violation.code),
                        (summary["violation_severity_counts"], violation.severity)):
        counts[key] = counts.get(key, 0) + 1
    if limit is None or len(violations) < limit:
        violations.append(violation)
        summary["retained_violation_records"] += 1
    else:
        summary["violations_truncated"] = True
    if sink is not None:
        sink(violation.clone())


def resource_trace(schedule, prepared, *, failed_downlinks=(), native_telemetry=None, receiver_admissions=None,
                   retain_trace=True, sample_sink=None, violation_sink=None,
                   max_violation_records=None, control_check=None):
    """Проверить допуск для полной программы перед расчётом её баланса."""
    from planner.plugins.twin.spacecraft.radio.reception import checked_admissions
    reception, bindings = checked_admissions(schedule, receiver_admissions)
    return _resource_trace(schedule, prepared, reception=reception, bindings=bindings, failed_downlinks=failed_downlinks,
                           native_telemetry=native_telemetry, retain_trace=retain_trace, sample_sink=sample_sink,
                           violation_sink=violation_sink, max_violation_records=max_violation_records, control_check=control_check)


def _resource_trace(schedule, prepared, *, reception, bindings, failed_downlinks=(), native_telemetry=None,
                    retain_trace=True, sample_sink=None, violation_sink=None,
                    max_violation_records=None, control_check=None):
    """Рассчитать исходную программу или её префикс с уже проверенными допусками."""
    if (type(retain_trace) is not bool
            or any(sink is not None and not callable(sink) for sink in (sample_sink, violation_sink, control_check))
            or max_violation_records is not None and (type(max_violation_records) is not int or max_violation_records < 1)):
        raise PlannerError("RESOURCE_LEDGER_INVALID", "Неверные sinks или предел сохраняемых нарушений")
    from planner.plugins.twin.spacecraft.spacecraft_thermal import thermal_interval
    registry, battery, thermal, cryo_available = prepared
    config = schedule.snapshot.config["resources"]
    storage = config["storage"]
    readout_policy = storage.get('readout_policy')
    if readout_policy not in (None, 'proportional'):
        raise PlannerError('STORAGE_READOUT_POLICY_INVALID', 'Поддержано явное proportional или отсутствие правила распределения')
    cold_groups = set(cryogenic_groups(config))
    charge = float(battery["initial_charge_ah"])
    capacities = np.array(storage["capacity_bytes"], dtype=float)
    used = np.array(storage["initial_used_bytes"], dtype=float)
    count = len(capacities)
    if len(used) != count or count == 0 or not np.isfinite(used).all() or not np.isfinite(capacities).all() or np.any(capacities <= 0) or np.any(used < 0) or np.any(used > capacities):
        raise PlannerError("STORAGE_INVALID", "Неверное начальное состояние памяти")
    temperature = float(thermal["initial_temperature_k"]) if thermal else None
    fuel = float(config["initial_propellant_kg"])
    if not math.isfinite(fuel) or not 0 <= config["propellant_reserve_kg"] < math.inf or fuel < 0:
        raise PlannerError("PHYSICAL_INPUT_INVALID", "Топливо и его резерв должны быть конечными и неотрицательными")
    end = schedule.snapshot.horizon_s
    regular = _regular_times(end, float(config["integration_step_s"]))
    from planner.plugins.twin.spacecraft.radio.reception import apply_admissions
    from planner.plugins.twin.spacecraft.spacecraft_storage import StorageLineage, stream_band
    hardware, edges, stream_bands = hardware_timeline(schedule.snapshot, schedule.snapshot.config.get('hardware_failures', []),
                                                    schedule=schedule, prefix=True, bindings=bindings)
    if reception is not None:
        edges.update(t for data in reception.values() for row in data["intervals_s"] for t in row)
    from planner.plugins.twin.spacecraft.radio.links import CHANNEL_FAULTS, channel_bindings, compile_station_events, channel_states
    stations = compile_station_events(schedule.snapshot, schedule.snapshot.config.get('ground_station_unavailability', []),
                                      schedule=schedule, prefix=True, bindings=bindings)
    for event in stations:
        edges.update((event['start_s'], event['end_s']))
    from planner.plugins.twin.spacecraft.radio.delivery_clock import ROUTED_CLOCK, delivery_clock
    clock = delivery_clock(schedule.snapshot, registry=registry)
    lineage = StorageLineage(used, delivery_clock=clock) if hardware or storage.get('fifo_tracking', False) or clock['configured'] or readout_policy is not None else None
    from planner.plugins.twin.spacecraft.equipment.propulsion import native_propellant_history
    propulsion = native_propellant_history(schedule, native_telemetry)
    if propulsion:
        edges.update(propulsion["edges"])
    duplicate_groups(schedule.actions, placed=True)
    for action in schedule.actions:
        edges.update((action.start_s, action.get_end_s()))
    solar_profile, solar_provenance = _solar_profile(config, end)
    for profile in (solar_profile, config["base_power_w"]):
        edges.update(profile_edges(profile, end))
    trace, violations, final_row = [], [], {}
    summary = {"samples": 0, "retained_samples": 0, "violation_records": 0, "retained_violation_records": 0,
               "violation_counts": {}, "violation_severity_counts": dict.fromkeys(("hard", "soft", "unknown"), 0),
               "violations_truncated": False}
    record = partial(record_violation, summary, violations, max_violation_records, violation_sink)
    last_thermal_crossing = None
    for violation in propulsion["violations"] if propulsion else ():
        record(violation)

    def fail(code, message, start, finish, observed, limit, active):
        """Сохранить физическое значение, предел и причинные действия для repair/UI."""
        record(Violation(name=f"resource-{summary['violation_records']}", code=code, message=message,
                                    time_range=[start, finish], observed=observed, limit=limit,
                                    activity_ids=[a.name for a in active], causal_tags=["forward_resource_balance"]))

    battery_limits = [("0116_BATTERY_CRITICAL", battery["critical_ah"])]
    if battery["reserve_ah"] > battery["critical_ah"]:
        battery_limits.append(("0118_BATTERY_RESERVE", battery["reserve_ah"]))
    for code, limit in battery_limits:
        if charge < limit:
            fail(code, "Начальный заряд ниже защитного предела", 0., 0., charge, limit, [])
    if fuel < config["propellant_reserve_kg"]:
        fail("0950_PROPELLANT_RESERVE", "Начальное топливо ниже резерва", 0., 0., fuel, config["propellant_reserve_kg"], [])
    if thermal and not thermal["min_temperature_k"] <= temperature <= thermal["max_temperature_k"]:
        fail("1496_TEMPERATURE_LIMIT", "Начальная температура вне допуска", 0., 0., temperature,
             [thermal["min_temperature_k"], thermal["max_temperature_k"]], [])
    for action in schedule.actions:
        for key in ("additional_power_w", "propellant_flow_kg_s"):
            value = action.parameters.get(key, 0.)
            if not math.isfinite(value) or value < 0:
                raise PlannerError("PHYSICAL_INPUT_INVALID", "Расход и дополнительная мощность должны быть конечными и неотрицательными", field=key)

    streams, routes = {}, {}
    faults = {}
    for event in hardware:
        faults.setdefault(event['at_s'], []).append(event)
    fault_load = None
    unavailable_bands, failed_channels = {}, set()
    failed_downlinks = set(failed_downlinks)
    for start, finish in _merge_events(end, regular, edges):
        if control_check is not None:
            control_check()
        middle, dt = (start + finish) / 2, finish - start
        active = [a for a in schedule.actions if a.start_s <= middle < a.get_end_s()]
        for event in faults.get(start, ()):
            fault_load = event['load_w']
            for band in disabled_bands((event,), start, cryogenic=cold_groups):
                unavailable_bands.setdefault(band, start)
            if event['type'] == 'formatter_storage_group_failure':
                lineage.fail(event['group_indices'])
                used[event['group_indices']] = 0.
            elif event['type'] == 'cryocooler_failure':
                cryo_available = False
            elif event['type'] in CHANNEL_FAULTS:
                failed_channels.add(event['type'].split('_')[1])
        bands = [band for a in active for band in a.parameters.get("bands", [])]
        if len(bands) != len(set(bands)):
            fail("0113_BAND_CONFLICT", "Один приёмник занят несколькими действиями", start, finish, bands, None, active)
        bands = sorted(set(bands).difference(unavailable_bands))
        if not cryo_available and set(bands) & cold_groups:
            fail("0238_CRYO_UNAVAILABLE", "Выбранные группы требуют работающего криоконтура", start, finish, bands,
                 sorted(set(declared_receiver_groups(config['formatter'])) - cold_groups), active)
        if fault_load is not None:
            # Полная заданная нагрузка уже включает исправные приборы, базу и
            # дополнительные потребители. Слагаемые повторно не прибавляются.
            load = piecewise_value(fault_load, middle)
            power = {'power_w': None, 'status': 'included_in_explicit_fault_load'}
        else:
            power = formatter_power(config["formatter"], bands)
            load = piecewise_value(config["base_power_w"], middle) + power["power_w"]
            load += sum(float(a.parameters.get("additional_power_w", 0.)) for a in active)
        solar = piecewise_value(solar_profile, middle)
        try:
            electric = _resource_core.battery_step(charge, battery["capacity_ah"], battery["bus_voltage_v"],
                battery["charge_efficiency"], battery["discharge_efficiency"], solar, load, dt)
            if not all(math.isfinite(value) for value in electric.values()):
                raise ValueError("Nonfinite electrical result")
        except (ValueError, OverflowError) as error:
            raise PlannerError("RESOURCE_NUMERIC_INVALID", "Электрический баланс вышел за числовую область") from error
        previous_charge = charge
        charge = electric["charge_ah"]
        for code, limit in battery_limits:
            if min(previous_charge, charge) < limit:
                rate = electric["charge_rate_ah_s"]
                begin = start if previous_charge < limit else start + (limit - previous_charge) / rate
                until = finish if charge < limit else start + (limit - previous_charge) / rate
                fail(code, "Заряд ниже защитного предела", begin, until,
                     min(previous_charge, charge), limit, active)
        recording = np.zeros(count)
        contributors = [[] for _ in range(count)] if lineage is not None else None
        for action in active:
            if id(action) not in streams:
                streams[id(action)] = []
                for stream in action.parameters.get('recording_streams', []):
                    rates = recording_rates([stream], count, parameter_registry=registry)
                    band = stream_bands.get((id(action), id(stream)))
                    if lineage is not None and band is None:
                        band = stream_band(action, stream)
                    streams[id(action)].append((rates, band))
            for rates, band in streams[id(action)]:
                if band in unavailable_bands:
                    continue
                recording += rates
                if lineage is not None:
                    for group, rate in enumerate(rates):
                        if rate:
                            contributors[group].append((action.name, band, float(rate)))
        downlink = np.zeros(count)
        unavailable = failed_downlinks.copy()
        downlinks = [action for action in active if action.kind.startswith('downlink')]
        states = {}
        for action in downlinks:
            if id(action) not in bindings:
                bindings[id(action)] = channel_bindings(action)
            states[action.name] = channel_states(bindings[id(action)], failed_channels, stations, middle,
                                                 geometry_failed=action.name in unavailable)
        if reception is not None or native_telemetry is not None:
            for station, rate, capacity in apply_admissions(reception, states, middle):
                fail("0968_RECEIVER_CAPACITY_EXCEEDED", "Суммарный поток выше объявленной ёмкости наземного приёмника",
                     start, finish, {'station_id': station, 'rate_bps': rate}, capacity,
                     [a for a in downlinks if any(row['station_id'] == station for row in states[a.name])])
        for name, channels in states.items():
            if not any(row['status'] == 'active' for row in channels):
                unavailable.add(name)
        flows = transfer_flows(active, states)
        for flow in flows:
            route = flow['group_fractions']
            if id(route) not in routes:
                routes[id(route)] = _routing(route, count)
            flow['rates_bytes_s'] = flow['rate_bytes_s'] * routes[id(route)]
            downlink += flow['rates_bytes_s']
        generated_bytes = float(recording.sum()) * dt
        if lineage is not None:
            for group in range(count):
                lineage.append(group, start, finish, contributors[group])
            for group in lineage.disabled:
                recording[group] = downlink[group] = 0.
        try:
            memory = _resource_core.storage_step(used.tolist(), capacities.tolist(), recording.tolist(), downlink.tolist(), dt)
            if not all(math.isfinite(value) for value in (*memory["used_bytes"], *memory["sent_bytes"])):
                raise ValueError("Nonfinite storage result")
        except (ValueError, OverflowError) as error:
            raise PlannerError("RESOURCE_NUMERIC_INVALID", "Баланс данных вышел за числовую область") from error
        transferred = transmitted_volumes(flows, memory['sent_bytes'], dt, readout_policy=readout_policy)
        if lineage is not None:
            from planner.plugins.twin.spacecraft.radio.downlink import readout_routes
            for group, sent in enumerate(memory['sent_bytes']):
                lineage.consume(group, sent, timing={'start_s': start, 'end_s': finish,
                    'initial_bytes': float(used[group]), 'production_bytes_s': float(recording[group]),
                    'service_bytes_s': float(downlink[group])},
                    routes=readout_routes(flows, group, clock, readout_policy=readout_policy)
                    if sent and (clock.get('model') == ROUTED_CLOCK or readout_policy is not None) else ())
        used = np.array(memory["used_bytes"])
        if memory["overflow"]:
            fail("1332_STORAGE_OVERFLOW", "Переполнение группы форматтера", start, finish, used.tolist(), capacities.tolist(), active)
        thermal_crossings = []
        if thermal:
            # Из доли dissipated electric power + отдельного environmental heat.
            heat = thermal["electrical_heat_fraction"] * load + thermal["external_heat_w"]
            evolution = thermal_interval(temperature, heat, thermal, dt)
            temperature = evolution["temperature_k"]
            for event in evolution["crossings"]:
                absolute = start + event["time_offset_s"]
                identity = (absolute, event["limit_k"], event["direction"])
                if last_thermal_crossing is not None and identity[1:] == last_thermal_crossing[1:] and math.isclose(
                        identity[0], last_thermal_crossing[0], rel_tol=0., abs_tol=thermal.get("event_time_tolerance_s", 1e-6)):
                    continue
                thermal_crossings.append({**event, "time_s": absolute,
                                          "absolute_bracket_s": [start + t for t in event["time_bracket_s"]]})
                last_thermal_crossing = identity
            for violation in evolution["violations"]:
                fail("1496_TEMPERATURE_LIMIT", "Температура вне допуска", start + violation["start_offset_s"],
                     start + violation["end_offset_s"], violation["observed_k"], violation["limits_k"], active)
        if propulsion:
            fuel = propulsion["remaining"](finish)
        else:
            fuel -= sum(float(a.parameters.get("propellant_flow_kg_s", 0.)) for a in active) * dt
            if not math.isfinite(fuel):
                raise PlannerError("RESOURCE_NUMERIC_INVALID", "Баланс топлива вышел за числовую область")
        if fuel is not None and fuel < config["propellant_reserve_kg"]:
            fail("0950_PROPELLANT_RESERVE", "Остаток топлива ниже резерва", start, finish, fuel, config["propellant_reserve_kg"], active)
        free = [capacity - used[i] if lineage is None or i not in lineage.disabled else None
                for i, capacity in enumerate(capacities)]
        row = {"time_s": finish, "start_s": start, "battery_charge_ah": charge,
                      **transferred,
                      "generated_bytes": generated_bytes, "recorded_bytes": float(recording.sum()) * dt,
                      "battery_reserve_margin_ah": charge - battery["reserve_ah"],
                      "storage_used_bytes": used.tolist(),
                      "memory_free_bytes": float(sum(value for value in free if value is not None)),
                      "storage_free_bytes": [float(value) if value is not None else None for value in free],
                      "formatter_power_w": power["power_w"], "formatter_power_status": power["status"],
                      "load_w": load, "load_current_a": load / battery["bus_voltage_v"],
                      "solar_w": solar, "solar_power_status": solar_provenance["status"],
                      "solar_source": solar_provenance["source"],
                      "solar_illumination_model": solar_provenance.get("illumination_model", "explicit_bus_power_profile"),
                      "solar_flight_value_confirmed": solar_provenance["flight_value_confirmed"],
                      "temperature_k": temperature,
                      "active_bands": bands, "active_targets": sorted({a.target_id for a in active if a.target_id}),
                      "cryocooler_available": cryo_available,
                      "downlink_states": [{"action_id": a.name,
                                           "status": "unavailable" if a.name in unavailable else 'degraded' if
                                                     any(row['status'] != 'active' for row in states[a.name]) else "active",
                                           "data_mode": a.parameters["data_mode"],
                                           'channels': states[a.name]}
                                          for a in downlinks],
                      "thermal_status": "lumped_" + thermal.get("calibration_status", "unconfirmed_inputs") if thermal else "not_modeled",
                      "propellant_kg": fuel, "propellant_source": "soap_native" if propulsion else "explicit_flow_profile",
                      "sent_bytes": memory["sent_bytes"],
                      "curtailed_energy_j": electric["curtailed_energy_j"], "active_actions": [a.name for a in active],
                      **({"thermal_limit_crossings": thermal_crossings} if thermal_crossings else {})}
        summary["samples"] += 1
        final_row = row
        if retain_trace:
            trace.append(row)
        if sample_sink is not None:
            sample_sink(deepcopy(row))
    final = deepcopy(final_row)
    if reception is not None:
        final['receiver_admissions'] = deepcopy(reception)
    if lineage is not None:
        final.update(lineage.snapshot())
        final['data_readout_policy'] = readout_policy
        final['data_loss_intervals'].extend(data_losses(schedule, unavailable_bands))
    summary["retained_samples"] = len(trace)
    final["resource_trace_summary"] = summary
    return violations, trace, final
