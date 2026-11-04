"""Композиция штатных плагинов APS; сценарные зависимости принадлежат этому пакету.

Ядро приложения не знает классов SOAP, антенн, L4 или learned engines.
Независимый пакет прибора подключает собственный ApplicationPlugin.
"""


def decision_handlers():
    """Предметные переменные L1; новый прибор передаёт собственный набор codec."""
    from mission_planner.plugins.outer.antenna_decisions import AntennaChoice
    from mission_planner.plugins.outer.spacecraft_decisions import SpacecraftRoll
    from mission_planner.plugins.outer.svlbi_decisions import SvlbiBatchTiming
    return {'source_choice': AntennaChoice(), 'station_subset_choice': AntennaChoice(), 'roll': SpacecraftRoll(),
            'svlbi_scan_duration': SvlbiBatchTiming(), 'svlbi_gap_duration': SvlbiBatchTiming()}


def register_engines(registry, *, artifact_store=None, project_id=None):
    """Установленные реализации, доступные стандартному профилю без dynamic imports."""
    from mission_planner.plugins.outer.nsga import OuterOptimizer
    from mission_planner.plugins.scheduler.gds_adapter import GdsScheduler
    from mission_planner.plugins.scheduler.svlbi_windows import SvlbiWindowScheduler
    from mission_planner.plugins.scheduler.antenna_windows import AntennaWindowScheduler
    from mission_planner.plugins.science.antennaarray import EopObservationEngine, FisherScienceEngine
    from mission_planner.plugins.science.spacecraft import SingleDishObservationEngine, SingleDishScienceEngine
    from mission_planner.plugins.science.radiometer import RadiometerObservationEngine, RadiometerScienceEngine
    from mission_planner.plugins.science.delivery_metrics import DataFreshnessScienceEngine
    from mission_planner.plugins.science.solar_events import SolarEventScienceEngine
    from mission_planner.plugins.science.solar_observation import SolarObservationEngine
    from mission_planner.plugins.science.packet_observation import PacketDeliveryObservationEngine
    from mission_planner.plugins.science.spacecraft_mission import MissionObservationEngine, MissionScienceEngine
    from mission_planner.plugins.science.svlbi import VisibilityObservationEngine, VisibilityScienceEngine
    from mission_planner.plugins.science.svlbi_geometry import GeometryObservationEngine, GeometryScienceEngine
    from mission_planner.plugins.twin.antennaarray import AntennaTwin
    from mission_planner.plugins.twin.soap_twin import SoapTwin
    spacecraft_twin = SoapTwin(artifact_store=artifact_store, project_id=project_id)
    for engine in (GdsScheduler(spacecraft_twin=spacecraft_twin), SvlbiWindowScheduler(spacecraft_twin), AntennaWindowScheduler(), AntennaTwin(), spacecraft_twin, EopObservationEngine(), FisherScienceEngine(),
                   VisibilityObservationEngine(), VisibilityScienceEngine(), GeometryObservationEngine(), GeometryScienceEngine(), SingleDishObservationEngine(),
                   SingleDishScienceEngine(), RadiometerObservationEngine(), RadiometerScienceEngine(), PacketDeliveryObservationEngine(), DataFreshnessScienceEngine(), SolarObservationEngine(), SolarEventScienceEngine(), MissionObservationEngine(registry), MissionScienceEngine(registry), OuterOptimizer()):
        registry.register(engine)


def bind_project_artifacts(registry, store, project_id):
    """Привязать копии встроенных SOAP/L2 к текущему проекту, сохранив чужой registry.

    Пользовательские реализации не меняются; их доступ к артефактам задаёт
    автор плагина. Shared native simulator допустим, store/project context — нет.
    """
    from copy import copy
    from mission_planner.plugins.twin.soap_twin import SoapTwin
    from mission_planner.plugins.scheduler.gds_adapter import GdsScheduler
    from mission_planner.plugins.scheduler.svlbi_windows import SvlbiWindowScheduler

    twins = {}
    def bind_twin(twin):
        if type(twin) is not SoapTwin:
            return twin
        if id(twin) not in twins:
            bound = copy(twin)
            bound.artifact_store, bound.project_id = store, project_id
            if bound._owns_simulator:
                bound._simulator = None
            twins[id(twin)] = bound
        return twins[id(twin)]
    for key, engine in list(registry.engines.items()):
        if type(engine) is SoapTwin:
            registry.engines[key] = bind_twin(engine)
        elif type(engine) is GdsScheduler:
            bound = copy(engine)
            bound.spacecraft_twin = bind_twin(engine.spacecraft_twin)
            registry.engines[key] = bound
        elif type(engine) is SvlbiWindowScheduler:
            bound = copy(engine)
            bound.twin = bind_twin(engine.twin)
            bound.local = copy(engine.local)
            bound.local.spacecraft_twin = bound.twin
            registry.engines[key] = bound


