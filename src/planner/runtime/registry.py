"""Allowlist установленных plugins: путь из JSON никогда не импортируется."""

import inspect
from contextlib import contextmanager
from contextvars import ContextVar
from importlib import metadata
from pathlib import Path

from planner.runtime.provenance import content_hash
from planner.domain import EngineSpec
from planner.errors import PlannerError
from planner.domain.content import digest

_plugin_scope = ContextVar("planner_plugin_scope", default=None)


def implementation_manifest(engine_class):
    """Сохранить код класса и его предков; пути отсчитываются от места объявления.

    Наследование не переносит файлы библиотеки в каталог пользовательского
    расширения. Дополнительные объявления не скрывают зависимости предков.
    Входной JSON проекта не определяет эти пути.
    """
    module = Path(inspect.getfile(engine_class)).resolve()
    owner = next((base for base in engine_class.__mro__ if 'IMPLEMENTATION_FILES' in base.__dict__), None)
    paths, packages = {'module': module}, set()

    def add(name, path):
        if name in paths:
            raise PlannerError('ENGINE_PROVENANCE_INVALID', 'Повтор имени зависимости в иерархии классов', dependency=name)
        paths[name] = path

    for base in engine_class.__mro__:
        if base is object:
            continue
        declared = base.__dict__.get('IMPLEMENTATION_FILES', {})
        required = base.__dict__.get('IMPLEMENTATION_PACKAGES', ())
        if (not isinstance(declared, dict) or any(not isinstance(key, str) or not key or key == 'module' for key in declared)
                or not isinstance(required, (tuple, list)) or any(not isinstance(name, str) or not name for name in required)):
            raise PlannerError('ENGINE_PROVENANCE_INVALID', 'Нужны именованные IMPLEMENTATION_FILES и список IMPLEMENTATION_PACKAGES')
        packages.update(required)
        try:
            origin = Path(inspect.getfile(base)).resolve()
        except TypeError:
            if declared:
                raise PlannerError('ENGINE_PROVENANCE_INVALID', 'У класса с зависимостями нет исходного файла') from None
            continue  # Встроенные типы Python учитываются версией среды.
        prefix = f'base:{base.__module__}.{base.__qualname__}:'
        if base is not engine_class and origin != module:
            add(prefix + 'module', origin)
        for key, value in declared.items():
            try:
                path = origin.parent / Path(value)
            except TypeError as error:
                raise PlannerError('ENGINE_PROVENANCE_INVALID', 'Зависимость должна задавать путь файла', dependency=key) from error
            add(key if base is owner else prefix + key, path)
    return {"files": {key: content_hash(path) for key, path in sorted(paths.items())},
            "packages": {name: metadata.version(name) for name in sorted(packages)}}


def engine_spec(engine_class, kind: str, plugin_id: str, *, scenarios=None, **capabilities) -> EngineSpec:
    """Зафиксировать код и версии; композиция может явно передать scenario IDs."""
    scenarios = getattr(engine_class, "SCENARIOS", ()) if scenarios is None else scenarios
    if not scenarios:
        raise PlannerError("ENGINE_SCENARIOS_REQUIRED", "Плагин должен явно объявить SCENARIOS")
    return EngineSpec(name=plugin_id, kind=kind, plugin_id=plugin_id,
                      plugin_version=getattr(engine_class, "PLUGIN_VERSION", "0.1.0"),
                      implementation_digest=digest(implementation_manifest(engine_class)),
                      scenarios=list(scenarios),
                      capabilities={"deterministic_if_seeded": True, **capabilities})


