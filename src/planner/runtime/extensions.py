"""Контракт установленных расширений приложения, без знания сценариев.

Только доверенный Python пакет объявляет шаги сценария, движки и представления.
JSON проекта выбирает зарегистрированные имена, но никогда не импортирует код.
Новый прибор поставляется через entry point ``planner.plugins``.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from importlib.metadata import entry_points
from pathlib import Path

from planner.errors import PlannerError


@dataclass(frozen=True)
class ApplicationPlugin:
    """Дополнения к общей MSB поверхности; пустые поля ничего не подключают."""

    name: str
    register_engines: Callable | None = None
    tasks: tuple = ()
    routine_compilers: tuple = ()
    configuration_entries: Callable | None = None
    operation_defaults: Callable | None = None
    configure_planner: Callable | None = None
    provenance_inputs: Callable | None = None
    measurement_scopes: dict = field(default_factory=dict)
    assessment_modes: dict = field(default_factory=dict)
    assessment_validators: tuple = ()
    assessment_annotations: tuple = ()
    plot_providers: tuple = ()
    telemetry_providers: tuple = ()
    training_domains: dict = field(default_factory=dict)
    """Учебные адаптеры по ID сценария; интерфейс принадлежит training-плагину."""
    data_views: dict = field(default_factory=dict)
    examples: dict = field(default_factory=dict)
    scenario_labels: dict = field(default_factory=dict)
    web_extensions: tuple = ()
    configuration_files: tuple[str, ...] = ()
    """Разрешённые имена установленных входных файлов; не пути сервера и не загрузчики."""
    configuration_file_keys: tuple[str, ...] = ()
    """Предметные JSON-ключи файлов, дополняющие общие path/filename/*_path/*_file."""
    experiment_families: dict = field(default_factory=dict)
    """Trusted case executors; protocol/family interfaces belong to the research plugin."""
    planning_metric_providers: tuple = ()
    """Функции читают расписание и возвращают для каждой метрики значение и единицу без запуска L3 и L4."""
    evaluation_inputs: Callable | None = None
    """Identify external inputs declared by an intent without executing the model."""
    input_forms: dict = field(default_factory=dict)
    """Формы создания собственных входов; не фабрики заполненных примеров."""
    system_inputs: tuple = ()
    """Описатели объектов подготовленных входов для общего состава эксперимента."""
    version: str = '0.1.0'
    requires_core: str = '>=0.1,<0.2'
    """Supported asc-mission-planner versions, checked before engine construction."""
    operations: tuple = ()
    """Pairs (Super class, OperationDescriptor); new verbs belong to the provider namespace."""
    engine_factories: tuple = ()
    """Trusted constructors receiving the current project/run EngineContext."""
    availability: dict = field(default_factory=lambda: {'status': 'available'})
    """Installed provider readiness; disabled builtins do not pretend to expose engines."""

    def __call__(self):
        """Объявление можно передать напрямую или использовать как обычную фабрику."""
        return self


@dataclass(frozen=True)
class WebExtension:
    """Статические файлы доверенного пакета и точки встраивания интерфейса.

    Файлы выбирает установленный Python плагин. JSON проекта не задаёт пути,
    HTML или JavaScript. Сервер публикует только перечисленные assets.
    """

    name: str
    assets: dict[str, Path]
    module: str
    fragments: dict[str, str] = field(default_factory=dict)


def web_descriptors(plugins):
    """Публичный каталог без путей файловой системы сервера."""
    return [{"name": view.name, "module": f"/api/extensions/{view.name}/{view.module}",
             "fragments": {slot: f"/api/extensions/{view.name}/{asset}" for slot, asset in view.fragments.items()}}
            for plugin in plugins for view in plugin.web_extensions]


@dataclass(frozen=True)
class AssessmentMode:
    """Особый протокол оценки; статистический смысл определяет плагин."""

    validate: Callable
    run: Callable


@dataclass(frozen=True)
class PlotView:
    """Рендерер и выбор нужного payload до его загрузки в память."""

    draw: Callable
    subject: Callable
    projection: str | None = None


@dataclass(frozen=True)
class SystemInputAdapter:
    """Одна функция описывает реальные объекты входа без исполнения его моделей."""

    name: str
    input_type: type
    describe: Callable
    scenarios: tuple[str, ...] = ()
    formats: tuple[str, ...] = ()
    prepare: Callable | None = None
    """Необязательная prepare(input, context): новая программа для существующих L1–L4."""


@dataclass(frozen=True)
class ExampleTemplate:
    """Установленная фабрика примера; содержимое и инструкция принадлежат модели."""

    title: str
    factory: Callable
    instruction: str
    default: bool = False


@dataclass(frozen=True)
class TelemetryView:
    """Формат сохранённых отсчётов: описания, время величины и независимые каналы."""

    describe: Callable
    group: Callable
    augment_schedule_rows: Callable | None = None
    excluded_fields: tuple = ("time_s", "start_s", "end_s")
    preferred_fields: tuple = ()
    project_rows: Callable | None = None


def telemetry_view(scenario, plugins=None):
    """Ровно один владелец физического формата; неизвестный формат остаётся без единиц."""
    plugins = installed_plugins() if plugins is None else plugins
    views = [view for plugin in plugins for provider in plugin.telemetry_providers
             if (view := provider(scenario)) is not None]
    if len(views) > 1:
        raise PlannerError("PLUGIN_VIEW_DUPLICATE", "Повторное представление телеметрии")
    return views[0] if views else None


def assessment_mode(registry, configuration):
    """Разрешить заявленный режим без ветвления ядра по физической предметной области."""
    name = configuration.get('mode')
    matches = [p.assessment_modes[name] for p in registry.application_plugins() if name in p.assessment_modes]
    if len(matches) > 1:
        raise PlannerError('PLUGIN_MODE_DUPLICATE', 'Повторный режим оценки', mode=name)
    return matches[0] if matches else None


def plot_view(entity, kind, plugins=None):
    """Выбрать максимум одного владельца представления, без неявного приоритета."""
    plugins = installed_plugins() if plugins is None else plugins
    matches = [view for plugin in plugins for provider in plugin.plot_providers
               if (view := provider(entity, kind)) is not None]
    if len(matches) > 1:
        raise PlannerError('PLUGIN_VIEW_DUPLICATE', 'Повторное представление', kind=kind)
    return matches[0] if matches else None


def installed_plugins():
    """Read both entry-point generations; reject conflicting provider identities."""
    from planner import __version__
    from planner.runtime.dependencies import builtin_availability
    readiness = builtin_availability()
    if readiness['status'] == 'available':
        from planner.plugins.builtin import application_plugin
        providers = [application_plugin()]
    else:
        providers = [ApplicationPlugin(name='aps.builtin', version=__version__, availability=readiness)]
    seen = {'aps.builtin': (providers[0].version, 'builtin')}
    for group in ('planner.plugins', 'mission_planner.plugins'):
        for point in sorted(entry_points(group=group), key=lambda item: (item.name, item.value)):
            provider = point.load()
            provider = provider if isinstance(provider, ApplicationPlugin) else provider()
            if not isinstance(provider, ApplicationPlugin):
                raise PlannerError('PLUGIN_INVALID', 'Entry point должен возвращать ApplicationPlugin')
            identity = (provider.version, point.value)
            if provider.name in seen:
                if seen[provider.name] != identity:
                    raise PlannerError('PLUGIN_PROVIDER_CONFLICT', 'Противоречивые объявления одного провайдера',
                                       provider=provider.name)
                continue
            providers.append(provider)
            seen[provider.name] = identity
    return validate_plugins(tuple(providers))


def planning_metric_values(schedule, plugins=None):
    """Собрать объявленные метрики доверенных плагинов без выбора предметного кода."""
    values = {}
    for plugin in installed_plugins() if plugins is None else plugins:
        for provider in plugin.planning_metric_providers:
            supplied = provider(schedule)
            if not isinstance(supplied, dict):
                raise PlannerError('PLANNING_METRICS_INVALID', 'Провайдер должен вернуть словарь метрик')
            for key, measurement in supplied.items():
                if (not isinstance(key, str) or not key or key in values or
                        not isinstance(measurement, (tuple, list)) or len(measurement) != 2):
                    raise PlannerError('PLANNING_METRICS_INVALID', 'Нужны уникальные метрики с value/unit', metric=key)
                values[key] = measurement
    return values


def validate_plugins(plugins):
    """Ошибки состава обнаруживаются до регистрации операций и запуска движков."""
    result = tuple(plugins)
    from planner.runtime.input_forms import forms
    if all(isinstance(plugin, ApplicationPlugin) for plugin in result):
        forms(result)
        from planner.runtime.system_inputs import adapters
        adapters(result)
    names = set()
    operations = set()
    formats = set()
    examples = set()
    default_example = None
    web_names = set()
    training_domains = set()
    experiment_families = set()
    for plugin in result:
        if not isinstance(plugin, ApplicationPlugin) or not plugin.name or plugin.name in names:
            raise PlannerError('PLUGIN_INVALID', 'Нужно расширение с уникальным непустым именем')
        names.add(plugin.name)
        from packaging.specifiers import InvalidSpecifier, SpecifierSet

        from planner import __version__
        try:
            if not isinstance(plugin.requires_core, str) or not plugin.requires_core.strip():
                raise InvalidSpecifier('Empty core requirement')
            compatible = SpecifierSet(plugin.requires_core).contains(__version__)
        except InvalidSpecifier as error:
            raise PlannerError('PLUGIN_MANIFEST_INVALID', 'Нужен диапазон совместимых версий ядра') from error
        if not compatible:
            raise PlannerError('PLUGIN_CORE_VERSION_UNSUPPORTED', 'Провайдер не поддерживает эту версию ядра',
                               provider=plugin.name, requires_core=plugin.requires_core, current=__version__)
        from planner.ports.execution_context import EngineFactory
        if not isinstance(plugin.engine_factories, tuple) or any(not isinstance(factory, EngineFactory) for factory in plugin.engine_factories):
            raise PlannerError('PLUGIN_INVALID', 'Нужен кортеж EngineFactory')
        from msb_arch import Super

        from planner.ports.operation import OperationDescriptor
        if not isinstance(plugin.version, str) or not plugin.version or not isinstance(plugin.operations, tuple):
            raise PlannerError('PLUGIN_INVALID', 'Нужны версия провайдера и кортеж операций')
        for binding in plugin.operations:
            if (not isinstance(binding, tuple) or len(binding) != 2
                    or not isinstance(binding[0], type) or not issubclass(binding[0], Super)
                    or not isinstance(binding[1], OperationDescriptor)
                    or binding[1].task is not None or binding[0].OPERATION != binding[1].operation
                    or (binding[1].provider_id, binding[1].provider_version) != (plugin.name, plugin.version)):
                raise PlannerError('PLUGIN_OPERATION_INVALID', 'Нужны согласованные Super и контракт своего провайдера')
        if plugin.evaluation_inputs is not None and not callable(plugin.evaluation_inputs):
            raise PlannerError('PLUGIN_INVALID', 'Нужен callable провайдер входов оценки')
        if (not isinstance(plugin.planning_metric_providers, tuple) or
                any(not callable(provider) for provider in plugin.planning_metric_providers)):
            raise PlannerError('PLUGIN_INVALID', 'Нужен кортеж провайдеров метрик расписания')
        if not isinstance(plugin.experiment_families, dict):
            raise PlannerError('PLUGIN_EXPERIMENT_INVALID', 'Нужен словарь исполнителей эксперимента')
        for name, family in plugin.experiment_families.items():
            if (not isinstance(name, str) or not name or name in experiment_families
                    or not callable(getattr(family, 'run_case', None))
                    or not callable(getattr(family, 'validate', None))
                    or getattr(family, 'execution_kind', None) not in ('worker', 'trainer')):
                raise PlannerError('PLUGIN_EXPERIMENT_INVALID', 'Нужен уникальный доверенный исполнитель семейства')
            experiment_families.add(name)
        for values in (plugin.configuration_files, plugin.configuration_file_keys):
            if (not isinstance(values, tuple) or any(not isinstance(value, str)
                    or not re.fullmatch(r'[\w.-]+', value) or value in {'.', '..'} for value in values)
                    or len(values) != len(set(values))):
                raise PlannerError('PLUGIN_INPUT_FILES_INVALID', 'Нужны кортежи уникальных имён входных файлов и ключей без путей')
        if not isinstance(plugin.training_domains, dict):
            raise PlannerError('PLUGIN_TRAINING_INVALID', 'Нужен словарь учебных адаптеров')
        for scenario in plugin.training_domains:
            if not isinstance(scenario, str) or not scenario or scenario in training_domains:
                raise PlannerError('PLUGIN_TRAINING_INVALID', 'Нужен единственный учебный адаптер сценария', scenario=scenario)
            training_domains.add(scenario)
        for view in plugin.web_extensions:
            valid_name = lambda value: isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_.-]+", value) and value not in {".", ".."}
            if (not isinstance(view, WebExtension) or not valid_name(view.name) or view.name in web_names
                    or view.module not in view.assets or not view.module.endswith(".js")
                    or any(not valid_name(key) or Path(path).suffix not in {".js", ".html", ".css"}
                           or not Path(path).is_file() for key, path in view.assets.items())
                    or any(not valid_name(slot) or asset not in view.assets or not asset.endswith(".html")
                           for slot, asset in view.fragments.items())):
                raise PlannerError("PLUGIN_WEB_INVALID", "Неверное объявление файлов интерфейса")
            web_names.add(view.name)
        for key, template in plugin.examples.items():
            if key in examples or not isinstance(template, ExampleTemplate):
                raise PlannerError("PLUGIN_EXAMPLE_INVALID", "Нужны уникальное имя и ExampleTemplate", example=key)
            examples.add(key)
            if template.default:
                if default_example is not None:
                    raise PlannerError("PLUGIN_EXAMPLE_INVALID", "Объявлено несколько примеров по умолчанию")
                default_example = key
        for format_id in plugin.data_views:
            if format_id in formats:
                raise PlannerError("PLUGIN_VIEW_DUPLICATE", "Повторный формат представления", format_id=format_id)
            formats.add(format_id)
        for operation in plugin.tasks:
            from planner.ports.tasks import ScenarioTask
            if (not isinstance(operation, type) or not issubclass(operation, ScenarioTask)
                    or not isinstance(operation.TASK, str) or not operation.TASK
                    or type(operation.READ_ONLY) is not bool
                    or operation.EXECUTION_KIND not in ('worker', 'trainer')):
                raise PlannerError('PLUGIN_TASK_INVALID', 'Нужен ScenarioTask с именем, READ_ONLY и очередью worker/trainer')
            if operation.TASK in operations:
                raise PlannerError('PLUGIN_TASK_DUPLICATE', 'Повторный шаг сценария', operation=operation.TASK)
            operations.add(operation.TASK)
    return result
