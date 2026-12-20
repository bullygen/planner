"""L3 wrapper поверх единственного SOAP adapter, без прямого запуска native binary.

Варианты: spacecraft и svlbi (космический сегмент). Антенная сеть не использует
этот twin. Общая динамика КА находится здесь, а конкретные режимы приборов и
ресурсов задаются snapshot.config; scientific inference выбирается отдельно в L4.

Upstream не имеет stateful checkpoint: prefix oracle честно повторяет всю
последовательность из исходного payload. Результаты имеют exact release/commit.
"""

from bisect import bisect_left, bisect_right
from contextlib import contextmanager
from contextvars import ContextVar
from copy import copy, deepcopy
import tempfile
from operator import itemgetter
from pathlib import Path
import math

import numpy as np
from scipy.spatial.transform import Rotation

from planner.plugins.scheduler.spacecraft.program import labels as program
from planner.plugins.twin.spacecraft.soap_adapter import SoapAction
from planner.plugins.twin.spacecraft.soap_adapter import SoapAdapter
from planner.plugins.twin.spacecraft.soap_adapter import SoapSimulator
from planner.plugins.twin.spacecraft.soap_adapter.adapter import uncached
from soap_adapter.outputs import iter_table_rows, parse_timestamp
from planner.runtime.engines.implementation import content_hash, engine_spec, implementation_manifest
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
    ordered = sorted(schedule.actions, key=lambda action: action.start_s)
    return [command for action in ordered if (command := soap_action(action, action.start_s)) is not None]


def telemetry_rows(result, epoch):
    """Собрать строки L3 потоком, без второй копии таблиц; память результата O(N)."""
    start = parse_timestamp(epoch)
    rows = []
    required = {prefix + axis for prefix, axes in (("coord_", "xyz"), ("quat_", "wxyz")) for axis in axes}
    for kind in ("ephemeris", "telemetry"):
        path = result.artifacts.get(kind)
        if path and Path(path).is_file():
            for columns, timestamp, values in iter_table_rows(path):
                row = {"time_s": (timestamp - start).total_seconds(), "table": kind,
                       **dict(zip(columns[1:], values))}
                if kind == "ephemeris":
                    if not required.issubset(row):
                        raise ValueError("ephemeris lacks position or quaternion columns")
                    if not math.isclose(math.hypot(*(row['quat_' + axis] for axis in 'wxyz')), 1., abs_tol=1e-3, rel_tol=0):
                        raise ValueError("ephemeris quaternion norm differs from one")
                rows.append(row)
    return rows


def _action_samples(rows, action, step, minimum):
    """iter_table_rows проверяет порядок. Отсчёты на обеих границах входят в проверку."""
    time = itemgetter("time_s")
    start, end = action.start_s, action.get_end_s()
    first = bisect_left(rows, start, key=time)
    last = bisect_right(rows, end, lo=first, key=time)
    covered = last - first >= minimum and time(rows[first]) <= start + step and time(rows[last - 1]) >= end - step
    return rows[first:last], covered


