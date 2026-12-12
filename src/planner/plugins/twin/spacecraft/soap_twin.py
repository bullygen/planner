"""L3 wrapper поверх единственного SOAP adapter, без прямого запуска native binary.

Сценарии: spacecraft и svlbi (космический сегмент). Антенная сеть не использует
этот twin. Общая динамика КА находится здесь, а конкретные режимы приборов и
ресурсов задаются scenario.config; scientific inference выбирается отдельно в L4.

Upstream не имеет stateful checkpoint: prefix oracle честно повторяет всю
последовательность из исходного payload. Результаты имеют exact release/commit.
"""

from contextlib import contextmanager
from contextvars import ContextVar
from copy import copy, deepcopy
import tempfile
from pathlib import Path
import math

import numpy as np
from scipy.spatial.transform import Rotation

from planner.plugins.twin.spacecraft.soap_adapter import SoapAction
from planner.plugins.twin.spacecraft.soap_adapter import SoapAdapter
from planner.plugins.twin.spacecraft.soap_adapter import SoapSimulator
from planner.plugins.twin.spacecraft.soap_adapter.adapter import propagation_request
from soap_adapter.outputs import iter_table_rows, parse_timestamp
from planner.runtime.implementation import content_hash, engine_spec, implementation_manifest
from planner.domain import DynamicConstraintFeedback, TwinRunResult, Violation
from planner.domain.plans import require_checked
from planner.errors import PlannerError, error_code
from planner.storage.local_project_store import digest
from planner.plugins.twin.spacecraft.spacecraft_instrument import InstrumentAdapter
from planner.plugins.twin.spacecraft.spacecraft_instrument import pointing_reference
from planner.plugins.twin.spacecraft.spacecraft_trace_contract import native_trace_coverage
from planner.plugins.twin.spacecraft.spacecraft_trace_contract import violation_affects_observation


_candidate_cache = ContextVar("soap_candidate_cache", default=None)


@contextmanager
def candidate_sequences():
    """Share verified native sequences only while comparing candidate schedules."""
    with tempfile.TemporaryDirectory(prefix="aps-soap-search-") as directory:
        token = _candidate_cache.set((Path(directory), {}))
        try:
            yield
        finally:
            _candidate_cache.reset(token)


def soap_action(action, start_s):
    """Проверить цель или назначенное действие и получить одну команду SOAP."""
    InstrumentAdapter.validate(action)
    adapter = action.parameters.get("soap")
    if adapter is None:
        raise PlannerError("ROUTINE_ADAPTER_MISSING", "Для routine нужно отображение на SoapAction", action=action.name)
    kind = adapter["kind"]
    if kind == "none":
        return None
    if kind == "stop":
        return SoapAction.stop(start_s, action.duration_s)
    if kind == "scan":
        return SoapAction.scan(start_s, action.duration_s, adapter["velocity_rad_s"])
    if kind == "slew":
        return SoapAction.slew(start_s, action.duration_s, adapter["quaternion_wxyz"])
    if kind == "dump":
        return SoapAction.dump(start_s, action.duration_s)
    raise PlannerError("ROUTINE_ADAPTER_MISSING", "Неизвестное действие SOAP")


def action_sequence(schedule):
    """Сохранить порядок начала действий, включая равные времена."""
    actions = []
    for action in sorted(schedule.actions, key=lambda a: a.start_s):
        command = soap_action(action, action.start_s)
        if command is not None:
            actions.append(command)
    return actions


def telemetry_rows(result, epoch):
    """Собрать строки L3 потоком, без второй копии таблиц; память результата O(N)."""
    start = parse_timestamp(epoch)
    rows = []
    for kind in ("ephemeris", "telemetry"):
        path = result.artifacts.get(kind)
        if path and Path(path).is_file():
            for columns, timestamp, values in iter_table_rows(path):
                row = {"time_s": (timestamp - start).total_seconds(), "table": kind,
                       **dict(zip(columns[1:], values))}
                if kind == "ephemeris":
                    required = [prefix + axis for prefix, axes in (("coord_", "xyz"), ("quat_", "wxyz")) for axis in axes]
                    if any(field not in row for field in required):
                        raise ValueError("ephemeris lacks position or quaternion columns")
                    if not math.isclose(math.hypot(*(row['quat_' + axis] for axis in 'wxyz')), 1., abs_tol=1e-3, rel_tol=0):
                        raise ValueError("ephemeris quaternion norm differs from one")
                rows.append(row)
    return rows


