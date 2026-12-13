"""Единая точка входа UI/CLI/HTTP на public API MSB 3.3.0."""

import json
from copy import deepcopy
from pathlib import Path
from typing import get_type_hints

from msb_arch import Manipulator, RequestJournal, RequestMetrics, Super

from planner.errors import PlannerError
from planner.domain.jobs.publications import validate_publications
from planner.runtime.registry import default_registry
from planner.domain import DOMAIN_TYPES, MissionProject, ScenarioSnapshot
from planner.storage.local_project_store import atomic_json, digest


def _journal_literal(value):
    """MSB replay builds a pipeline from already-resolved requests. Quote literal @ values for that pass."""
    if isinstance(value, str) and value.startswith('@'):
        return '@' + value
    if isinstance(value, dict):
        return {key: _journal_literal(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_journal_literal(item) for item in value]
    if isinstance(value, tuple):
        return tuple(_journal_literal(item) for item in value)
    return value


class DurableJournal:
    """Композиция RequestJournal, сохраняющая оригинальный replay формат MSB."""

    def __init__(self, path: Path):
        self.path = path
        self.inner = (RequestJournal.from_entries(json.loads(path.read_text()), limit=None, fingerprints=True)
                      if path.exists() else RequestJournal(limit=None, fingerprints=True))

    def __call__(self, request, call_next):
        """Fsync journal после каждого завершённого request, включая ошибки."""
        try:
            return self.inner(request, call_next)
        finally:
            atomic_json(self.path, self.inner.entries)


class Snapshot(Super):
    """Сохранить проверенный сценарий из рабочего JSON."""

    OPERATION = "snapshot"

    def __init__(self, planner):
        """Связать операцию с контекстом её проекта без обращения к внутренним полям MSB."""
        super().__init__(planner)
        self.planner = planner

    def _snapshot_missionproject(self, obj, attributes):
        """Имя зависит от содержания; прежние snapshots не перезаписываются."""
        if obj is not self.planner.project:
            raise PlannerError('PROJECT_CONTEXT_MISMATCH', 'Для другого проекта нужен его MissionPlanner')
        data = dict(attributes["scenario"])
        data["name"] = "scenario-" + digest(data)[:20]
        scenario = ScenarioSnapshot.from_dict(data)
        if scenario.name in {item.name for item in obj.get_items()}:
            return obj.get_item(scenario.name)
        from planner.runtime.runs.results import publish_named
        return publish_named(self.planner, scenario)


class MissionPlanner(Manipulator):
    """MSB обеспечивает dispatch, DAG, introspection и replay без второго command bus."""

    def __init__(self, project: MissionProject, *, registry=None, journal_path: Path | None = None,
                 run_directory: Path | None = None, control=None, progress=None,
                 artifact_store=None, payload_threshold_bytes=256 * 1024, routine_registry=None, plugins=None,
                 job_reader=None, model_inputs=None, simulator_work_directory=None, operation_guard=None):
        """Apply the optional guard to each resolved contract, including deferred pipeline steps."""
        super().__init__(managing_object=project, base_classes=DOMAIN_TYPES)
        self.project = project
        self.job_reader = job_reader
        self._publication_baseline = validate_publications(project)
        from planner.runtime.engines.routines import default_routine_registry
        self.run_directory, self.progress = run_directory, progress
        self.artifact_store, self.payload_threshold_bytes = artifact_store, payload_threshold_bytes
        from planner.ports.execution.context import EngineContext
        self.engine_context = EngineContext(project=project, run_directory=run_directory,
            artifact_store=artifact_store, control=control, progress=progress, model_inputs=model_inputs,
            simulator_work_directory=simulator_work_directory)
        try:
            self.registry = (default_registry(plugins=plugins, context=self.engine_context) if registry is None
                             else registry.for_context(self.engine_context))
            plugins = self.registry.application_plugins()
            self.routines = default_routine_registry(plugins) if routine_registry is None else routine_registry
            self.engine_context.routines = self.routines
            for plugin in plugins:
                if plugin.configure_planner is not None:
                    plugin.configure_planner(self)
            self.metrics = RequestMetrics()
            self.add_interceptor(self.metrics)
            self.journal = DurableJournal(journal_path) if journal_path else RequestJournal(limit=None, fingerprints=True)
            self.add_interceptor(self.journal)
            from planner.runtime.runs.evaluation_measurements import EvaluationMeasurements
            self.measurements = EvaluationMeasurements(self)
            self.add_interceptor(self.measurements)
            from planner.runtime.catalogue.operation_catalogue import OperationBoundary, assemble_operations
            implementations, catalogue = assemble_operations(plugins, self.operation_implementations(),
                                                             operation_guard=operation_guard)
            for operation in implementations:
                self.register_operation(operation(self))
            supported = self.get_supported_operations()
            if set(supported) != catalogue.operation_names():
                raise PlannerError('OPERATION_DESCRIPTOR_REQUIRED', 'Каждая MSB-операция должна иметь описание в общем каталоге')
            self.operation_catalogue = catalogue
            self.add_interceptor(OperationBoundary(self, catalogue))
            from weakref import ref
            owner = ref(self)
            def invoke(operation, obj, attributes):
                target = owner()
                if target is None:
                    raise PlannerError('ENGINE_CONTEXT_CLOSED', 'Исполнитель этого контекста больше не существует')
                return getattr(target, operation)(obj, **attributes)
            self.engine_context.bind_operations(invoke, supported)
        except BaseException:
            self.engine_context.close()
            raise

    @property
    def control(self):
        """Tasks and engines use the same control for the current run."""
        return self.engine_context.control

    @control.setter
    def control(self, value):
        self.engine_context.control = value

    def child_planner(self, project, run_directory, *, model_inputs=None, simulator_work_directory=None,
                      routine_registry=None):
        """Create isolated engines for a nested run under the same run control."""
        return MissionPlanner(project, registry=self.registry, artifact_store=self.artifact_store,
                              payload_threshold_bytes=self.payload_threshold_bytes, run_directory=run_directory,
                              control=self.control, progress=self.progress, model_inputs=model_inputs,
                              simulator_work_directory=simulator_work_directory, routine_registry=routine_registry)

    def close(self):
        """Release project/run-local engine resources without altering saved data."""
        self.engine_context.close()

    def read_job(self, job_id):
        """Read server state through a port, or a finished run's durable receipt locally."""
        if self.job_reader is not None:
            return self.job_reader(job_id)
        from planner.storage.run_records import completed_job
        return completed_job(self.artifact_store, self.project.name, job_id)

    @staticmethod
    def operation_implementations():
        """Shared MSB verbs; numerical and architecture-specific implementations belong to plugins."""
        from planner.operations.constraints import ConstraintCoverage
        from planner.operations.hierarchy import OPERATIONS as HIERARCHY_OPERATIONS
        from planner.operations.routines import InstantiateRoutine
        from planner.operations.tasks import RunTask
        from planner.operations.pipelines import RunPipeline, RunTrainingPipeline
        from planner.operations.workflow import OPERATIONS
        from planner.plugins.training.core.operations import Propose, Train
        return (Snapshot, ConstraintCoverage, InstantiateRoutine, *OPERATIONS, *HIERARCHY_OPERATIONS,
                RunTask, RunPipeline, RunTrainingPipeline, Train, Propose)

    def register_operation(self, super_instance, operation=None, *, descriptor=None):
        """Register an installed extension through MSB, with the same mandatory public contract."""
        catalogue = self.__dict__.get('operation_catalogue')
        if catalogue is not None:
            if descriptor is None:
                raise PlannerError('OPERATION_DESCRIPTOR_REQUIRED', 'Дополнительной операции нужен OperationDescriptor')
            name = operation or super_instance.OPERATION
            if descriptor.operation != name or descriptor.task is not None:
                raise PlannerError('OPERATION_DESCRIPTOR_INVALID', 'Контракт должен описывать регистрируемый глагол')
            catalogue.check_registration(descriptor, namespace=descriptor.provider_id)
        super().register_operation(super_instance, operation=operation)
        if catalogue is not None:
            catalogue.register(descriptor)
            self.engine_context._operations = self.engine_context._operations | {name}

    def validate_request(self, operation, obj=None, attributes=None, *, contract_version=None):
        """Dry-run the same contract used by dispatch and worker admission; run no algorithms."""
        validate_publications(self.project, expected=self._publication_baseline)
        return self.operation_catalogue.normalize(operation, self.project if obj is None else obj,
            {} if attributes is None else attributes, context=self, contract_version=contract_version)

    def history(self, name=None, changed_only=False):
        """Прочитать журнал запросов в памяти или на диске через public MSB.

        Атрибут journal остаётся объектом для существующего Python API;
        у базового Manipulator одноимённый метод возвращает этот объект.
        """
        journal = self.journal.inner if isinstance(self.journal, DurableJournal) else self.journal
        entries = journal.changed() if changed_only else journal.entries
        return entries if name is None else [entry for entry in entries if entry.get('object') == name]

    def replay(self, journal=None, skip_failures=True, concurrent=False):
        """Повторить запросы средствами MSB в проекте этого планировщика.

        journal — записи, RequestJournal или DurableJournal; без аргумента
        используется собственный журнал. Для независимого повторения нужно
        передать записи новому MissionPlanner с отдельным исходным проектом.
        """
        journal = self.journal if journal is None else journal
        if isinstance(journal, DurableJournal):
            journal = journal.inner
        # Повторение переносит записи, а не ссылки на живые объекты другого
        # планировщика. Восстановление адресов выполняет сам публичный MSB API.
        if isinstance(journal, RequestJournal):
            journal = journal.entries
        if isinstance(journal, (list, tuple)):
            journal = [{**entry, 'attributes': _journal_literal(entry.get('attributes') or {})} for entry in journal]
        return super().replay(journal, skip_failures=skip_failures, concurrent=concurrent)

    def get_catalogue(self) -> dict:
        """Формы и доступные операции происходят из модели самого MSB."""
        from planner.domain.data.configuration_help import configuration_help
        from planner.domain.data.documentation import model_field_descriptions
        from planner.domain import configurable_types
        fields = {cls.__name__: {name: str(annotation).replace("typing.", "")
                                for name, annotation in get_type_hints(cls).items() if not name.startswith("_")}
                  for cls in DOMAIN_TYPES}
        descriptions = {cls.__name__: cls.__doc__ for cls in DOMAIN_TYPES}
        with self.registry.plugin_snapshot() as plugins:
            contracts = self.operation_catalogue.describe()
            return {"model": self.describe_model(), "operations": self.describe_operations(),
                    "providers": {plugin.name: {"version": plugin.version, **deepcopy(plugin.availability)}
                                  for plugin in plugins},
                    "public_operations": contracts,
                    "tasks": self.registry.describe_tasks(contracts),
                    **self.registry.describe_inputs(plugins),
                    "data_views": deepcopy({key: value for plugin in plugins for key, value in plugin.data_views.items()}),
                    "model_modules": {cls.__name__: cls.__module__ for cls in DOMAIN_TYPES}, "fields": fields, "descriptions": descriptions, "field_descriptions": deepcopy(model_field_descriptions()),
                    "configuration_help": configuration_help(plugins),
                    "configuration_types": list(configurable_types()),
                    "engines": self.registry.describe(), "routine_compilers": self.routines.provenance()}

    def materialize(self, entity):
        """Python-операции используют тот же lazy artifact store, что и Web/CLI."""
        if self.artifact_store is None:
            return entity
        from planner.storage.payloads import hydrate
        return hydrate(entity, self.artifact_store, self.project.name)