class SoapTwin:
    """Сочетание SOAP attitude/wheels и независимых ресурсных балансов."""

    DOMAINS = ('spacecraft', 'svlbi')
    candidate_checks = staticmethod(candidate_sequences)

    def independent_radio_contacts(self, commands):
        """Only native radio commands outside the maneuver sequence preserve the orbit."""
        return type(self) is SoapTwin and self._owns_simulator and all(
            command.parameters.get('soap') == {'kind': 'none'} and 'spacecraft' not in command.resources
            for command in commands
        )

    exposure_actions = program.exposure_actions

    IMPLEMENTATION_FILES = {
        'project_files': 'soap_storage.py',
        'schema_validation': '../../../ports/schema.py',
        "units": 'telemetry/units.py', "routine_monitor": 'telemetry/routine_monitor.py',
                            "svlbi_sequence": '../../scheduler/spacecraft/observation_sequence.py',
                            "svlbi_receivers": 'radio/receiver_modes.py',
                            "transition_measurements": 'telemetry/transition.py',
                            "parameter_passport": 'telemetry/passport.py',
                            "parameter_registry": '../../parameters.py',
                            "parameter_schema": '../../parameter-registry-1.0.schema.json',
                            'program_labels': '../../scheduler/spacecraft/program/labels.py',
                            'program_metrics': '../../outer/spacecraft/spacecraft_programs.py',
                            "receiver_groups": '../../../physics/instrumentation/instrument_bands.py',
                            "label_sources": 'telemetry/label_sources.py', "label_contract": '../label_sources.py',
                            "simulator_request": '../../../ports/simulator.py', "simulator_adapter": 'soap_adapter/adapter.py',
                            "recovery": 'faults/recovery.py', "recovery_assessment": '../recovery/__init__.py',
                            "named_failures": 'faults/failures.py',
                            "parameter_failures": 'faults/parameter_failures.py', "parameter_sampling": '../failures/parameter_sampling.py',
                            "dump_feedback": 'faults/dump_feedback.py',
                            "propulsion_contract": '../../../physics/spacecraft/propulsion.py',
                            "hardware_failures": 'equipment/hardware.py', "storage_lineage": 'spacecraft_storage.py',
                            "link_availability": 'radio/links.py',
                            "receiver_admission": 'radio/reception.py',
                            "receiver_format": '../../experiment/data_transport/reception.py',
                            "trajectory_reader": 'ephemerides.py',
                            "source_trajectory": '../../../physics/spacecraft/trajectory.py',
                            "trajectory_format": '../../science/astrometry/trajectories.py',
                            "observation_masks": '../../science/spacecraft/coverage/masks.py',
                            'interval_coverage': '../../../physics/data_transport/coverage.py',
                            "trace_contract": 'spacecraft_trace_contract.py', "geometry": 'equipment/geometry.py',
                            "wheel_inputs": 'equipment/wheels.py', "transmitter_axes": 'radio/transmitter_axes.py',
                            "orientation": '../../../physics/spacecraft/orientation.py', "instrument": 'spacecraft_instrument.py',
                            'calibration_catalogue': '../../../physics/astrometry/calibration.py',
                            "ground_drive": '../antenna/ground_drive.py', "antenna_trace": '../antenna/antennaarray.py',
                            "antenna_drive_fields": '../antenna/antenna_units.py',
                            "antenna_kinematics": '../../../physics/antenna/antenna.py', "antenna_axis_motion": '../../../physics/antenna/antenna_motion.py',
                            "sky_field": '../../../physics/spacecraft/sky_field.py',
                            "resource_balance": 'spacecraft_resources.py', "thermal_inputs": 'spacecraft_thermal.py',
                            "battery_inputs": 'equipment/battery.py',
                            "resource_ledger": 'equipment/ledger.py', "ledger_contract": '../resource_ledger.py',
                            "execution_metrics": '../../outer/spacecraft/spacecraft_metrics.py',
                            "downlink_streams": 'radio/downlink.py', "delivery_clock": 'radio/delivery_clock.py',
                            "fifo_clock": '../../../physics/data_transport/fluid_fifo.py', "freshness_inputs": '../../../physics/data_transport/freshness.py',
                            "routine_conditions": '../../../domain/simulation/routine_conditions.py', "condition_feedback": '../routine_monitor.py'}

    def configuration_unit(self, path, snapshot):
        """Ресурсы КА/SVLBI и явно описанные механические входы certified SOAP."""
        from planner.domain.data.parameter_units import matched_unit
        from planner.plugins.twin.spacecraft.telemetry.units import CONFIGURATION_UNITS
        return matched_unit(path, CONFIGURATION_UNITS)

    def failure_model(self):
        """Воздействия КА находятся в L3-плагине; реестр MSB о них не знает."""
        from planner.plugins.twin.spacecraft.faults import failures
        return failures

    def recovery_model(self):
        """Подготовка событий spacecraft/SVLBI; общий APS не знает виды отказов."""
        from planner.plugins.twin.spacecraft.faults import recovery
        return recovery

    def resource_ledger(self, **configuration):
        """Отдельная модель балансов; не выдаёт resource-only расчёт за SOAP dynamics."""
        from planner.plugins.twin.spacecraft.equipment.ledger import SpacecraftResourceLedger
        return SpacecraftResourceLedger(**configuration)

    def __init__(self, simulator=None, *, artifact_store=None, project_id=None, run_directory=None, pinned_inputs=None, ground_twin=None):
        self._simulator = simulator
        self._owns_simulator = simulator is None
        self._local_adapter = self._files_view = self._runtime_owner = None
        self.run_directory, self.pinned_inputs = run_directory, pinned_inputs
        self.ground_twin = ground_twin
        self.artifact_store, self.project_id = artifact_store, project_id
        self.cancelled = None
        self.resource_control_check = None
        self.last_native_result = None
        self.receiver_admissions = None
        from planner.plugins.twin.spacecraft.faults.failures import SUPPORTED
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
            data_root = None
            if self.artifact_store is not None and self.project_id:
                from planner.plugins.twin.spacecraft.soap_storage import prepare_files, pin_inputs
                parent = (Path(self.run_directory) if self.run_directory is not None else
                          self.artifact_store.project_path(self.project_id)/'models')/'soap'
                parent.mkdir(parents=True, exist_ok=True)
                data_root = Path(tempfile.mkdtemp(prefix='execution-', dir=parent))
                refs = self.pinned_inputs if self.pinned_inputs is not None else pin_inputs(self.artifact_store, self.project_id)
                self._files_view = data_root/'Files'
                prepare_files(self.artifact_store, self.project_id, self._files_view, refs)
            self._local_adapter = SoapAdapter(data_root=data_root)
            self._simulator = self._local_adapter.simulator
        return self._simulator

    def close(self):
        if not self._owns_simulator:
            return
        if self._files_view is not None and self._files_view.is_dir():
            import shutil
            shutil.rmtree(self._files_view)
            self._files_view = None
        if self._local_adapter is not None:
            self._local_adapter.close()
            self._local_adapter = None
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
            backend = uncached(simulator)
            root = getattr(backend, "root", None)
            data_root = getattr(backend, 'data_root', None)
        else:
            root = soap_installation_root(getattr(self.artifact_store, "root", None))
            data_root = catalogue_root(getattr(self.artifact_store, "root", None))
        result["installation"] = soap_manifest(root, data_root=data_root) if root is not None else None
        refs = self.pinned_inputs if self.pinned_inputs is not None else recorded_inputs(self.artifact_store, self.project_id)
        if simulator is None and result['installation'] is not None:
            if not include_project_inputs:
                result['installation'].pop('actual_assets_sha256', None)
            elif refs is not None:
                result['installation']['actual_assets_sha256'] = {name: raw['sha256'] for name, raw in refs.items()}
        if self.receiver_admissions is not None:
            result['receiver_admissions'] = {key: digest(value.to_dict()) for key, value in self.receiver_admissions.items()}
        return result

    def capabilities(self):
        """Объявить только реальные свойства текущего адаптера и активной установки."""
        return {**self.spec.capabilities, **self.adapter.capabilities()}

    def transition_cache_identity(self, snapshot):
        """Полная идентичность физического oracle, включая actual binary/Files/libs."""
        from soap_adapter.provenance import installation_assets
        backend = uncached(self.simulator)
        executable = getattr(getattr(backend, "lifecycle", None), "executable", None)
        if executable is None or not Path(executable).is_file() or getattr(backend, "root", None) is None:
            # Пользовательский backend без проверяемой установки не получает
            # память-кэш L2. Его обычный execute/preflight сохраняется.
            return None
        return {"twin": implementation_manifest(type(self)), "inputs": self.provenance_inputs(),
                "assets": installation_assets(backend.root, data_root=getattr(backend, 'data_root', None)),
                "external": self.model_inputs(snapshot),
                "actual_binary_sha256": content_hash(executable)}

    def recheck_full_plan(self, schedule, seed=42):
        """Новый полный native rollout: не принимать cache prefix за финальный прогон."""
        from soap_adapter.cache import CachedSoapSimulator
        if not isinstance(self._simulator, CachedSoapSimulator):
            return self.simulate_nominal(schedule, seed)
        fresh = copy(self)
        fresh._runtime_owner = None
        fresh._simulator = copy(self._simulator)
        fresh._simulator.simulator = uncached(self._simulator)
        fresh._simulator.enabled = False
        self.last_native_result = fresh.last_native_result = None
        try:
            return fresh.simulate_nominal(schedule, seed)
        finally:
            # Recorder после ошибки parser должен видеть именно этот вызов,
            # а не старый prefix, оставшийся на исходном экземпляре twin.
            self.last_native_result = fresh.last_native_result

    def _payload(self, snapshot, **simulation):
        config = snapshot.config
        payload = deepcopy(config['soap_payload'])
        if simulation:
            payload['simulation'].update(simulation)
        if config.get('prepared_orbit') is not None:
            from planner.plugins.twin.spacecraft.soap_adapter.orbit_files import artifact_orbit_payload
            return artifact_orbit_payload(payload, config['prepared_orbit'], self.artifact_store, self.project_id)
        return payload

    def model_inputs(self, snapshot):
        """Внешние overrides и орбита данного instance входят в ключ учебного кэша."""
        from soap_adapter.payload import prepare_payload
        from soap_adapter.provenance import external_data_manifest
        from planner.plugins.twin.spacecraft.soap_storage import native_tables
        payload = self._payload(snapshot)
        simulator = uncached(self.simulator)
        data_root = getattr(simulator, 'data_root', None) or simulator.root / 'data'
        files = (data_root/'Files').absolute()
        prepared, _ = prepare_payload(native_tables(payload, files), source_dir=Path.cwd(),
                                      run_dir=data_root / 'history', files_dir=files)
        manifest = external_data_manifest(prepared)
        # File hashes, sizes and names identify the input table. A fresh native
        # working directory for identical CAS bytes must not change an L2 certificate.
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
        from planner.plugins.twin.spacecraft.radio.reception import ReceiverAdmissions
        reception = (ReceiverAdmissions(schedule, self.receiver_admissions)
                     if self.receiver_admissions is not None else None)
        from planner.plugins.twin.spacecraft.telemetry.passport import checked_passport
        registry, _ = checked_passport(schedule.snapshot)
        config = schedule.snapshot.config
        from planner.plugins.twin.spacecraft.equipment.wheels import validated_wheel_limits
        limits, wheel_count = validated_wheel_limits(config)
        from planner.plugins.twin.spacecraft.spacecraft_thermal import validate_thermal
        validate_thermal(schedule.snapshot)
        from planner.plugins.twin.spacecraft.equipment.battery import validate_battery
        validate_battery(schedule.snapshot, registry=registry)
        from planner.plugins.twin.spacecraft.equipment.hardware import cryocooler_available
        cryocooler_available(config)
        from planner.plugins.outer.spacecraft.spacecraft_metrics import normalization
        from planner.plugins.outer.spacecraft.spacecraft_metrics import summarize
        program.validate(schedule.snapshot, schedule.goals.get_items())
        normalization(schedule.snapshot)
        payload = self._payload(schedule.snapshot, start_time=schedule.snapshot.epoch_utc.removesuffix("Z"),
                                interval=schedule.snapshot.horizon_s)
        sequence = action_sequence(schedule)
        adapter = self.adapter
        result = adapter.propagate(payload, actions=sequence, timeout_seconds=config["soap_timeout_s"],
                                   cancelled=self.cancelled)
        self.last_native_result = result
        output_errors = []
        try:
            telemetry = telemetry_rows(result, schedule.snapshot.epoch_utc)
            output_errors.extend(native_trace_coverage(telemetry, schedule.snapshot.horizon_s, payload["simulation"]["output_step"]))
        except (ValueError, OSError) as error:
            # Native rollback после слишком короткого slew может записать
            # повторные timestamps. Этот probe отвергается; поиск вправе
            # попробовать следующий срок вместо падения всего GDS callback.
            telemetry = []
            output_errors.append(Violation(name="soap-output-invalid", code="1225_SOAP_OUTPUT_INVALID",
                message="SOAP не дал корректную временную последовательность", observed=str(error)))
        # L3 КА: импорт ресурcной модели ленивый. Регистрация SOAP-плагина не
        # навязывает native resource extension пользователю антенного варианта.
        from planner.plugins.twin.spacecraft.spacecraft_resources import spacecraft_resource_trace
        from planner.plugins.twin.spacecraft.equipment.geometry import geometry_trace
        ephemeris = [row for row in telemetry if row["table"] == "ephemeris"]
        errors = [*output_errors, *geometry_trace(schedule, ephemeris)]
        failed_links = {name for violation in errors for name in violation.activity_ids}
        if not result.ok or any(not violation.activity_ids for violation in errors):
            failed_links.update(action.name for action in schedule.actions if action.kind.startswith("downlink"))
        from planner.plugins.twin.spacecraft.telemetry.units import telemetry_units
        units = telemetry_units(wheel_count, config.get("orientation", {}))
        if reception is not None and result.ok and not output_errors:
            from planner.plugins.twin.spacecraft.ephemerides import trajectory_from_telemetry
            from planner.plugins.experiment.data_transport.reception import trajectory_geometry_hash
            for data in reception.receivers.values():
                orbit = trajectory_from_telemetry(schedule, telemetry, units, max_gap_s=data['max_gap_s'])
                if trajectory_geometry_hash(orbit) != data['geometry_hash']:
                    raise PlannerError("RECEIVER_TRAJECTORY_MISMATCH", "Повторный расчёт аппарата дал другую траекторию; сопровождение нужно пересчитать")
        resource_errors, resource_trace, resource_state = spacecraft_resource_trace(schedule, failed_downlinks=failed_links,
                                                                                    native_telemetry=telemetry,
                                                                                    receiver_admissions=self.receiver_admissions,
                                                                                    control_check=self.resource_control_check)
        errors.extend(resource_errors)
        from planner.plugins.twin.spacecraft.faults.dump_feedback import confirm_recovery_execution
        from planner.plugins.twin.spacecraft.faults.dump_feedback import dump_feedback
        propulsion_errors, realized_durations, momentum_dumps = dump_feedback(schedule, telemetry)
        errors.extend(propulsion_errors)
        from planner.plugins.twin.spacecraft.telemetry.transition import action_duration_feedback
        duration_errors, duration_hints, native_durations = action_duration_feedback(schedule, result)
        errors.extend(duration_errors)
        realized_durations.update(duration_hints)
        if not result.ok:
            errors.append(Violation(name="soap-result", code=error_code(f"SOAP_{result.status.value}"),
                                    message="SOAP не подтвердил полное исполнение последовательности",
                                    observed=[issue.to_dict() for issue in result.issues]))
        from planner.plugins.twin.spacecraft.equipment.wheels import initial_wheel_violations
        errors.extend(initial_wheel_violations(payload, limits, schedule.snapshot.horizon_s))
        native = [row for row in telemetry if row["table"] == "telemetry"]
        if not native:
            errors.append(Violation(name="telemetry-missing", code="1495_TELEMETRY_MISSING", message="Нет телеметрии маховиков"))
        if any(not {"omega_x", "omega_y", "omega_z"}.issubset(row) for row in native):
            raise PlannerError("SOAP_TELEMETRY_VERSION", "Нужен SOAP с native velocity telemetry; выполните scripts/planner/dependencies.py soap")
        for row in native:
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
            integration = payload["simulation"]["output_step"]
            covered, complete = _action_samples(ephemeris, action, integration, 1 if endpoint else 2)
            usable = result.ok and complete and (endpoint or integration <= action.duration_s / (1 if service else 2))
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
                rates, complete = _action_samples(native, action, integration, 2)
                usable = usable and complete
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
            extra = block_trace_violations(schedule, spacecraft_state_samples(schedule.snapshot, [*telemetry, *resource_trace]))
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
        if native:
            final["wheel_momenta_nms"] = [native[-1].get(f"rw_{i+1}") for i in range(len(limits))]
            # Скорость самого SOAP учитывает собранный им tensor инерции.
            final["angular_velocity_body_rad_s"] = [native[-1][f"omega_{axis}"] for axis in "xyz"]
        output = TwinRunResult(name=f"twin-{schedule.name}", schedule=schedule.clone(), success=not errors,
                             executed_actions=executed, final_state=final, telemetry=[*telemetry, *resource_trace],
                             telemetry_units=units,
                             feedback=DynamicConstraintFeedback(name="feedback", violations=errors, resource_profiles=resource_trace,
                                                                realized_durations=realized_durations),
                             fidelity="F1", provenance={"engine": self.spec.clone(), "seed": seed,
                                                        "soap_result": adapter.capture_result(result, store=self.artifact_store, project_id=self.project_id),
                                                        "native_action_durations": native_durations,
                                                        'failed_downlinks': sorted(failed_links)},
                             applicability=["SOAP certified console; wheel dynamics из native telemetry",
                                            "Ресурсы: заданные bus efficiencies, formatter routing и thermal coefficients",
                                            "Удержание проверяется на выходной сетке SOAP; точность задаётся output_step"])
        from planner.physics.telemetry import soap_position_series
        output.provenance['position_series'] = soap_position_series(schedule.snapshot, result.release)
        from planner.plugins.twin.spacecraft.telemetry.routine_monitor import monitor_spacecraft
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
        from planner.plugins.twin.spacecraft.telemetry.label_sources import sources
        output.provenance['label_sources'] = sources(output)
        return output
