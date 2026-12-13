"""Контекстная metadata не смешивает сценарии и не подменяет модель MSB."""

from pathlib import Path

from planner.domain.data.configuration_help import configuration_help


def test_receiver_configuration_help_and_runtime_units_agree():
    from planner.plugins.science.svlbi import VisibilityObservationEngine
    from planner.plugins.twin.spacecraft.soap_twin import SoapTwin
    rows = configuration_help()['entries']
    fields = {'.'.join(row['path']): row for row in rows
              if row['guide'] == 'physics/instrumentation/receivers.md'}
    assert fields['config.receiver_bands.*.rf_range_ghz']['unit'] == 'GHz'
    assert fields['config.receiver_bands.*.max_bandwidth_hz']['unit'] == 'Hz'
    for engine in (VisibilityObservationEngine(), SoapTwin()):
        assert engine.configuration_unit(['receiver_bands', 'GP5', 'rf_range_ghz', '0'], None) == 'GHz'
        assert engine.configuration_unit(['receiver_bands', 'GP5', 'max_bandwidth_hz'], None) == 'Hz'
    from planner.plugins.twin.antenna.antennaarray import AntennaTwin
    from planner.plugins.experiment.antenna.input_form import antenna_input_form
    from planner.plugins.experiment.spacecraft.forms.instruments import instrumentation_fields
    units = {'.'.join(row['path']): row.get('unit') for row in rows}
    config = antenna_input_form(program=False).schema['properties']['scenario']['properties']['config']
    receiver = config['properties']['stations']['items']['properties']['receiver']
    for key in ('beam_deg', 'pointing_error_deg'):
        assert receiver['properties'][key]['x-unit'] == units['config.stations.*.receiver.' + key] == 'deg'
        assert AntennaTwin().configuration_unit(['stations', '0', 'receiver', key], None) == 'deg'
    radio = instrumentation_fields()['system_transmitters']['additionalProperties']
    drive = radio['properties']['mount']['properties']['axis_drive']
    for key, unit in [('initial_deg','deg'), ('max_speed_deg_s','deg/s'), ('acceleration_deg_s2','deg/s2'), ('prepoint_s','s')]:
        field = drive['properties'][key]
        assert {v['x-unit'] for v in field.get('prefixItems', [field])} == {unit}
        assert units['config.system_transmitters.*.mount.axis_drive.' + key] == unit
        path = ['system_transmitters', 'radio', 'mount', 'axis_drive', key]
        assert SoapTwin().configuration_unit(path + (['0'] if 'items' in field else []), None) == unit
    task = next(row for row in rows if row['owner'] == 'task:apply_calibration_flux'
                and row['path'] == ['receiver_bands'])
    assert task['scenarios'] == ['spacecraft', 'svlbi']


def test_svlbi_ground_help_has_explicit_scope_and_time_units():
    rows = [row for row in configuration_help()['entries']
            if row['guide'] == 'L2_scheduler/antenna/interferometer.md']
    assert rows and all(row['scenarios'] == ['svlbi'] for row in rows)
    fields = {'.'.join(row['path']): row for row in rows}
    assert fields['config.stations.*.availability']['unit'] == 's'
    assert fields['config.stations.*.sefd_jy']['unit'] == 'Jy'
    assert {'config.array_id', 'config.stations.*.bands', 'config.stations.*.provenance'} <= fields.keys()


def test_recovery_help_declares_antenna_scope_at_every_public_entry():
    """Один сценарный контракт виден в операции, L1 настройке и результате."""
    rows = configuration_help()['entries']
    for owner, prefix in [('operation:assess', ['configuration']),
                          ('ScenarioSnapshot', ['config', 'robustness', 'configuration']),
                          ('EnsembleResult', ['configuration'])]:
        fields = {tuple(row['path'][len(prefix):]): row for row in rows
                  if row['owner'] == owner and row['path'][:len(prefix)] == prefix
                  and row['guide'] == 'L2_scheduler/antenna/network.md'}
        assert {('mode',), ('cases', '*', 'probability'), ('cases', '*', 'window_s'),
                ('cases', '*', 'event', 'type'), ('cases', '*', 'event', 'az_acceleration_deg_s2')} <= fields.keys()
        assert all(row['scenarios'] == ['antennaarray'] and row['layer'] == 'результаты L2–L4 для L1' for row in fields.values())
        assert fields[('cases', '*', 'window_s')]['unit'] == 's'