class SoapTwin:
    """Сочетание SOAP attitude/wheels и независимых ресурсных балансов."""

    SCENARIOS = ('spacecraft', 'svlbi')
    candidate_checks = staticmethod(candidate_sequences)

    def independent_radio_contacts(self, commands):
        """Only native radio commands outside the maneuver sequence preserve the orbit."""
        return type(self) is SoapTwin and self._owns_simulator and all(
            command.parameters.get('soap') == {'kind': 'none'} and 'spacecraft' not in command.resources
            for command in commands
        )

    def exposure_actions(self, schedule):
        """Исполнение целей наблюдений; пригодность измерений определяет только L4."""
        goals = {g.name for g in schedule.goals.get_items() if g.parameters.get('produces_observations')}
        return [a.name for a in schedule.actions if a.goal_id in goals]

    IMPLEMENTATION_FILES = {
        'project_files': 'soap_storage.py',
        "units": 'spacecraft_units.py', "routine_monitor": 'spacecraft_routine_monitor.py',
                            "svlbi_sequence": '../../scheduler/spacecraft/observation_sequence.py',
                            "svlbi_receivers": 'receiver_modes.py',
                            "transition_measurements": 'spacecraft_transition.py',
                            "parameter_passport": 'spacecraft_passport.py',
                            "parameter_registry": '../../parameters.py',
                            "parameter_schema": '../../parameter-registry-1.0.schema.json',
                            'program_labels': '../../scheduler/spacecraft/spacecraft_programs.py',
                            'program_metrics': '../../outer/spacecraft/spacecraft_programs.py',
                            "receiver_groups": '../../../physics/instrumentation/instrument_bands.py',
                            "label_sources": 'spacecraft_label_sources.py', "label_contract": '../label_sources.py',
                            "simulator_request": '../../../ports/simulator.py', "simulator_adapter": 'soap_adapter/adapter.py',
                            "recovery": 'spacecraft_recovery.py', "recovery_assessment": '../recovery.py',
                            "named_failures": 'spacecraft_failures.py',
                            "parameter_failures": 'spacecraft_parameter_failures.py', "parameter_sampling": '../parameter_sampling.py',
                            "dump_failures": 'spacecraft_dump_failures.py', "dump_feedback": 'spacecraft_dump_feedback.py',
                            "propulsion_contract": '../../../physics/spacecraft/propulsion.py',
                            "hardware_failures": 'spacecraft_hardware.py', "storage_lineage": 'spacecraft_storage.py',
                            "link_availability": 'spacecraft_links.py',
                            "receiver_admission": 'spacecraft_reception.py',
                            "receiver_format": '../../experiment/data_transport/reception.py',
                            "trajectory_reader": 'ephemerides.py',
                            "source_trajectory": '../../../physics/spacecraft/trajectory.py',
                            "trajectory_format": '../../science/astrometry/trajectories.py',
                            "observation_masks": '../../science/spacecraft/spacecraft_masks.py',
                            'interval_coverage': '../../../physics/data_transport/coverage.py',
                            "trace_contract": 'spacecraft_trace_contract.py', "geometry": 'spacecraft_geometry.py',
                            "wheel_inputs": 'spacecraft_wheels.py', "transmitter_axes": 'transmitter_axes.py',
                            "orientation": '../../../physics/spacecraft/orientation.py', "instrument": 'spacecraft_instrument.py',
                            'calibration_catalogue': '../../../physics/astrometry/calibration.py',
                            "ground_drive": '../antenna/ground_drive.py', "antenna_trace": '../antenna/antennaarray.py',
                            "antenna_kinematics": '../../../physics/antenna/antenna.py', "antenna_axis_motion": '../../../physics/antenna/antenna_motion.py',
                            "sky_field": '../../../physics/spacecraft/sky_field.py',
                            "resource_balance": 'spacecraft_resources.py', "thermal_inputs": 'spacecraft_thermal.py',
                            "battery_inputs": 'spacecraft_battery.py',
                            "resource_ledger": 'spacecraft_ledger.py', "ledger_contract": '../resource_ledger.py',
                            "execution_metrics": '../../outer/spacecraft/spacecraft_metrics.py',
                            "downlink_streams": 'spacecraft_downlink.py', "delivery_clock": 'spacecraft_delivery_clock.py',
                            "fifo_clock": '../../../physics/data_transport/fluid_fifo.py', "freshness_inputs": '../../../physics/data_transport/freshness.py',
                            "routine_conditions": '../../../domain/routine_conditions.py', "condition_feedback": '../routine_monitor.py'}

    def configuration_unit(self, path, scenario):
        """Ресурсы КА/SVLBI и явно описанные механические входы certified SOAP."""
        from planner.domain.parameter_units import matched_unit
        from planner.plugins.twin.spacecraft.spacecraft_units import CONFIGURATION_UNITS
        return matched_unit(path, CONFIGURATION_UNITS)

    def failure_model(self):
        """Воздействия КА находятся в L3-плагине; реестр MSB о них не знает."""
        from planner.plugins.twin.spacecraft import spacecraft_failures
        return spacecraft_failures

    def recovery_model(self):
        """Подготовка событий spacecraft/SVLBI; общий APS не знает виды отказов."""
        from planner.plugins.twin.spacecraft import spacecraft_recovery
        return spacecraft_recovery

    def resource_ledger(self, **configuration):
        """Отдельная модель балансов; не выдаёт resource-only расчёт за SOAP dynamics."""
        from planner.plugins.twin.spacecraft.spacecraft_ledger import SpacecraftResourceLedger
        return SpacecraftResourceLedger(**configuration)

    def __init__(self, simulator=None, *, artifact_store=None, project_id=None, run_directory=None, pinned_inputs=None, ground_twin=None):
        self._simulator = simulator
        self._owns_simulator = simulator is None
        self._temporary_data = self._files_view = self._runtime_owner = None
        self.run_directory, self.pinned_inputs = run_directory, pinned_inputs
        self.ground_twin = ground_twin
        self.artifact_store, self.project_id = artifact_store, project_id
        self.cancelled = None
        self.resource_control_check = None
        self.last_native_result = None
        self.receiver_admissions = None
        from planner.plugins.twin.spacecraft.spacecraft_failures import SUPPORTED
        self.spec = engine_spec(type(self), "twin", "soap", configuration_units=True, stateful=False, prefix_replay=True,
                                fault_models=list(SUPPORTED), runtime_inputs=True,
                                wheel_momenta=True, transition=True, resource_ledger=True, routine_conditions=True, routine_abort="forecast_cut",
                                routine_state_sources=["clock", "soap_telemetry", "soap_ephemeris", "spacecraft_resources"])

    def with_inputs(self, inputs):
        """Привязать station_id с допуском приёмника к отдельной копии модели."""
        from planner.plugins.experiment.data_transport.reception import read_receiver_admission
        if not isinstance(inputs, dict):
            raise PlannerError("RECEIVER_ADMISSION_INVALID", "Нужен словарь станций и допусков")
        for key, value in inputs.items():
            if read_receiver_admission(value)['station_id'] != key:
                raise PlannerError("RECEIVER_STATION_MISMATCH", "ID входа отличается от станции допуска")
        result = copy(self)
        result._runtime_owner = self
        result._owns_simulator = False
        result.receiver_admissions = {key: value.clone() for key, value in inputs.items()}
        return result

    def bind_run_control(self, control):
        """Native runner получает общий сигнал остановки выбранного задания."""
        self.cancelled = control.cancelled
        self.resource_control_check = getattr(control, "check", None)

    @property
    def simulator(self):
        """Регистрация engine не создаёт runtime и не требует установленного SOAP."""
        if self._runtime_owner is not None:
            return self._runtime_owner.simulator
        if self._simulator is None:
            from soap_adapter.paths import soap_installation_root
            from planner.plugins.twin.spacecraft.soap_storage import prepare_files, pin_inputs
            if self.artifact_store is None or not self.project_id:
                self._temporary_data = tempfile.TemporaryDirectory(prefix='aps-soap-')
                data_root = Path(self._temporary_data.name)
                refs = {}
            else:
                parent = (Path(self.run_directory) if self.run_directory is not None else
                          self.artifact_store.project_path(self.project_id)/'models')/'soap'
                parent.mkdir(parents=True, exist_ok=True)
                data_root = Path(tempfile.mkdtemp(prefix='execution-', dir=parent))
                refs = self.pinned_inputs if self.pinned_inputs is not None else pin_inputs(self.artifact_store, self.project_id)
            self._files_view = data_root/'Files'
            prepare_files(self.artifact_store, self.project_id, self._files_view, refs)
            self._simulator = SoapSimulator(auto_update=False, root=soap_installation_root(), data_root=data_root)
        return self._simulator

    def close(self):
        if not self._owns_simulator:
            return
        if self._files_view is not None and self._files_view.is_dir():
            import shutil
            shutil.rmtree(self._files_view)
            self._files_view = None
        if self._temporary_data is not None:
            self._temporary_data.cleanup()
            self._temporary_data = None
        self._simulator = None

    @property
    def adapter(self):
        """Единая application-facing граница PDF §10.2; native backend остаётся в plugin."""
        backend = self.simulator
        scope = _candidate_cache.get()
        if (scope is not None and type(self) is SoapTwin and type(backend) is SoapSimulator
                and (self._runtime_owner or self)._owns_simulator):
            from soap_adapter.cache import CachedSoapSimulator
            root, caches = scope
            if backend not in caches:
                caches[backend] = CachedSoapSimulator(backend, root / str(len(caches)))
            backend = caches[backend]
        return SoapAdapter(backend)

    def runtime_provenance_inputs(self):
        """Installed software identity for a reusable environment; job files are pinned by its envelope."""
        return self.provenance_inputs(include_project_inputs=False)

    def provenance_inputs(self, *, include_project_inputs=True):
        """Установка этого twin, включая явно переданный simulator; без запуска SOAP."""
        from soap_adapter.provenance import soap_installation_root, soap_manifest
        from planner.plugins.twin.spacecraft.soap_storage import catalogue_root, recorded_inputs
        simulator = self._simulator
        result = {"simulator": implementation_manifest(type(simulator) if simulator is not None else SoapSimulator)}
        if simulator is not None:
            if hasattr(simulator, "provenance_inputs"):
                result["inputs"] = simulator.provenance_inputs()
            root = getattr(simulator, "root", None)
            if root is None:
                root = getattr(getattr(simulator, "simulator", None), "root", None)
            data_root = getattr(simulator, 'data_root', None)
            if data_root is None:
                data_root = getattr(getattr(simulator, 'simulator', None), 'data_root', None)
        else:
            root = soap_installation_root(getattr(self.artifact_store, "root", None))
            data_root = catalogue_root(getattr(self.artifact_store, "root", None))
        result["installation"] = soap_manifest(root, data_root=data_root) if root is not None else None
        refs = self.pinned_inputs if self.pinned_inputs is not None else recorded_inputs(self.artifact_store, self.project_id)
        if simulator is None and not include_project_inputs and result['installation'] is not None:
            result['installation'].pop('actual_assets_sha256',None)
        elif simulator is None and refs is not None and result['installation'] is not None:
            result['installation']['actual_assets_sha256'] = {name: raw['sha256'] for name,raw in refs.items()}
        if self.receiver_admissions is not None:
            result['receiver_admissions'] = {key: digest(value.to_dict()) for key, value in self.receiver_admissions.items()}
        return result

    def capabilities(self):
        """Объявить только реальные свойства текущего адаптера и активной установки."""
        return {**self.spec.capabilities, **self.adapter.capabilities()}

    def transition_cache_identity(self, scenario):
        """Полная идентичность физического oracle, включая actual binary/Files/libs."""
        from soap_adapter.provenance import installation_assets
        backend = self.simulator
        from soap_adapter.cache import CachedSoapSimulator
        if isinstance(backend, CachedSoapSimulator):
            backend = backend.simulator
        executable = getattr(getattr(backend, "lifecycle", None), "executable", None)
        if executable is None or not Path(executable).is_file() or getattr(backend, "root", None) is None:
            # Пользовательский backend без проверяемой установки не получает
            # память-кэш L2. Его обычный execute/preflight сохраняется.
            return None
        return {"twin": implementation_manifest(type(self)), "inputs": self.provenance_inputs(),
                "assets": installation_assets(backend.root, data_root=getattr(backend, 'data_root', None)),
                "external": self.scenario_provenance_inputs(scenario),
                "actual_binary_sha256": content_hash(executable)}

    def recheck_full_plan(self, schedule, seed=42):
        """Новый полный native rollout: не принимать cache prefix за финальный прогон."""
        from copy import copy
        from soap_adapter.cache import CachedSoapSimulator
        if not isinstance(self._simulator, CachedSoapSimulator):
            return self.simulate_nominal(schedule, seed)
        fresh = copy(self)
        fresh._simulator = copy(self._simulator)
        fresh._simulator.enabled = False
        self.last_native_result = fresh.last_native_result = None
        try:
            return fresh.simulate_nominal(schedule, seed)
        finally:
            # Recorder после ошибки parser должен видеть именно этот вызов,
            # а не старый prefix, оставшийся на исходном экземпляре twin.
            self.last_native_result = fresh.last_native_result

    def scenario_provenance_inputs(self, scenario):
        """Внешние overrides и орбита данного instance входят в ключ учебного кэша."""
        from soap_adapter.payload import prepare_payload
        from soap_adapter.provenance import external_data_manifest
        payload = deepcopy(scenario.config['soap_payload'])
        if scenario.config.get('prepared_orbit') is not None:
            from planner.plugins.twin.spacecraft.soap_adapter.orbit_files import artifact_orbit_payload
            payload = artifact_orbit_payload(payload, scenario.config['prepared_orbit'], self.artifact_store, self.project_id)
        simulator = self.simulator
        root = getattr(simulator, 'root', None)
        if root is None:
            root = simulator.simulator.root
        data_root = getattr(simulator, 'data_root', None) or getattr(getattr(simulator, 'simulator', None), 'data_root', root / 'data')
        prepared, _ = prepare_payload(payload, source_dir=Path.cwd(), run_dir=data_root / 'history', files_dir=data_root / 'Files')
        manifest = external_data_manifest(prepared)
        # File hashes, sizes and names identify the input table. A fresh native
        # working directory for identical CAS bytes must not change an L2 certificate.
        files = (data_root/'Files').absolute()
        objects = (self.artifact_store.project_path(self.project_id)/'objects'
                   if self.artifact_store is not None and self.project_id else None)
        for entry in manifest.values():
            path = Path(entry['path'])
            if path.is_relative_to(files):
                entry['path'] = 'Files/' + path.relative_to(files).as_posix()
            elif objects is not None and path.is_relative_to(objects):
                entry['path'] = 'objects/' + path.relative_to(objects).as_posix()
        return manifest

    def simulate_nominal(self, schedule, seed=42):
        """Непрерывный rollout: вывод SOAP и hard resource violations определяют execution masks."""
        self.last_native_result = None
        require_checked(schedule)
        from planner.plugins.twin.spacecraft.spacecraft_reception import ReceiverAdmissions
        reception = (ReceiverAdmissions(schedule, self.receiver_admissions)
                     if self.receiver_admissions is not None else None)
        from planner.plugins.twin.spacecraft.spacecraft_passport import validate_attached_passport
        validate_attached_passport(schedule.scenario)
        config = schedule.scenario.config
        from planner.plugins.twin.spacecraft.spacecraft_wheels import validated_wheel_limits
        limits, wheel_count = validated_wheel_limits(config)
        from planner.plugins.twin.spacecraft.spacecraft_thermal import validate_thermal
        validate_thermal(schedule.scenario)
        from planner.plugins.twin.spacecraft.spacecraft_battery import validate_battery
        validate_battery(schedule.scenario)
        from planner.plugins.twin.spacecraft.spacecraft_hardware import cryocooler_available
        cryocooler_available(config)
        from planner.plugins.outer.spacecraft.spacecraft_metrics import normalization
        from planner.plugins.outer.spacecraft.spacecraft_metrics import summarize
        from planner.plugins.scheduler.spacecraft.spacecraft_programs import validate as validate_programs
        validate_programs(schedule.scenario, schedule.goals.get_items())
        normalization(schedule.scenario)
        payload = deepcopy(config["soap_payload"])
        payload["simulation"]["start_time"] = schedule.scenario.epoch_utc.removesuffix("Z")
        payload["simulation"]["interval"] = schedule.scenario.horizon_s
        if config.get("prepared_orbit") is not None:
            from planner.plugins.twin.spacecraft.soap_adapter.orbit_files import artifact_orbit_payload
            payload = artifact_orbit_payload(payload, config["prepared_orbit"], self.artifact_store, self.project_id)
        sequence = action_sequence(schedule)
        adapter = self.adapter
        from planner.plugins.twin.spacecraft.soap_storage import check_spice_paths
        check_spice_paths(self._files_view,payload.get('filenames',{}))
        result = adapter.run(propagation_request(payload, sequence, timeout_seconds=config["soap_timeout_s"]),
                                  cancelled=self.cancelled)
        self.last_native_result = result
        output_errors = []
        try:
            telemetry = telemetry_rows(result, schedule.scenario.epoch_utc)
            output_errors.extend(native_trace_coverage(telemetry, schedule.scenario.horizon_s, payload["simulation"]["output_step"]))
        except (ValueError, OSError) as error:
            # Native rollback после слишком короткого slew может записать
            # повторные timestamps. Этот probe отвергается; поиск вправе
            # попробовать следующий срок вместо падения всего GDS callback.
            telemetry = []
            output_errors.append(Violation(name="soap-output-invalid", code="1225_SOAP_OUTPUT_INVALID",
                message="SOAP не дал корректную временную последовательность", observed=str(error)))
        # L3 КА: импорт ресурcной модели ленивый. Регистрация SOAP-плагина не
        # навязывает native resource extension пользователю антенного сценария.
        from planner.plugins.twin.spacecraft.spacecraft_resources import spacecraft_resource_trace
        from planner.plugins.twin.spacecraft.spacecraft_geometry import geometry_trace
        ephemeris = [row for row in telemetry if row["table"] == "ephemeris"]
        errors = [*output_errors, *geometry_trace(schedule, ephemeris)]
        failed_links = {name for violation in errors for name in violation.activity_ids}
        if not result.ok or any(not violation.activity_ids for violation in errors):
            failed_links.update(action.name for action in schedule.actions if action.kind.startswith("downlink"))
        if reception is not None and result.ok and not output_errors:
            from planner.plugins.twin.spacecraft.ephemerides import trajectory_from_telemetry
            from planner.plugins.experiment.data_transport.reception import trajectory_geometry_hash
            from planner.plugins.twin.spacecraft.spacecraft_units import telemetry_units
            for data in reception.receivers.values():
                orbit = trajectory_from_telemetry(schedule, telemetry, telemetry_units(wheel_count, config.get('orientation', {})),
                                                   max_gap_s=data['max_gap_s'])
                if trajectory_geometry_hash(orbit) != data['geometry_hash']:
                    raise PlannerError("RECEIVER_TRAJECTORY_MISMATCH", "Повторный расчёт аппарата дал другую траекторию; сопровождение нужно пересчитать")
        resource_errors, resource_trace, resource_state = spacecraft_resource_trace(schedule, failed_downlinks=failed_links,
                                                                                    native_telemetry=telemetry,
                                                                                    receiver_admissions=self.receiver_admissions,
                                                                                    control_check=self.resource_control_check)
        errors.extend(resource_errors)
        from planner.plugins.twin.spacecraft.spacecraft_dump_feedback import confirm_recovery_execution
        from planner.plugins.twin.spacecraft.spacecraft_dump_feedback import dump_feedback
        propulsion_errors, realized_durations, momentum_dumps = dump_feedback(schedule, telemetry)
        errors.extend(propulsion_errors)
        from planner.plugins.twin.spacecraft.spacecraft_transition import action_duration_feedback
        duration_errors, duration_hints, native_durations = action_duration_feedback(schedule, result)
        errors.extend(duration_errors)
        realized_durations.update(duration_hints)
        if not result.ok:
            errors.append(Violation(name="soap-result", code=error_code(f"SOAP_{result.status.value}"),
                                    message="SOAP не подтвердил полное исполнение последовательности",
                                    observed=[issue.to_dict() for issue in result.issues]))
        from planner.plugins.twin.spacecraft.spacecraft_wheels import initial_wheel_violations
        errors.extend(initial_wheel_violations(payload, limits, schedule.scenario.horizon_s))
        if not any(row["table"] == "telemetry" for row in telemetry):
            errors.append(Violation(name="telemetry-missing", code="1495_TELEMETRY_MISSING", message="Нет телеметрии маховиков"))
        if any(row["table"] == "telemetry" and any(f"omega_{axis}" not in row for axis in "xyz") for row in telemetry):
            raise PlannerError("SOAP_TELEMETRY_VERSION", "Нужен SOAP с native velocity telemetry; выполните scripts/planner/dependencies.py soap")
        for row in telemetry:
            if row["table"] != "telemetry":
                continue
            for wheel, limit in enumerate(limits, 1):
                value = row.get(f"rw_{wheel}")
                if value is None:
                    errors.append(Violation(name=f"wheel-missing-{wheel}", code="1495_TELEMETRY_MISSING",
                                            message="SOAP не вывел момент требуемого маховика"))
                    continue
                row[f"wheel_{wheel}_margin_nms"] = limit - abs(value)
                if abs(value) > limit:
                    errors.append(Violation(name=f"wheel-{wheel}-{row['time_s']}", code="1632_WHEEL_SATURATION",
                                            message="Насыщение маховика по настоящей телеметрии SOAP",
                                            time_range=[row["time_s"], row["time_s"]], observed=value, limit=limit))
        executed = []
        for action in schedule.actions:
            endpoint = action.parameters.get("pointing_at_end", False)
            science = action.parameters.get("produces_observations", False)
            service = action.kind == "service_scan"
            if not science and not endpoint and not action.parameters.get("requires_pointing", False):
                continue
            # Отсутствующий/непокрытый telemetry interval не считается успешным.
            covered = [r for r in ephemeris if action.start_s <= r["time_s"] <= action.get_end_s()]
            integration = payload["simulation"]["output_step"]
            usable = bool(result.ok and covered and covered[0]["time_s"] <= action.start_s + integration and
                          covered[-1]["time_s"] >= action.get_end_s() - integration and
                          (endpoint or len(covered) >= 2 and integration <= action.duration_s / (1 if service else 2)))
            target = action.parameters.get("target_quaternion_wxyz")
            if target is None:
                raise PlannerError("PHYSICAL_INPUT_MISSING", "Science routine требует target quaternion и pointing tolerance")
            reference = pointing_reference(action.parameters, action.duration_s)
            for row in covered[-1:] if endpoint else covered:
                target_rotation = reference(min(action.duration_s, row["time_s"] - action.start_s))
                actual = Rotation.from_quat([row[f"quat_{axis}"] for axis in "wxyz"], scalar_first=True)
                error = float((target_rotation.inv() * actual).magnitude())
                row["pointing_error_rad"] = error
                usable = usable and error <= action.parameters["pointing_tolerance_rad"]
            if action.kind == "scan_spacecraft":
                rates = [r for r in telemetry if r["table"] == "telemetry" and action.start_s <= r["time_s"] <= action.get_end_s()]
                usable = usable and len(rates) >= 2 and rates[0]["time_s"] <= action.start_s + integration and rates[-1]["time_s"] >= action.get_end_s() - integration
                for row in rates:
                    rate = np.array([row[f"omega_{axis}"] for axis in "xyz"])
                    margins = np.asarray(action.parameters["max_angular_rate_rad_s"]) - abs(rate)
                    row["angular_rate_margin_rad_s"] = float(np.min(margins))
                    usable = usable and bool(np.all(margins >= 0))
            # Ресурсный отказ на интервале исключает измерение; предшествующий
            # критический энергетический отказ не исчезает до конца исполнения.
            for violation in errors:
                if violation_affects_observation(violation, action):
                    usable = False
            held = action.kind == "attitude_hold" and action.parameters.get("requires_pointing") and action.parameters.get("soap",{}).get("kind") == "stop"
            if usable and (science or service or held or (endpoint and action.kind == "slew") or action.kind in {"calibration", "stabilize_after_dump"}):
                executed.append(action.clone())
            elif not usable:
                code = "0759_OBSERVATION_NOT_EXECUTED" if science else "1212_SLEW_NOT_COMPLETED" if endpoint else "0909_POINTING_NOT_CONFIRMED"
                errors.append(Violation(name=f"pointing-{action.name}", code=code,
                                        message="Действие не подтверждено состоянием/наведением приборов",
                                        activity_ids=[action.name], time_range=[action.start_s, action.get_end_s()]))
        # Успешные импульс/скорость не заменяют проверку ориентации удержания.
        confirmed = {a.goal_id for a in executed}
        for recovery in momentum_dumps:
            recovery["complete"] = recovery["complete"] and recovery["stabilization_goal_id"] in confirmed
            if recovery["complete"]:
                executed.extend(a.clone() for a in schedule.actions if a.goal_id == recovery["dump_goal_id"])
        executed.sort(key=lambda a: (a.start_s, a.name))
        final = dict(result.final_state, resources=resource_state)
        if momentum_dumps:
            final["momentum_dumps"] = momentum_dumps
        if schedule.blocks:
            from planner.domain.hierarchy import block_trace_violations
            from planner.physics.telemetry.telemetry_samples import spacecraft_state_samples
            extra = block_trace_violations(schedule, spacecraft_state_samples(schedule.scenario, [*telemetry, *resource_trace]))
            errors.extend(extra)
            rejected = {action for error in extra for action in error.activity_ids}
            executed = [action for action in executed if action.name not in rejected]
        ground_trace = []
        if 'ground_drive' in config:
            from planner.plugins.twin.antenna.ground_drive import ground_drive_trace
            if self.ground_twin is None:
                from planner.plugins.twin.antenna.antennaarray import AntennaTwin
                self.ground_twin = AntennaTwin()
            ground_errors, ground_trace, ground_states, ground_scans = ground_drive_trace(schedule,self.ground_twin)
            errors.extend(ground_errors)
            executed = [a for a in executed if a.kind not in ('calibration_scan','science_scan') or a.name in ground_scans]
            final['ground_stations'] = ground_states
        from planner.plugins.scheduler.spacecraft.observation_sequence import execution_dependencies
        # Prefix L2 ещё может ожидать будущую калибровку; если она присутствует,
        # её неуспешное исполнение уже исключает все зависимые measurements.
        executed, dependency_errors = execution_dependencies(schedule, executed, allow_pending=True)
        errors.extend(dependency_errors)
        executed, recovery_errors = confirm_recovery_execution(schedule, executed, momentum_dumps)
        errors.extend(recovery_errors)
        native = [row for row in telemetry if row["table"] == "telemetry"]
        if native:
            final["wheel_momenta_nms"] = [native[-1].get(f"rw_{i+1}") for i in range(len(limits))]
            # Скорость самого SOAP учитывает собранный им tensor инерции.
            final["angular_velocity_body_rad_s"] = [native[-1][f"omega_{axis}"] for axis in "xyz"]
        from planner.plugins.twin.spacecraft.spacecraft_units import telemetry_units
        output = TwinRunResult(name=f"twin-{schedule.name}", schedule=schedule.clone(), success=not errors,
                             executed_actions=executed, final_state=final, telemetry=[*telemetry, *resource_trace],
                             telemetry_units=telemetry_units(wheel_count, config.get("orientation", {})),
                             feedback=DynamicConstraintFeedback(name="feedback", violations=errors, resource_profiles=resource_trace,
                                                                realized_durations=realized_durations),
                             fidelity="F1", provenance={"engine": self.spec.clone(), "seed": seed,
                                                        "soap_result": self.adapter.capture_result(result, store=self.artifact_store, project_id=self.project_id),
                                                        "native_action_durations": native_durations,
                                                        'failed_downlinks': sorted(failed_links)},
                             applicability=["SOAP certified console; wheel dynamics из native telemetry",
                                            "Ресурсы: заданные bus efficiencies, formatter routing и thermal coefficients",
                                            "Удержание проверяется на выходной сетке SOAP; точность задаётся output_step"])
        from planner.physics.telemetry import soap_position_series
        output.provenance['position_series'] = soap_position_series(schedule.scenario, result.release)
        from planner.plugins.twin.spacecraft.spacecraft_routine_monitor import monitor_spacecraft
        output = monitor_spacecraft(schedule, output)
        if 'ground_drive' in config:
            from planner.plugins.twin.antenna.antennaarray import AXIS_SAMPLE_UNITS
            output.telemetry.extend(ground_trace)
            output.telemetry_units.update(AXIS_SAMPLE_UNITS)
            output.provenance['ground_drive'] = {'engine_id':'antenna','engine':self.ground_twin.spec.clone(), 'entrypoint':'drive_trace',
                'time_basis':'same scheduled scans as spacecraft', 'accepted_scan_ids':sorted(ground_scans),
                'model':'continuous-tracking-v3'}
            output.applicability.append('Ground drives: rigid Az–El axes; empirical servo errors are not modelled')
        summary = summarize(output)
        output.metrics, output.metric_units = summary['metrics'], summary['metric_units']
        output.provenance['execution_metrics'] = summary['provenance']
        from planner.plugins.twin.spacecraft.spacecraft_label_sources import sources
        output.provenance['label_sources'] = sources(output)
        return output


