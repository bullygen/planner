"""Описания расширений APS без поиска и загрузки установленных движков."""

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path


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
