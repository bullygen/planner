"""Композиция штатных плагинов APS; сценарные зависимости принадлежат этому пакету.

Ядро приложения не знает классов SOAP, антенн, L4 или learned engines.
Независимый пакет прибора подключает собственный ApplicationPlugin.
"""


def decision_handlers():
    """Предметные переменные L1; новый прибор передаёт собственный набор codec."""
    from mission_planner.plugins.outer.antenna.antenna_decisions import AntennaChoice
    from mission_planner.plugins.outer.spacecraft.spacecraft_decisions import SpacecraftRoll
    from mission_planner.plugins.outer.svlbi_decisions import SvlbiBatchTiming
    from mission_planner.plugins.outer.svlbi_order import SvlbiBatchOrder
    from mission_planner.plugins.outer.svlbi_receivers import SvlbiReceiverMode
    from mission_planner.plugins.outer.svlbi_structure import SvlbiBatchCount
    from mission_planner.plugins.outer.optimization.system_decisions import SystemParameter
    return {'source_choice': AntennaChoice(), 'station_subset_choice': AntennaChoice(), 'roll': SpacecraftRoll(),
            'svlbi_scan_duration': SvlbiBatchTiming(), 'svlbi_gap_duration': SvlbiBatchTiming(),
            'svlbi_scan_count': SvlbiBatchCount(), 'svlbi_receiver_mode': SvlbiReceiverMode(),
            'svlbi_batch_priority': SvlbiBatchOrder(), 'system_parameter': SystemParameter()}


def register_engines(registry, *, artifact_store=None, project_id=None):
    """Установленные реализации, доступные стандартному профилю без dynamic imports."""
    from mission_planner.plugins.outer.optimization.nsga import OuterOptimizer
    from mission_planner.plugins.scheduler.antenna.antenna_windows import AntennaWindowScheduler
    from mission_planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler
    from mission_planner.plugins.scheduler.optimization.system_scheduler import SystemScheduler
    from mission_planner.plugins.scheduler.svlbi_windows import SvlbiWindowScheduler
    from mission_planner.plugins.science.astrometry.antennaarray import (
        EopObservationEngine,
        FisherScienceEngine,
    )
    from mission_planner.plugins.science.data_transport.delivery_metrics import DataFreshnessScienceEngine
    from mission_planner.plugins.science.spacecraft.packet_observation import PacketDeliveryObservationEngine
    from mission_planner.plugins.science.spacecraft.radiometer import (
        RadiometerObservationEngine,
        RadiometerScienceEngine,
    )
    from mission_planner.plugins.science.spacecraft.solar_events import SolarEventScienceEngine
    from mission_planner.plugins.science.spacecraft.solar_observation import SolarObservationEngine
    from mission_planner.plugins.science.spacecraft.spacecraft import (
        SingleDishObservationEngine,
        SingleDishScienceEngine,
    )
    from mission_planner.plugins.science.spacecraft.spacecraft_mission import (
        MissionObservationEngine,
        MissionScienceEngine,
    )
    from mission_planner.plugins.science.svlbi import VisibilityObservationEngine, VisibilityScienceEngine
    from mission_planner.plugins.science.svlbi_geometry import (
        GeometryObservationEngine,
        GeometryScienceEngine,
    )
    from mission_planner.plugins.twin.antenna.antennaarray import AntennaTwin
    from mission_planner.plugins.twin.spacecraft.soap_twin import SoapTwin
    from mission_planner.plugins.twin.system import SystemTwin
    from mission_planner.plugins.science.workflow import (
        WorkflowObservationEngine, NominalAriadnaObservationEngine, WorkflowScienceEngine,
    )
    from mission_planner.plugins.experiment.system_runtime import SYSTEM_SCENARIO
    spacecraft_twin = SoapTwin(artifact_store=artifact_store, project_id=project_id)
    registry.register(SystemTwin(registry))
    registry.register(SystemScheduler())
    for engine in (WorkflowObservationEngine, NominalAriadnaObservationEngine, WorkflowScienceEngine):
        registry.register(engine(scenarios=('antennaarray', 'spacecraft', 'svlbi', SYSTEM_SCENARIO)))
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

    from mission_planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler
    from mission_planner.plugins.scheduler.svlbi_windows import SvlbiWindowScheduler
    from mission_planner.plugins.twin.spacecraft.soap_twin import SoapTwin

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
    from mission_planner.plugins.twin.system import SystemTwin
    key = ('twin', 'system')
    if type(planner.registry.engines.get(key)) is SystemTwin:
        planner.registry.engines[key] = SystemTwin(planner.registry, planner)
    from mission_planner.plugins.science.spacecraft.spacecraft_mission import (
        MissionObservationEngine,
        MissionScienceEngine,
    )
    for engine_class in (MissionObservationEngine, MissionScienceEngine):
        engine = engine_class(planner.registry)
        key = (engine.spec.kind, engine.spec.plugin_id)
        if type(planner.registry.engines.get(key)) is engine_class:
            planner.registry.engines[key] = engine
    from mission_planner.plugins.outer.optimization.learned import LearnedOuterOptimizer
    from mission_planner.plugins.scheduler.optimization.learned import LearnedScheduler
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
    from mission_planner.plugins.outer.optimization.nsga import OuterOptimizer
    for key, engine in list(planner.registry.engines.items()):
        if type(engine) is OuterOptimizer:
            # Closure читает окончательный registry, включая замены перед запуском.
            bound = copy(engine)
            bound.version_provider = lambda: software_manifest(planner=planner)
            planner.registry.engines[key] = bound


