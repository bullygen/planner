"""Runtime-only engine factories and project/run services; never serialized as experiment data."""
import inspect
from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from threading import RLock
from weakref import ref

from planner.errors import PlannerError


class EngineContext:
    """One project's execution services; no numerical policy and no owning Manipulator reference."""

    def __init__(self, *, project=None, project_id=None, run_directory=None, artifact_store=None,
                 control=None, progress=None, model_inputs=None, simulator_work_directory=None):
        self.model_inputs = model_inputs or {}
        self.project = project
        self.project_id = project.name if project is not None else project_id
        self.run_directory = Path(run_directory) if run_directory is not None else None
        # Nested optimizers keep their own checkpoints but allocate unique native directories
        # directly beneath the job root. SPICE kernel paths have a fixed maximum length.
        self.simulator_work_directory = self.run_directory if simulator_work_directory is None else Path(simulator_work_directory)
        self.artifact_store, self.control, self.progress = artifact_store, control, progress
        self.registry = self.routines = None
        self._invoke = None
        self._operations = frozenset()
        self._closed = False

    def bind_operations(self, invoke, operations):
        """The host supplies a narrow MSB invocation function, once construction is complete."""
        if self._invoke is not None:
            raise PlannerError('ENGINE_CONTEXT_BOUND', 'Контекст уже имеет исполнителя операций')
        self._invoke, self._operations = invoke, frozenset(operations)

    def ensure_open(self):
        """Metadata lookup and factory construction do not invoke a computation callback."""
        if self._closed:
            raise PlannerError('ENGINE_CONTEXT_CLOSED', 'Контекст запуска закрыт')
        if self.project is not None and self.project.name != self.project_id:
            raise PlannerError('ENGINE_CONTEXT_CHANGED', 'Изменена идентичность проекта текущего запуска')

    def check(self):
        self.ensure_open()
        callback = self.control if callable(self.control) else getattr(self.control, 'check', None)
        if callback is not None:
            callback()

    def invoke(self, operation, obj, **attributes):
        self.check()
        if self._invoke is None or operation not in self._operations:
            raise PlannerError('ENGINE_CONTEXT_UNBOUND', 'Операция недоступна в этом контексте', operation=operation)
        return self._invoke(operation, obj, attributes)

    def cancelled(self):
        callback = getattr(self.control, 'cancelled', None)
        return self._closed or bool(callback() if callable(callback) else False)

    def report_progress(self, value):
        callback = self.progress if callable(self.progress) else getattr(self.control, 'progress', None)
        if callable(callback):
            callback(value)

    def __getattr__(self, name):
        # Compatibility for established adapter helpers: only declared public operations,
        # not arbitrary attributes or internal methods of MissionPlanner.
        if name in self.__dict__.get('_operations', ()):
            return lambda obj, **attributes: self.invoke(name, obj, **attributes)
        raise AttributeError(name)

    def materialize(self, entity):
        self.check()
        if self.artifact_store is None:
            return entity
        from planner.storage.payloads import hydrate
        return hydrate(entity, self.artifact_store, self.project_id)

    def evaluation_inputs(self, intent):
        """Read the external inputs declared by this project's providers."""
        self.check()
        from planner.runtime.provenance import evaluation_input_manifest
        return evaluation_input_manifest(intent, plugins=self.registry.plugins)

    def software_manifest(self):
        self.check()
        from planner.runtime.provenance import software_manifest
        if self.routines is None:
            from planner.runtime.engines.routines import default_routine_registry
            self.routines = default_routine_registry(self.registry.application_plugins())
        return software_manifest(planner=self)

    @property
    def has_dispatch(self):
        return self._invoke is not None and not self._closed

    def close(self):
        """Revoke operations and release the process-local engine state."""
        if self._closed:
            return
        self._closed = True
        self._invoke = None
        if self.registry is not None:
            self.registry.close()


def engine_context(value):
    """Accept an already scoped context, or obtain the public context of an old caller."""
    if isinstance(value, EngineContext):
        return value
    context = getattr(value, 'engine_context', None)
    if not isinstance(context, EngineContext):
        raise PlannerError('ENGINE_CONTEXT_REQUIRED', 'Нужен контекст проекта/запуска')
    return context


@dataclass(frozen=True)
class EngineFactory:
    """Trusted installed declaration. Each context receives a newly constructed adapter."""

    kind: str
    plugin_id: str
    create: Callable

    def __post_init__(self):
        if (self.kind not in {'outer', 'scheduler', 'twin', 'observation', 'science', 'training'}
                or not isinstance(self.plugin_id, str) or not self.plugin_id.strip()
                or inspect.iscoroutinefunction(self.create)):
            raise PlannerError('ENGINE_FACTORY_INVALID', 'Нужны роль и непустой ID движка')
        try:
            inspect.signature(self.create).bind(None)
        except (TypeError, ValueError) as error:
            raise PlannerError('ENGINE_FACTORY_INVALID', 'Фабрика принимает один EngineContext') from error

    def construct(self, context):
        context.ensure_open()
        engine = self.create(context)
        claim_engine(engine, context)
        from planner.domain.models import EngineSpec
        spec = getattr(engine, 'spec', None)
        if not isinstance(spec, EngineSpec) or (spec.kind, spec.plugin_id) != (self.kind, self.plugin_id):
            closer = getattr(engine, 'close', None)
            if callable(closer):
                closer()
            raise PlannerError('ENGINE_FACTORY_RESULT_INVALID', 'Фабрика вернула движок другой роли или ID')
        return engine

    def provenance(self):
        """Track constructor code too; parameters belong in the constructed EngineSpec.config."""
        from functools import partial

        from planner.runtime.engines.implementation import _function_identity
        target = self.create
        while isinstance(target, partial):
            target = target.func
        if not (inspect.isroutine(target) or inspect.isclass(target)):
            target = type(target)
        return {'kind': self.kind, 'plugin_id': self.plugin_id,
                'implementation': _function_identity(target)}


# Only weak ownership records live here; neither engines nor planners are global singletons.
_OWNERS = {}
_OWNERS_LOCK = RLock()


def claim_engine(engine, context):
    """Reject a factory returning one mutable singleton for two execution contexts."""
    identity = id(engine)
    def expired(weak):
        with _OWNERS_LOCK:
            if _OWNERS.get(identity, (None,))[0] is weak:
                _OWNERS.pop(identity, None)
    try:
        weak = ref(engine, expired)
    except TypeError as error:
        raise PlannerError('ENGINE_FACTORY_RESULT_INVALID', 'Фабрика должна вернуть отдельный экземпляр Python-класса') from error
    with _OWNERS_LOCK:
        previous = _OWNERS.get(identity)
        if previous is not None and previous[0]() is engine and previous[1]() is not context:
            raise PlannerError('ENGINE_FACTORY_SHARED_INSTANCE', 'Фабрика повторно использовала экземпляр другого контекста')
        _OWNERS[identity] = (weak, ref(context))


def copy_engine(engine, memo):
    """Legacy explicit instances are copied, never silently shared between projects."""
    try:
        result = deepcopy(engine, memo)
    except Exception as error:
        raise PlannerError('ENGINE_FACTORY_REQUIRED', 'Для этого состояния нужна явная EngineFactory') from error
    if result is engine:
        raise PlannerError('ENGINE_FACTORY_REQUIRED', 'Движок не допускает независимую копию; объявите фабрику')
    return result
