"""Allowlist установленных plugins: путь из JSON никогда не импортируется."""

import inspect
from contextlib import closing, contextmanager
from contextvars import ContextVar
from copy import deepcopy

from planner.errors import PlannerError
from planner.ports.execution.context import EngineContext, EngineFactory, claim_engine, copy_engine
from planner.runtime.engines.implementation import engine_spec as engine_spec, implementation_manifest

_plugin_scope = ContextVar("planner_plugin_scope", default=None)


class EngineRegistry:
    """Выбор по kind/id с проверкой версии, а не динамический импорт кода проекта."""

    def __init__(self, *, plugins=None, context=None):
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
        if not isinstance(factory, EngineFactory):
            raise PlannerError('ENGINE_FACTORY_INVALID', 'Нужна декларация EngineFactory')
        key = (factory.kind, factory.plugin_id)
        if key in self.engines:
            raise PlannerError('ENGINE_DUPLICATE', 'Движок уже зарегистрирован')
        instance = factory.construct(self.context) if _instance is None else _instance
        if _instance is not None:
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

    def describe_tasks(self, contracts=None):
        """Show the task contracts bound to this planner, or inspect a standalone registry."""
        rows = (task.operation_descriptor(plugin.name, plugin.version).describe()
                for plugin in self.application_plugins() for task in plugin.tasks) if contracts is None else (
                    deepcopy(row) for row in contracts.values() if row['task'] is not None)
        return {row['task']: {**row, 'read_only': row['side_effect_class'] == 'read',
                'input_formats': {key.lower(): formats for key, formats in row['input_format_variants'].items()},
                'inputs': [name.lower() for name in row['input_types']]} for row in rows}

    @staticmethod
    def _examples(plugins):
        """Имена и выбор по умолчанию принадлежат установленным моделям."""
        templates = {key: value for plugin in plugins for key, value in plugin.examples.items()}
        return templates, next((key for key, value in templates.items() if value.default), None)

    def make_example(self, name=None, *, seed=42, options=None):
        """Конфигурация создаётся выбранной фабрикой, без исполнения плана."""
        templates, default = self._examples(self.application_plugins())
        name = default if name is None else name
        template = templates.get(name)
        if template is None:
            raise PlannerError("SCENARIO_UNAVAILABLE", "Выберите установленный пример", example=name)
        if type(seed) is not int or options is not None and not isinstance(options, dict):
            raise PlannerError("SCENARIO_INPUT", "Нужны целый seed и словарь options")
        return template.factory(seed=seed, **(options or {}))

    def describe_inputs(self, plugins):
        """Описать все входы по одному набору расширений, без запуска фабрик примеров."""
        from planner.runtime.catalogue.input_forms import _describe, describe_forms
        from planner.runtime.system.inputs import adapters
        # validate_plugins уже проверил декларации и уникальность имён в этом снимке.
        if plugins is _plugin_scope.get():
            descriptions = _describe(item for plugin in plugins for item in plugin.input_forms.items())
            inputs = (adapter for plugin in plugins for adapter in plugin.system_inputs)
        else:
            descriptions = describe_forms(plugins)
            inputs = adapters(plugins).values()
        examples, default = self._examples(plugins)
        labels = {name: name for engine in self.engines.values() for name in engine.spec.scenarios}
        defaults = {}
        for plugin in plugins:
            labels.update(plugin.scenario_labels)
            if plugin.operation_defaults is None:
                continue
            for key, value in plugin.operation_defaults().items():
                if key in defaults:
                    raise PlannerError("PLUGIN_DEFAULT_DUPLICATE", "Повтор параметров операции", operation=key)
                defaults[key] = deepcopy(value)
        return {
            'examples': {key: {'title': item.title, 'instruction': item.instruction} for key, item in examples.items()},
            'default_example': default,
            'input_forms': descriptions,
            'system_inputs': {item.name: {'input_type': item.input_type.__name__, 'scenarios': list(item.scenarios),
                                          'formats': list(item.formats), 'prepare_program': item.prepare is not None}
                              for item in inputs},
            'scenario_labels': labels,
            'operation_defaults': defaults,
        }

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
            from planner.runtime.engines.optimization import optimizer_contract
            optimizer_contract(engine)
        if engine.spec.kind == 'training':
            for name, args in (('train', (None, None)), ('propose', (None, None, None))):
                method = getattr(engine, name, None)
                try:
                    inspect.signature(method).bind(*args)
                except (TypeError, ValueError) as error:
                    raise PlannerError('TRAINING_CONTRACT_INVALID', 'Неверный метод внешнего обучения', method=name) from error
        if engine.spec.kind == 'scheduler':
            from planner.runtime.engines.scheduling import scheduler_contract
            scheduler_contract(engine)
        if engine.spec.kind in {'observation', 'science'}:
            from planner.runtime.engines.science import science_contract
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
            key = f'{kind}:{plugin_id}'
            package = next((p['unavailable_engines'][key] for p in unavailable.values()
                            if key in p.get('unavailable_engines', {})), None)
            message = f'Для выбранной модели установите {package}' if package else 'Движок не установлен'
            raise PlannerError("ENGINE_UNAVAILABLE", message, kind=kind,
                               plugin_id=plugin_id, unavailable_providers=unavailable) from error

    def describe(self) -> list[dict]:
        """Сериализуемый каталог для UI и engine-lock.json."""
        return [engine.spec.to_dict() for engine in self.engines.values()]

    def evaluation_inputs(self, intent):
        from planner.runtime.extensions import evaluation_input_manifest
        return evaluation_input_manifest(intent, plugins=self.plugins)

    def software_manifest(self):
        from planner.runtime.source_version import registry_manifest
        if self.context.routines is None:
            from planner.runtime.engines.routines import default_routine_registry
            self.context.routines = default_routine_registry(self.application_plugins())
        return registry_manifest(self, data_root=getattr(self.context.artifact_store, 'root', None),
                                 planner=self.context)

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


@contextmanager
def registry_scope(registry=None, **options):
    """Use a caller's registry or close the temporary run context on every exit."""
    if registry is not None:
        yield registry
    else:
        with closing(default_registry(**options).context) as context:
            yield context.registry
