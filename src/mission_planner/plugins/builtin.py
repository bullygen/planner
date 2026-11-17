"""Композиция штатных плагинов APS; сценарные зависимости принадлежат этому пакету.

Ядро приложения не знает классов SOAP, антенн, L4 или learned engines.
Независимый пакет прибора подключает собственный ApplicationPlugin.
"""


def decision_handlers():
    """Предметные переменные L1; новый прибор передаёт собственный набор codec."""
    from mission_planner.plugins.outer.antenna.antenna_decisions import AntennaChoice
    from mission_planner.plugins.outer.optimization.system_decisions import SystemParameter
    from mission_planner.plugins.outer.spacecraft.spacecraft_decisions import SpacecraftRoll
    from mission_planner.plugins.outer.optimization.goal_parameters import GoalParameter
    return {'source_choice': AntennaChoice(), 'station_subset_choice': AntennaChoice(), 'roll': SpacecraftRoll(),
            'goal_parameter': GoalParameter(), 'goal_choice': GoalParameter(),
            'system_parameter': SystemParameter()}


def register_engines(registry, *, artifact_store=None, project_id=None):
    """Установленные реализации, доступные стандартному профилю без dynamic imports."""
    from mission_planner.plugins.experiment.system_runtime import SYSTEM_SCENARIO
    from mission_planner.plugins.outer.optimization.nsga import OuterOptimizer
    from mission_planner.plugins.scheduler.antenna.antenna_windows import AntennaWindowScheduler
    from mission_planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler
    from mission_planner.plugins.scheduler.optimization.system_scheduler import SystemScheduler
    from mission_planner.plugins.scheduler.windows import WindowScheduler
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
    from mission_planner.plugins.science.svlbi import VisibilityObservationEngine, VisibilityScienceEngine
    from mission_planner.plugins.science.svlbi_geometry import (
        GeometryObservationEngine,
        GeometryScienceEngine,
    )
    from mission_planner.plugins.science.workflow import (
        NominalAriadnaObservationEngine,
        WorkflowObservationEngine,
        WorkflowScienceEngine,
    )
    from mission_planner.plugins.twin.antenna.antennaarray import AntennaTwin
    from mission_planner.plugins.twin.spacecraft.soap_twin import SoapTwin
    from mission_planner.plugins.twin.system import SystemTwin
    from mission_planner.ports.execution_context import EngineFactory
    from mission_planner.plugins.outer.optimization.learned import LearnedOuterOptimizer
    from mission_planner.plugins.scheduler.optimization.learned import LearnedScheduler

    context = registry.context
    def add(instance, create):
        registry.register_factory(EngineFactory(instance.spec.kind, instance.spec.plugin_id, create), _instance=instance)

    spacecraft_twin = SoapTwin(artifact_store=context.artifact_store, project_id=context.project_id)
    add(spacecraft_twin, lambda ctx: SoapTwin(artifact_store=ctx.artifact_store, project_id=ctx.project_id))
    add(SystemTwin(registry, context), lambda ctx: SystemTwin(ctx.registry, ctx))
    add(GdsScheduler(spacecraft_twin=spacecraft_twin), lambda ctx: GdsScheduler(spacecraft_twin=ctx.registry.get('twin', 'soap')))
    add(WindowScheduler(spacecraft_twin), lambda ctx: WindowScheduler(ctx.registry.get('twin', 'soap')))
    for cls in (WorkflowObservationEngine, NominalAriadnaObservationEngine, WorkflowScienceEngine):
        domains = ('antennaarray', 'spacecraft', 'svlbi', SYSTEM_SCENARIO)
        add(cls(scenarios=domains), lambda ctx, cls=cls, domains=domains: cls(scenarios=domains))
    for cls in (SystemScheduler, AntennaWindowScheduler, AntennaTwin, EopObservationEngine, FisherScienceEngine,
                VisibilityObservationEngine, VisibilityScienceEngine, GeometryObservationEngine, GeometryScienceEngine,
                SingleDishObservationEngine, SingleDishScienceEngine, RadiometerObservationEngine, RadiometerScienceEngine,
                PacketDeliveryObservationEngine, DataFreshnessScienceEngine, SolarObservationEngine, SolarEventScienceEngine):
        add(cls(), lambda ctx, cls=cls: cls())
    add(OuterOptimizer(version_provider=context.software_manifest),
        lambda ctx: OuterOptimizer(version_provider=ctx.software_manifest))
    for cls in (LearnedScheduler, LearnedOuterOptimizer):
        add(cls(context), lambda ctx, cls=cls: cls(ctx))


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
    from mission_planner.plugins.experiment.workflow_form import processing_input_form
    from mission_planner.plugins.scheduler.antenna.antenna_routines import AntennaScanRoutine
    from mission_planner.plugins.scheduler.optimization.statistics import measure_gds
    from mission_planner.plugins.scheduler.planning_metrics import schedule_metrics
    from mission_planner.plugins.scheduler.spacecraft.spacecraft_routines import SoapActionRoutine
    from mission_planner.plugins.science_channels import TASKS as SCIENCE_CHANNELS
    from mission_planner.plugins.training.core.contracts import operation_contracts
    from mission_planner.plugins.training.graph_transformer.environment.adapters import (
        AntennaTrainingDomain,
        SpacecraftTrainingDomain,
    )
    from mission_planner.plugins.training.graph_transformer.workflow.operations import (
        OPERATIONS as TRAINING_OPERATIONS,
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
    from mission_planner.plugins.science.astrometry.antenna_quality_task import AntennaQuality
    from mission_planner.plugins.experiment.measurement_task import EvaluationMeasurements
    from mission_planner.plugins.scheduler.antenna.antenna_tasks import TASKS as ANTENNA
    from mission_planner.plugins.science.astrometry.antenna_views import provide_plot
    from mission_planner.plugins.experiment.antenna.input_form import antenna_input_form
    from mission_planner.plugins.experiment.antenna.system_inputs import describe_antenna_input
    from mission_planner.plugins.experiment.antenna.system_program import prepare_antenna_program
    from mission_planner.plugins.science.astrometry.calibration_tasks import TASKS as CALIBRATION
    from mission_planner.plugins.science.catalogue_views import provide_catalogue_plot
    from mission_planner.plugins.experiment.composition import system_input_form
    from mission_planner.plugins.twin.failure_comparison_task import FailureComparison
    from mission_planner.plugins.parameter_passports import TASKS as PARAMETER_PASSPORTS
    from mission_planner.plugins.twin.recovery_tasks import RecoverSchedule
    from mission_planner.plugins.runtime_provenance import evaluation_inputs, provenance_inputs
    from mission_planner.plugins.experiment.spacecraft.input_form import spacecraft_input_form
    from mission_planner.plugins.outer.spacecraft.mission_tasks import TASKS as MISSION
    from mission_planner.plugins.outer.spacecraft.orbit_tasks import TASKS as ORBIT
    from mission_planner.plugins.outer.spacecraft.orbit_views import CANDIDATE_VIEW
    from mission_planner.plugins.science.spacecraft.spacecraft_catalogue import CreateCatalogueIntent, ExportScienceCatalogue, GenerateScienceCatalogue
    from mission_planner.plugins.twin.spacecraft.spacecraft_link_views import provide_link_plot
    from mission_planner.plugins.science.spacecraft.spacecraft_observations import SpacecraftObservations
    from mission_planner.plugins.scheduler.spacecraft.spacecraft_tasks import TASKS as SPACECRAFT
    from mission_planner.plugins.experiment.spacecraft.system_inputs import describe_spacecraft_input
    from mission_planner.plugins.experiment.spacecraft.system_program import prepare_spacecraft_program
    from mission_planner.plugins.twin.spacecraft.transition_tasks import TASKS as TRANSITION_TASKS
    from mission_planner.plugins.science.visibility_views import provide_visibility_plot
    from mission_planner.plugins.twin.telemetry_views import provide_telemetry
    from mission_planner.plugins.web_views import extensions
    return ApplicationPlugin(name='aps.builtin', register_engines=register_engines,
        operations=tuple(zip(TRAINING_OPERATIONS, operation_contracts(provider_id='aps.builtin'), strict=True)),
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
        scenario_labels={'antennaarray': 'Антенная сеть', 'spacecraft': 'Космический аппарат',
                         'svlbi': 'Интерферометрия', 'training': 'Обучение планировщика'},
        web_extensions=extensions(),
        assessment_annotations=(attach_network_availability,),
        routine_compilers=(AntennaScanRoutine, SoapActionRoutine), configuration_entries=configuration_entries,
         provenance_inputs=provenance_inputs, evaluation_inputs=evaluation_inputs,
        data_views={"orbit-windows-1.0": CANDIDATE_VIEW},
        tasks=(*ANTENNA, AntennaQuality, EvaluationMeasurements, FailureComparison, *SPACECRAFT, GenerateScienceCatalogue, ExportScienceCatalogue, CreateCatalogueIntent, SpacecraftObservations, *MISSION, *CALIBRATION, *ORBIT, *PARAMETER_PASSPORTS, *TRANSITION_TASKS, EvaluateResourceLedger, *EXPERIMENT_TASKS, *SYSTEM_TASKS, *EXPERIMENT_EXECUTION, *ASSET_STUDIES, *SCIENCE_CHANNELS, *RECEIVER_COLLECTION, RecoverSchedule, TrainingResult, SaveTrainingProject, SaveTrainingFiles),
        experiment_families={'intent_evaluation': IntentEvaluationFamily()},
        measurement_scopes={'gds': lambda: measure_gds('instrumented_GDS_calls_inside_evaluate')},
        assessment_modes={'antenna_recovery': AssessmentMode(validate_configuration, assess_antenna_recovery),
                          'recovery': AssessmentMode(validate_recovery, assess_recovery)},
        plot_providers=(provide_plot, provide_catalogue_plot, provide_visibility_plot, provide_link_plot), telemetry_providers=(provide_telemetry,))


def configuration_entries():
    """Описания сценарных аргументов относятся к шагам, а не к новым MSB операциям."""
    from copy import deepcopy

    from mission_planner.plugins.experiment.configuration_help import _entries
    tasks = {task.TASK for task in application_plugin().tasks}
    entries = deepcopy(_entries())
    for row in entries:
        if row['owner'].startswith('operation:') and row['owner'][10:] in tasks:
            row['owner'] = 'task:' + row['owner'][10:]
    return entries