def test_named_failure_help_exposes_model_scope_and_physical_units():
    """Реестр потерь данных не навязывает поля модели КА или другого генератора."""
    rows = configuration_help()['entries']
    for owner, prefix in [('operation:assess', ['configuration']),
                          ('ScenarioSnapshot', ['config', 'robustness', 'configuration']),
                          ('EnsembleResult', ['configuration'])]:
        base = prefix + ['fault_strata', '*', 'failures', '*']
        fields = {row['path'][-1]: row for row in rows if row['owner'] == owner and row['path'][:-1] == base
                  and row['scenarios'] == ['antennaarray']}
        assert {'type', 'scan_ids', 'goal_ids', 'station_ids', 'source_ids', 'at_utc', 'end_utc',
                'random_walk_s2_per_s', 'integrated_walk_s2_per_s3', 'cn_m_minus_one_third', 'delay_sigma_ps'} <= fields.keys()
        assert all(row['scenarios'] == ['antennaarray'] and row['guide'] == 'L3_simulator/antenna/simulator.md' for row in fields.values())
        assert fields['delay_sigma_ps']['unit'] == 'ps'
        assert fields['integrated_walk_s2_per_s3']['unit'] == '1/s'
    mask = next(row for row in rows if row['owner'] == 'ScenarioSnapshot' and row['path'] == ['config','science','failed_scans'])
    assert mask['scenarios'] == ['antennaarray'] and mask['layer'] == 'L4'


def test_spacecraft_fault_help_and_common_science_comparison_stay_separate():
    """Одинаковое поле type получает справку выбранного прибора, не общий список."""
    rows = configuration_help()['entries']
    fields = {row['path'][-1]: row for row in rows if row['owner'] == 'operation:assess'
              and row['guide'] == 'L3_simulator/spacecraft/simulator.md'}
    assert fields['type']['scenarios'] == ['spacecraft', 'svlbi']
    assert fields['capacity_ah']['unit'] == 'A h'
    assert 'ground_station_unavailable' in fields['station_ids']['description']
    assert 'station_outage' not in fields['station_ids']['description']
    assert 'scan_failed' in fields['type']['description']
    assert 'scan_failure' not in fields['type']['description']
    assert fields['at_s']['unit'] == 's'
    assert 'FIFO' in fields['group_indices']['description'] or 'SSD' in fields['group_indices']['description']
    comparison = next(row for row in rows if row['owner'] == 'operation:assess' and
        row['path'] == ['configuration', 'science_degradation', '*', 'direction'])
    assert not comparison.get('scenarios')


def test_help_has_valid_owners_guides_and_explicit_scenario_boundaries():
    from planner.domain import DOMAIN_TYPES
    types = {cls.__name__: cls for cls in DOMAIN_TYPES}
    root = Path(__file__).resolve().parents[3]
    rows = configuration_help()["entries"]
    for row in rows:
        assert row["owner"].startswith(("operation:", "task:")) or row["owner"] in types
        assert (root / "docs/planner" / row["guide"]).is_file(), row
        assert row["description"] and row["layer"]
        if row["owner"] in types:
            assert hasattr(types[row["owner"]], row["path"][0]) or any(
                row["path"][0] in cls.__annotations__ for cls in types[row["owner"]].__mro__ if hasattr(cls, "__annotations__"))
    tracking = next(row for row in rows if row["path"] == ["config", "stations", "*", "tracking_numerics", "step_s"])
    assert tracking["scenarios"] == ["antennaarray"] and tracking["unit"] == "s"
    thresholds = next(row for row in rows if row["path"] == ["config", "science", "eop_sigma_thresholds", "sigma_ut1_s"])
    assert thresholds["scenarios"] == ["antennaarray"] and thresholds["layer"] == "L4"
    battery = next(row for row in rows if row["path"] == ["config", "resources", "battery", "capacity_ah"])
    assert battery["scenarios"] == ["spacecraft", "svlbi"] and battery["layer"] == "L3"
    image = next(row for row in rows if row["path"] == ["config", "science", "sky_model", "image_jy_per_pixel"])
    assert image["scenarios"] == ["svlbi"] and image["unit"] == "Jy"
    assert "интегральный поток одного пикселя" in image["description"]
    covariance = next(row for row in rows if row["owner"] == "ScenarioSnapshot" and row["path"] ==
                      ["config", "robustness", "configuration", "parameter_covariance"])
    assert covariance["unit"] == "unit_i × unit_j" and covariance["guide"] == "physics/statistics/estimation.md"
    for owner, prefix in (("operation:assess", ["configuration"]),
                          ("ScenarioSnapshot", ["config", "robustness", "configuration"]),
                          ("EnsembleResult", ["configuration"])):
        failed_station = next(row for row in rows if row["owner"] == owner and
                              row["path"] == prefix + ["remove_failed_stations"])
        assert failed_station["scenarios"] == ["antennaarray"]