class EngineRegistry:
    """Выбор по kind/id с проверкой версии, а не динамический импорт кода проекта."""

    def __init__(self, *, plugins=None, context=None):
        from planner.ports.execution_context import EngineContext
        self.engines = {}
        self.plugins = plugins
        self.context = context or EngineContext()
        if self.context.registry is not None:
            raise PlannerError('ENGINE_CONTEXT_BOUND', 'Контекст уже принадлежит реестру')
        self.context.registry = self
        self.factories = {}
        self._factory_instances = {}

    def register_factory(self, factory, *, _instance=None):
        """Construct one instance with this registry's project/run context."""
        from planner.ports.execution_context import EngineFactory
        if not isinstance(factory, EngineFactory):
            raise PlannerError('ENGINE_FACTORY_INVALID', 'Нужна декларация EngineFactory')
        key = (factory.kind, factory.plugin_id)
        if key in self.engines:
            raise PlannerError('ENGINE_DUPLICATE', 'Движок уже зарегистрирован')
        instance = factory.construct(self.context) if _instance is None else _instance
        if _instance is not None:
            from planner.ports.execution_context import claim_engine
            if (instance.spec.kind, instance.spec.plugin_id) != key:
                raise PlannerError('ENGINE_FACTORY_RESULT_INVALID', 'Фабрика и экземпляр имеют разные ID')
            claim_engine(instance, self.context)
        try:
            self.register(instance)
        except BaseException:
            closer = getattr(instance, 'close', None)
            if callable(closer):
                closer()
            raise
        self.factories[key] = factory
        self._factory_instances[key] = instance

    def for_context(self, context):
        """Factory declarations may be reused; mutable engine instances may not."""
        from planner.ports.execution_context import copy_engine
        bound = EngineRegistry(plugins=self.application_plugins(), context=context)
        memo = {id(self): bound, id(self.context): context}
        try:
            for key, engine in self.engines.items():
                factory = self.factories.get(key)
                if factory is not None and self._factory_instances.get(key) is engine:
                    bound.register_factory(factory)
                else:
                    bound.register(copy_engine(engine, memo))
        except BaseException:
            context.close()
            raise
        return bound

    def close(self):
        """Release only the instances owned by this scoped registry."""
        closed, errors = set(), []
        instances = tuple(self.engines.values())
        self.engines.clear()
        self._factory_instances.clear()
        for engine in instances:
            if id(engine) not in closed:
                closer = getattr(engine, 'close', None)
                if callable(closer):
                    try:
                        closer()
                    except Exception as error:  # noqa: BLE001 - release every installed provider before reporting cleanup failures
                        errors.append(error)
                closed.add(id(engine))
        if errors:
            raise ExceptionGroup('Не удалось закрыть движки запуска', errors)

    def application_plugins(self):
        """None выбирает установленные плагины; () оставляет только общее ядро."""
        from planner.runtime.extensions import installed_plugins, validate_plugins
        if self.plugins is None:
            self.plugins = installed_plugins()
            return self.plugins
        if _plugin_scope.get() is self.plugins:
            return self.plugins
        return validate_plugins(self.plugins)

    @contextmanager
    def plugin_snapshot(self):
        """Share a validated tuple only while building one registry or catalogue."""
        plugins = self.application_plugins()
        token = _plugin_scope.set(plugins)
        try:
            yield plugins
        finally:
            _plugin_scope.reset(token)

    def task(self, name):
        """Найти доверенный шаг сценария, одинаково для CLI, worker и GUI."""
        for plugin in self.application_plugins():
            for task in plugin.tasks:
                if task.TASK == name:
                    return task
        raise PlannerError('TASK_UNAVAILABLE', 'Шаг сценария не установлен', task=name)

    def describe_tasks(self):
        """Compatibility view of the common operation descriptors, with no second schema source."""
        result = {}
        for plugin in self.application_plugins():
            for task in plugin.tasks:
                descriptor = task.operation_descriptor(plugin.name, plugin.version)
                result[task.TASK] = {**descriptor.describe(), 'description': descriptor.description,
                    'read_only': descriptor.side_effect_class == 'read',
                    'input_formats': {name.lower(): formats for name, formats in descriptor.input_format_variants.items()},
                    'inputs': [kind.__name__.lower() for kind in descriptor.input_types]}
        return result

    def example_templates(self):
        """Имена предоставляют установленные модели; ядро не перечисляет приборы."""
        return {key: value for plugin in self.application_plugins() for key, value in plugin.examples.items()}

    def default_example(self):
        templates = self.example_templates()
        return next((key for key, value in templates.items() if value.default), None)

    def describe_examples(self):
        return {key: {"title": value.title, "instruction": value.instruction}
                for key, value in self.example_templates().items()}

    def describe_input_forms(self):
        """Поля нового входа и неполный черновик, без синтетических данных."""
        from planner.runtime.input_forms import describe_forms
        return describe_forms(self.application_plugins())

    def describe_system_inputs(self):
        """Типы подготовленных входов, для которых можно выбрать физические объекты."""
        from planner.runtime.system_inputs import adapters
        return {name: {'input_type': item.input_type.__name__, 'scenarios': list(item.scenarios),
                      'formats': list(item.formats), 'prepare_program': item.prepare is not None}
                for name, item in adapters(self.application_plugins()).items()}

    def scenario_labels(self):
        result = {name: name for engine in self.engines.values() for name in engine.spec.scenarios}
        for plugin in self.application_plugins():
            result.update(plugin.scenario_labels)
        return result

    def make_example(self, name=None, *, seed=42, options=None):
        """Конфигурация создаётся выбранной фабрикой, без исполнения плана."""
        name = self.default_example() if name is None else name
        template = self.example_templates().get(name)
        if template is None:
            raise PlannerError("SCENARIO_UNAVAILABLE", "Выберите установленный пример", example=name)
        if type(seed) is not int or options is not None and not isinstance(options, dict):
            raise PlannerError("SCENARIO_INPUT", "Нужны целый seed и словарь options")
        return template.factory(seed=seed, **(options or {}))

    def operation_defaults(self):
        """Декларации установленных расширений, с явным отказом при конфликте имён."""
        from copy import deepcopy
        result = {}
        for plugin in self.application_plugins():
            if plugin.operation_defaults is None:
                continue
            for key, value in plugin.operation_defaults().items():
                if key in result:
                    raise PlannerError("PLUGIN_DEFAULT_DUPLICATE", "Повтор параметров операции", operation=key)
                result[key] = deepcopy(value)
        return result

    def bind_run_control(self, control):
        """Привязать управление всем поддерживающим его движкам без выбора прибора."""
        for engine in self.engines.values():
            binder = getattr(engine, "bind_run_control", None)
            if callable(binder):
                binder(control)

    def register(self, engine):
        """Регистрация производится только application startup из installed packages."""
        key = (engine.spec.kind, engine.spec.plugin_id)
        if key in self.engines:
            raise PlannerError("ENGINE_DUPLICATE", "Движок уже зарегистрирован")
        if engine.spec.contract_version != "1.0":
            raise PlannerError("SCHEMA_VERSION_UNSUPPORTED", "Неподдерживаемый контракт движка")
        if not engine.spec.scenarios:
            raise PlannerError("ENGINE_SCENARIOS_REQUIRED", "Плагин не объявил поддерживаемые сценарии")
        if engine.spec.kind == 'outer':
            from planner.runtime.optimization import optimizer_contract
            optimizer_contract(engine)
        if engine.spec.kind == 'training':
            for name, args in (('train', (None, None)), ('propose', (None, None, None))):
                method = getattr(engine, name, None)
                try:
                    inspect.signature(method).bind(*args)
                except (TypeError, ValueError) as error:
                    raise PlannerError('TRAINING_CONTRACT_INVALID', 'Неверный метод внешнего обучения', method=name) from error
        if engine.spec.kind == 'scheduler':
            from planner.runtime.scheduling import scheduler_contract
            scheduler_contract(engine)
        if engine.spec.kind in {'observation', 'science'}:
            from planner.runtime.science import science_contract
            science_contract(engine)
        binder = getattr(engine, 'bind_run_control', None)
        if callable(binder):
            from planner.ports.run_control import RunControl
            binder(RunControl(check=self.context.check, cancelled=self.context.cancelled,
                              progress=self.context.report_progress))
        self.engines[key] = engine

    def get(self, kind: str, plugin_id: str):
        """Отсутствующая capability не подменяется незаявленным fallback."""
        self.context.ensure_open()
        try:
            return self.engines[kind, plugin_id]
        except KeyError as error:
            unavailable = {plugin.name: plugin.availability for plugin in self.application_plugins()
                           if plugin.availability.get('status') != 'available'}
            raise PlannerError("ENGINE_UNAVAILABLE", "Движок не установлен", kind=kind,
                               plugin_id=plugin_id, unavailable_providers=unavailable) from error

    def describe(self) -> list[dict]:
        """Сериализуемый каталог для UI и engine-lock.json."""
        return [engine.spec.to_dict() for engine in self.engines.values()]

    def provenance(self, *, include_project_inputs=True) -> list[dict]:
        """Состав registry, config и содержимое файлов на момент начала вычисления."""
        result = []
        for key, engine in sorted(self.engines.items()):
            item = {"spec": engine.spec.to_dict(), "implementation": implementation_manifest(type(engine))}
            factory = self.factories.get(key)
            if factory is not None and self._factory_instances.get(key) is engine:
                item['factory'] = factory.provenance()
            if hasattr(engine, "provenance_inputs"):
                callback = engine.provenance_inputs if include_project_inputs else getattr(
                    engine, 'runtime_provenance_inputs', engine.provenance_inputs)
                item["inputs"] = callback()
            result.append(item)
        return result

    def resolve(self, kind, scenario):
        """Сценарный профиль не может применить антенный twin или EOP inference к КА."""
        engine = self.get(kind, getattr(scenario.profile, kind))
        if scenario.scenario not in engine.spec.scenarios:
            raise PlannerError("ENGINE_SCENARIO_MISMATCH", "Движок не поддерживает выбранный сценарий",
                               kind=kind, plugin_id=engine.spec.plugin_id, scenario=scenario.scenario,
                               supported=engine.spec.scenarios)
        return engine


def default_registry(*, artifact_store=None, project_id=None, plugins=None, context=None):
    """Собрать явно выбранные установленные расширения без знания их сценариев."""
    from planner.ports.execution_context import EngineContext
    context = context or EngineContext(artifact_store=artifact_store, project_id=project_id)
    registry = EngineRegistry(plugins=plugins, context=context)
    try:
        with registry.plugin_snapshot() as providers:
            for plugin in providers:
                for factory in plugin.engine_factories:
                    registry.register_factory(factory)
                if plugin.register_engines is not None:
                    plugin.register_engines(registry, artifact_store=context.artifact_store, project_id=context.project_id)
    except BaseException:
        context.close()
        raise
    return registry