class SoapTransitionOracle:
    """Низкоуровневая проба конечного наведения на явной сетке сроков.

    Проверяет только native success и ориентацию в конце пробы. Полная
    допустимость перехода L2 требует SpacecraftCallbacks/SoapTwin: ресурсы,
    угловая скорость, маховики и геометрия не выводятся из одного quaternion.
    Повторное использование передаётся CachedSoapSimulator с проверкой файлов;
    отдельный кэш по строковым путям не может удостоверить неизменность входов.
    """

    def __init__(self, simulator=None):
        self.adapter = SoapAdapter(simulator)
        self.simulator = self.adapter.simulator

    def close(self):
        self.adapter.close()

    def probe(self, payload, prefix, quaternion_wxyz, *, start_s, duration_grid_s,
              tolerance_rad, timeout_s, cancelled=None):
        """Повторить prefix от исходной эпохи ровно до start_s + проверяемый срок.

        Не оставлять полный горизонт миссии: иначе конечный quaternion
        измерялся бы в другое время, а короткий запрос запускал бы весь сеанс.
        Неудача вычисления/отмена не доказывает физическую невозможность.
        """
        from planner.ports.simulator import SimulationStatus
        if (not isinstance(payload, dict) or not isinstance(payload.get('simulation'), dict)
                or any(type(v) not in (int, float) or not math.isfinite(v) for v in (start_s, tolerance_rad, timeout_s))
                or start_s < 0 or tolerance_rad < 0 or timeout_s <= 0
                or not isinstance(duration_grid_s, (list, tuple)) or not duration_grid_s
                or any(type(v) not in (int, float) or not math.isfinite(v) or v <= 0
                       or not math.isfinite(start_s + v) for v in duration_grid_s)
                or not isinstance(prefix, (list, tuple))
                or any(not isinstance(a, SoapAction) or a.end_s > start_s for a in prefix)):
            raise PlannerError('TRANSITION_PROBE_INVALID', 'Нужны simulation, завершённый prefix, конечные времена и непустая положительная сетка сроков')
        try:
            # Тот же quaternion-контракт, что у единственного адаптера команд.
            target = SoapAction.slew(start_s, duration_grid_s[0], quaternion_wxyz).parameters['quaternion']
        except (TypeError, ValueError, OverflowError) as error:
            raise PlannerError('TRANSITION_PROBE_INVALID', 'Нужен единичный quaternion w,x,y,z') from error
        scope = {'method': 'grid_prefix_replay', 'check_level': 'native_endpoint_pointing',
                 'physical_transition_confirmed': False}
        tried = []

        def pointing_error(quaternion):
            if (not isinstance(quaternion, (list, tuple)) or len(quaternion) != 4
                    or not all(type(v) in (int, float) and math.isfinite(v) for v in quaternion)
                    or abs(math.sqrt(sum(v*v for v in quaternion)) - 1.) > 1e-6):
                return None
            return float((Rotation.from_quat(target, scalar_first=True).inv() *
                          Rotation.from_quat(quaternion, scalar_first=True)).magnitude())

        if cancelled is not None and cancelled():
            return {**scope, 'feasible': False, 'search_complete': False, 'status': 'CANCELLED',
                    'tried': tried, 'reason': 'Проверка отменена'}
        if start_s > 0:
            # Ориентация на границе получается из того же полного префикса.
            # Она нужна только для выбора stop/slew; начальный payload не меняется.
            preceding = deepcopy(payload)
            preceding['simulation']['interval'] = start_s
            initial = self.adapter.run(propagation_request(preceding, prefix, timeout_seconds=timeout_s),
                                       cancelled=cancelled)
            initial_error = pointing_error(initial.final_state.get('quaternion_wxyz'))
            if not initial.ok or initial.status != SimulationStatus.SUCCESS or initial_error is None:
                return {**scope, 'feasible': False, 'search_complete': False,
                        'status': initial.status.value if initial.status != SimulationStatus.SUCCESS else 'OUTPUT_INVALID',
                        'tried': tried, 'prefix_result': initial.to_dict(),
                        'reason': 'Не подтверждена ориентация в конце префикса'}
            scope['initial_attitude_source'] = 'native_prefix'
            scope['prefix_result'] = initial.to_dict()
        else:
            body = payload.get('spacecraft')
            initial_error = pointing_error(body.get('quaternion')) if isinstance(body, dict) else None
            scope['initial_attitude_source'] = 'declared_initial_state' if initial_error is not None else 'unavailable'
        scope['initial_pointing_error_rad'] = initial_error
        aligned = initial_error is not None and initial_error <= tolerance_rad
        for duration in sorted(set(duration_grid_s)):
            if cancelled is not None and cancelled():
                return {**scope, 'feasible': False, 'search_complete': False, 'status': 'CANCELLED',
                        'tried': tried, 'reason': 'Проверка отменена'}
            # Для уже достигнутого наведения проверяется удержание настоящим SOAP.
            # Нулевой поворот не требует задания неопределённой оси манёвра.
            action = SoapAction.stop(start_s, duration) if aligned else SoapAction.slew(start_s, duration, target)
            actions = [*prefix, action]
            bounded = deepcopy(payload)
            bounded['simulation']['interval'] = start_s + duration
            request = propagation_request(bounded, actions, timeout_seconds=timeout_s)
            result = self.adapter.run(request, cancelled=cancelled)
            error = pointing_error(result.final_state.get('quaternion_wxyz'))
            feasible = result.ok and result.status == SimulationStatus.SUCCESS and error is not None and error <= tolerance_rad
            # Это ссылка на конкретную пробу; сами native файлы и их hashes
            # проверяет adapter/cache, а ресурсную допустимость — полный L3.
            key = digest({'payload': request.payload, 'options': request.options, 'run_id': result.run_id,
                          'commit': result.commit, 'release': result.release, 'tolerance_rad': tolerance_rad})
            answer = {'feasible': feasible, 'duration_s': duration, 'probe_end_s': start_s + duration,
                      'pointing_error_rad': error, 'command_kind': action.kind,
                      'result': result.to_dict(), 'certificate': key}
            tried.append(answer)
            if feasible:
                return {**scope, **answer, 'search_complete': True, 'status': 'SUCCESS', 'tried_count': len(tried)}
            if (result.status not in (SimulationStatus.SUCCESS, SimulationStatus.INFEASIBLE)
                    or result.status == SimulationStatus.SUCCESS and (not result.ok or error is None)):
                return {**scope, 'feasible': False, 'search_complete': False,
                        'status': result.status.value if result.status != SimulationStatus.SUCCESS else 'OUTPUT_INVALID',
                        'tried': tried, 'reason': 'Вычисление или выход SOAP не позволяет завершить проверку сроков'}
        return {**scope, 'feasible': False, 'search_complete': True, 'status': 'INFEASIBLE',
                'tried': tried, 'reason': 'Ни один срок заданной сетки не подтвердил конечное наведение'}