def test_catalogue_contains_metadata_without_mutable_cross_request_state():
    from planner import MissionPlanner
    from planner.domain import MissionProject
    catalogue = MissionPlanner(MissionProject(name="metadata")).get_catalogue()
    from planner.catalogue import configurable_types
    assert catalogue["configuration_types"] == list(configurable_types())
    rows = catalogue["configuration_help"]["entries"]
    assert all(row["owner"].removeprefix("operation:") in catalogue["operations"]
               for row in rows if row["owner"].startswith("operation:"))
    assert all(row["owner"][5:] in catalogue["tasks"] for row in rows if row["owner"].startswith("task:"))
    assert any(row["owner"] == "operation:train" and row["path"] == ["configuration", "architecture", "hidden_size"] for row in rows)
    rows[0]["path"].append("tampered")
    assert "tampered" not in configuration_help()["entries"][0]["path"]
    assert catalogue["field_descriptions"]["ScenarioSnapshot"]["config"]


def test_calibration_and_dump_help_covers_real_contracts_without_antenna_scope():
    """Сопоставить описания с принятыми ключами API, не запуская L2/L3 или сеть."""
    import inspect
    from planner.plugins.scheduler.spacecraft.calibrations.options import QUALITY_FIELDS as SD_FIELDS
    from planner.plugins.scheduler.spacecraft.calibrations.interferometry import QUALITY_FIELDS as SVLBI_FIELDS
    from planner.plugins.scheduler.spacecraft.propulsion_actions import dump_and_stabilize

    rows = configuration_help()["entries"]
    def fields(owner, prefix, scenario):
        return {row["path"][-1]: row for row in rows if row["owner"] == owner and
                row["path"][:-1] == prefix and scenario in row["scenarios"]}

    for owner in ("ObservationGoal", "Action"):
        sd = fields(owner, ["parameters", "calibration_request"], "spacecraft")
        svlbi = fields(owner, ["parameters", "calibration_request"], "svlbi")
        assert set(SD_FIELDS) <= sd.keys() and set(SVLBI_FIELDS) <= svlbi.keys()
        assert {"position", "min_gap_s", "max_gap_s"} <= sd.keys()
        assert "required_station_ids" not in sd
        assert "required_station_ids" in svlbi and "position" not in svlbi
        assert not fields(owner, ["parameters", "calibration_request"], "antennaarray")
        assert sd["minimum_flux_jy"]["unit"] == "Jy" and sd["max_gap_s"]["unit"] == "s"
    template = fields("ScenarioSnapshot", ["config", "momentum_management", "template"], "spacecraft")
    assert set(template) == set(inspect.signature(dump_and_stabilize).parameters) - {
        "name", "window", "dump_duration_s", "stabilization_duration_s"}
    assert template["wheel_residual_limits_nms"]["unit"] == "N·m·s"
    assert not fields("ScenarioSnapshot", ["config", "momentum_management", "template"], "antennaarray")


def test_application_operation_arguments_have_help_including_forwarded_signatures():
    """MSB accepts и именованные kwargs сверяются с документацией, без запуска операций."""
    import inspect
    from planner import MissionPlanner
    from planner.domain import MissionProject
    from planner.plugins.outer.spacecraft.mission import allocate_mission
    from planner.plugins.outer.antenna.antenna import allocate_antenna
    from planner.plugins.scheduler.antenna.antenna_candidates import propose_scan_intents
    from planner.plugins.outer.spacecraft.orbit_windows import search_windows
    from planner.plugins.outer.spacecraft.orbit_windows import materialize_window

    catalogue = MissionPlanner(MissionProject(name="operation-help-audit")).get_catalogue()
    rows = catalogue["configuration_help"]["entries"]
    # Низкоуровневые встроенные MSB save/load/inspect/catalogue не являются
    # операциями HTTP APS; проекты сохраняет ProjectStore через отдельные routes.
    for operation, handlers in catalogue["operations"].items():
        if operation in {"save", "load", "inspect", "catalogue"}:
            continue
        accepted = {key for handler in handlers.values() for key in handler["accepts"]}
        documented = {row["path"][0] for row in rows if row["owner"] == "operation:" + operation and row["path"]}
        assert accepted <= documented, (operation, accepted - documented)
    for name, function, omitted, prefix in (
        ("allocate_mission", allocate_mission, {"intent"}, []),
        ("allocate_antenna_windows", allocate_antenna, {"intent"}, []),
        ("generate_antenna_candidates", propose_scan_intents, {"scenario"}, ["proposal"]),
        ("search_orbit_windows", search_windows, {"intent", "store", "project_id"}, []),
        ("materialize_orbit_window", materialize_window, {"search", "store", "project_id"}, []),
    ):
        accepted = set(inspect.signature(function).parameters) - omitted
        documented = {row["path"][-1] for row in rows if row["owner"] == "task:" + name and row["path"][:-1] == prefix and row["path"]}
        assert accepted <= documented, (name, accepted - documented)