def configure_planner(planner):
    """Контекст проекта для штатных композитных и обученных движков."""
    bind_project_artifacts(planner.registry, planner.artifact_store, planner.project.name)
    from mission_planner.plugins.science.spacecraft_mission import MissionObservationEngine, MissionScienceEngine
    for engine_class in (MissionObservationEngine, MissionScienceEngine):
        engine = engine_class(planner.registry)
        key = (engine.spec.kind, engine.spec.plugin_id)
        if type(planner.registry.engines.get(key)) is engine_class:
            planner.registry.engines[key] = engine
    from mission_planner.plugins.scheduler.learned import LearnedScheduler
    from mission_planner.plugins.outer.learned import LearnedOuterOptimizer
    for engine in (LearnedScheduler(planner), LearnedOuterOptimizer(planner)):
        key = (engine.spec.kind, engine.spec.plugin_id)
        existing = planner.registry.engines.get(key)
        if existing is None:
            planner.registry.register(engine)
        elif type(existing) is type(engine):
            # Встроенный learned engine содержит ссылку на конкретный project.
            # Переданный registry не мутируется и не привязывает второй project к первому.
            planner.registry.engines[key] = engine
    from copy import copy
    from mission_planner.app.provenance import software_manifest
    from mission_planner.plugins.outer.nsga import OuterOptimizer
    for key, engine in list(planner.registry.engines.items()):
        if type(engine) is OuterOptimizer:
            # Closure читает окончательный registry, включая замены перед запуском.
            bound = copy(engine)
            bound.version_provider = lambda: software_manifest(planner=planner)
            planner.registry.engines[key] = bound