def application_plugin():
    """Штатная поставка: классы сценарных операций зарегистрированы внутри плагина."""
    from soap_adapter.payload import CONFIGURATION_FILE_KEYS, CONFIGURATION_FILES

    from mission_planner.app.extensions import ApplicationPlugin, AssessmentMode, SystemInputAdapter
    from mission_planner.domain import ExperimentIntent
    from mission_planner.physics.antenna.antenna_network import attach_network_availability
    from mission_planner.plugins.experiment.asset_studies import TASKS as ASSET_STUDIES
    from mission_planner.plugins.experiment.data_transport.receiver_collection import (
        TASKS as RECEIVER_COLLECTION,
    )
    from mission_planner.plugins.experiment.experiment_execution import TASKS as EXPERIMENT_EXECUTION
    from mission_planner.plugins.experiment.experiment_tasks import TASKS as EXPERIMENT_TASKS
    from mission_planner.plugins.experiment.intent_experiment import IntentEvaluationFamily
    from mission_planner.plugins.experiment.system_tasks import TASKS as SYSTEM_TASKS
    from mission_planner.plugins.scheduler.antenna.antenna_routines import AntennaScanRoutine
    from mission_planner.plugins.scheduler.optimization.statistics import measure_gds
    from mission_planner.plugins.scheduler.planning_metrics import schedule_metrics
    from mission_planner.plugins.scheduler.spacecraft.spacecraft_routines import SoapActionRoutine
    from mission_planner.plugins.science_channels import TASKS as SCIENCE_CHANNELS
    from mission_planner.plugins.training.graph_transformer.environment.adapters import (
        AntennaTrainingDomain,
        SpacecraftTrainingDomain,
    )
    from mission_planner.plugins.training.graph_transformer.workflow.project import SaveTrainingProject
    from mission_planner.plugins.training.graph_transformer.workflow.project_files import SaveTrainingFiles
    from mission_planner.plugins.training.graph_transformer.workflow.results import TrainingResult
    from mission_planner.plugins.twin.antenna.antenna_recovery import (
        assess_antenna_recovery,
        validate_configuration,
    )
    from mission_planner.plugins.twin.ledger_task import EvaluateResourceLedger
    from mission_planner.plugins.twin.recovery import assess_recovery
    from mission_planner.plugins.twin.recovery import validate_configuration as validate_recovery
    from mission_planner.scenarios.antenna.antenna_report_task import AntennaQuality, AntennaReport
    from mission_planner.scenarios.antenna.antenna_tasks import TASKS as ANTENNA
    from mission_planner.scenarios.antenna.antenna_views import provide_plot
    from mission_planner.scenarios.antenna.input_form import antenna_input_form
    from mission_planner.scenarios.antenna.system_inputs import describe_antenna_input
    from mission_planner.scenarios.antenna.system_program import prepare_antenna_program
    from mission_planner.scenarios.astrometry.calibration_tasks import TASKS as CALIBRATION
    from mission_planner.scenarios.catalogue_views import provide_catalogue_plot
    from mission_planner.scenarios.composition import system_input_form
    from mission_planner.scenarios.examples import SCENARIO_LABELS, templates
    from mission_planner.scenarios.failure_comparison import FailureComparison
    from mission_planner.scenarios.parameter_passports import TASKS as PARAMETER_PASSPORTS
    from mission_planner.scenarios.recovery_tasks import RecoverSchedule
    from mission_planner.scenarios.runtime_provenance import evaluation_inputs, provenance_inputs
    from mission_planner.scenarios.spacecraft.mission_tasks import TASKS as MISSION
    from mission_planner.scenarios.spacecraft.orbit_tasks import TASKS as ORBIT
    from mission_planner.scenarios.spacecraft.orbit_views import CANDIDATE_VIEW
    from mission_planner.scenarios.spacecraft.spacecraft_catalogue import (
        CreateCatalogueIntent,
        ExportScienceCatalogue,
        GenerateScienceCatalogue,
    )
    from mission_planner.scenarios.spacecraft.spacecraft_link_views import provide_link_plot
    from mission_planner.scenarios.spacecraft.spacecraft_observations import SpacecraftObservations
    from mission_planner.scenarios.spacecraft.spacecraft_report_task import SpacecraftReport
    from mission_planner.scenarios.spacecraft.spacecraft_tasks import TASKS as SPACECRAFT
    from mission_planner.scenarios.spacecraft.system_inputs import describe_spacecraft_input
    from mission_planner.scenarios.spacecraft.system_program import prepare_spacecraft_program
    from mission_planner.scenarios.spacecraft.transition_tasks import TASKS as TRANSITION_TASKS
    from mission_planner.scenarios.svlbi_report_task import SvlbiReport
    from mission_planner.scenarios.svlbi_views import provide_visibility_plot
    from mission_planner.scenarios.telemetry.telemetry_views import provide_telemetry
    from mission_planner.scenarios.web_views import extensions
    from mission_planner.scenarios.workflows import workflows
    from mission_planner.scenarios.spacecraft.input_form import spacecraft_input_form
    from mission_planner.plugins.experiment.workflow_form import processing_input_form
    return ApplicationPlugin(name='aps.builtin', register_engines=register_engines,
        input_forms={'experiment_system': system_input_form(), 'spacecraft_model': spacecraft_input_form(),
                     'antenna_model': antenna_input_form(program=False), 'antennaarray': antenna_input_form(),
                     'analysis_workflow': processing_input_form()},
        system_inputs=(SystemInputAdapter('antenna_input', ExperimentIntent, describe_antenna_input,
                                         scenarios=('antennaarray',), prepare=prepare_antenna_program),
                       SystemInputAdapter('spacecraft_input', ExperimentIntent, describe_spacecraft_input,
                                          scenarios=('spacecraft', 'svlbi'), prepare=prepare_spacecraft_program)),
        planning_metric_providers=(schedule_metrics,),
        configuration_files=CONFIGURATION_FILES, configuration_file_keys=CONFIGURATION_FILE_KEYS,
        training_domains={'antennaarray': AntennaTrainingDomain(), 'spacecraft': SpacecraftTrainingDomain(), 'svlbi': SpacecraftTrainingDomain()},
        examples=templates(), scenario_labels=SCENARIO_LABELS, scenario_workflows=workflows(),
        web_extensions=extensions(),
        assessment_annotations=(attach_network_availability,),
        routine_compilers=(AntennaScanRoutine, SoapActionRoutine), configuration_entries=configuration_entries, operation_defaults=operation_defaults,
        configure_planner=configure_planner, provenance_inputs=provenance_inputs, evaluation_inputs=evaluation_inputs,
        data_views={"orbit-windows-1.0": CANDIDATE_VIEW},
        tasks=(*ANTENNA, AntennaReport, AntennaQuality, SvlbiReport, SpacecraftReport, FailureComparison, *SPACECRAFT, GenerateScienceCatalogue, ExportScienceCatalogue, CreateCatalogueIntent, SpacecraftObservations, *MISSION, *CALIBRATION, *ORBIT, *PARAMETER_PASSPORTS, *TRANSITION_TASKS, EvaluateResourceLedger, *EXPERIMENT_TASKS, *SYSTEM_TASKS, *EXPERIMENT_EXECUTION, *ASSET_STUDIES, *SCIENCE_CHANNELS, *RECEIVER_COLLECTION, RecoverSchedule, TrainingResult, SaveTrainingProject, SaveTrainingFiles),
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