def application_plugin():
    """Штатная поставка: классы сценарных операций зарегистрированы внутри плагина."""
    from mission_planner.plugins.scheduler.planning_metrics import schedule_metrics
    from mission_planner.app.extensions import ApplicationPlugin, AssessmentMode
    from mission_planner.scenarios.antenna_report_task import AntennaReport, AntennaQuality
    from mission_planner.scenarios.svlbi_report_task import SvlbiReport
    from mission_planner.scenarios.spacecraft_report_task import SpacecraftReport
    from mission_planner.scenarios.failure_comparison import FailureComparison
    from mission_planner.scenarios.antenna_tasks import TASKS as ANTENNA
    from mission_planner.scenarios.spacecraft_tasks import TASKS as SPACECRAFT
    from mission_planner.scenarios.spacecraft_catalogue import GenerateScienceCatalogue, ExportScienceCatalogue, CreateCatalogueIntent
    from mission_planner.scenarios.spacecraft_observations import SpacecraftObservations
    from mission_planner.scenarios.mission_tasks import TASKS as MISSION
    from mission_planner.scenarios.calibration_tasks import TASKS as CALIBRATION
    from mission_planner.scenarios.orbit_tasks import TASKS as ORBIT
    from mission_planner.scenarios.parameter_passports import TASKS as PARAMETER_PASSPORTS
    from mission_planner.scenarios.transition_tasks import TASKS as TRANSITION_TASKS
    from mission_planner.plugins.twin.ledger_task import EvaluateResourceLedger
    from mission_planner.plugins.experiment_tasks import TASKS as EXPERIMENT_TASKS
    from mission_planner.plugins.experiment_execution import TASKS as EXPERIMENT_EXECUTION
    from mission_planner.plugins.intent_experiment import IntentEvaluationFamily
    from mission_planner.plugins.asset_studies import TASKS as ASSET_STUDIES
    from mission_planner.plugins.science_channels import TASKS as SCIENCE_CHANNELS
    from mission_planner.plugins.receiver_collection import TASKS as RECEIVER_COLLECTION
    from mission_planner.scenarios.orbit_views import CANDIDATE_VIEW
    from mission_planner.scenarios.examples import templates, SCENARIO_LABELS
    from mission_planner.scenarios.runtime_provenance import provenance_inputs
    from mission_planner.plugins.scheduler.statistics import measure_gds
    from mission_planner.plugins.twin.antenna_recovery import validate_configuration, assess_antenna_recovery
    from mission_planner.plugins.twin.recovery import validate_configuration as validate_recovery, assess_recovery
    from mission_planner.scenarios.recovery_tasks import RecoverSchedule
    from mission_planner.plugins.training.results import TrainingResult
    from mission_planner.plugins.training.project import SaveTrainingProject
    from mission_planner.plugins.training.project_files import SaveTrainingFiles
    from mission_planner.plugins.training.input_adapters import AntennaTrainingDomain, SpacecraftTrainingDomain
    from mission_planner.scenarios.antenna_views import provide_plot
    from mission_planner.scenarios.spacecraft_link_views import provide_link_plot
    from mission_planner.scenarios.telemetry_views import provide_telemetry
    from mission_planner.scenarios.catalogue_views import provide_catalogue_plot
    from mission_planner.scenarios.svlbi_views import provide_visibility_plot
    from mission_planner.scenarios.web_views import extensions
    from mission_planner.physics.antenna_network import attach_network_availability
    from mission_planner.plugins.scheduler.antenna_routines import AntennaScanRoutine
    from mission_planner.plugins.scheduler.spacecraft_routines import SoapActionRoutine
    from mission_planner.plugins.twin.soap_adapter.payload import CONFIGURATION_FILES, CONFIGURATION_FILE_KEYS
    return ApplicationPlugin(name='aps.builtin', register_engines=register_engines,
        planning_metric_providers=(schedule_metrics,),
        configuration_files=CONFIGURATION_FILES, configuration_file_keys=CONFIGURATION_FILE_KEYS,
        training_domains={'antennaarray': AntennaTrainingDomain(), 'spacecraft': SpacecraftTrainingDomain(), 'svlbi': SpacecraftTrainingDomain()},
        examples=templates(), scenario_labels=SCENARIO_LABELS,
        web_extensions=extensions(),
        assessment_annotations=(attach_network_availability,),
        routine_compilers=(AntennaScanRoutine, SoapActionRoutine), configuration_entries=configuration_entries, operation_defaults=operation_defaults,
        configure_planner=configure_planner, provenance_inputs=provenance_inputs, data_views={"orbit-windows-1.0": CANDIDATE_VIEW},
        tasks=(*ANTENNA, AntennaReport, AntennaQuality, SvlbiReport, SpacecraftReport, FailureComparison, *SPACECRAFT, GenerateScienceCatalogue, ExportScienceCatalogue, CreateCatalogueIntent, SpacecraftObservations, *MISSION, *CALIBRATION, *ORBIT, *PARAMETER_PASSPORTS, *TRANSITION_TASKS, EvaluateResourceLedger, *EXPERIMENT_TASKS, *EXPERIMENT_EXECUTION, *ASSET_STUDIES, *SCIENCE_CHANNELS, *RECEIVER_COLLECTION, RecoverSchedule, TrainingResult, SaveTrainingProject, SaveTrainingFiles),
        experiment_families={'intent_evaluation': IntentEvaluationFamily()},
        measurement_scopes={'gds': lambda: measure_gds('instrumented_GDS_calls_inside_evaluate')},
        assessment_modes={'antenna_recovery': AssessmentMode(validate_configuration, assess_antenna_recovery),
                          'recovery': AssessmentMode(validate_recovery, assess_recovery)},
        plot_providers=(provide_plot, provide_catalogue_plot, provide_visibility_plot, provide_link_plot), telemetry_providers=(provide_telemetry,))


def configuration_entries():
    """Описания сценарных аргументов относятся к шагам, а не к новым MSB операциям."""
    from copy import deepcopy
    from mission_planner.scenarios.configuration_help import _entries
    tasks = {task.TASK for task in application_plugin().tasks}
    entries = deepcopy(_entries())
    for row in entries:
        if row['owner'].startswith('operation:') and row['owner'][10:] in tasks:
            row['owner'] = 'task:' + row['owner'][10:]
    return entries


def operation_defaults():
    """Штатный малый пример обучения; пользовательский сценарий выбирает свои параметры."""
    from mission_planner.scenarios.training import smoke_training_configuration
    return {"train": {"configuration": smoke_training_configuration()}}
