"""Композиция штатных плагинов APS; сценарные зависимости принадлежат этому пакету.

Ядро приложения не знает классов SOAP, антенн, L4 или learned engines.
Независимый пакет прибора подключает собственный ApplicationPlugin.
"""


def decision_handlers():
    """Предметные переменные L1; новый прибор передаёт собственный набор codec."""
    from planner.plugins.outer.antenna.antenna_decisions import AntennaChoice
    from planner.plugins.outer.optimization.goal_parameters import GoalParameter
    from planner.plugins.outer.optimization.system_decisions import SystemParameter
    from planner.plugins.outer.spacecraft.spacecraft_decisions import SpacecraftRoll
    return {'source_choice': AntennaChoice(), 'station_subset_choice': AntennaChoice(), 'roll': SpacecraftRoll(),
            'goal_parameter': GoalParameter(), 'goal_choice': GoalParameter(),
            'system_parameter': SystemParameter()}


def register_engines(registry, *, artifact_store=None, project_id=None):
    """Установленные реализации, доступные стандартному профилю без dynamic imports."""
    from planner.plugins.experiment.system_runtime import SYSTEM_SCENARIO
    from planner.plugins.outer.optimization.learned import LearnedOuterOptimizer
    from planner.plugins.outer.optimization.nsga import OuterOptimizer
    from planner.plugins.scheduler.antenna.antenna_windows import AntennaWindowScheduler
    from planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler
    from planner.plugins.scheduler.optimization.learned import LearnedScheduler
    from planner.plugins.scheduler.optimization.system_scheduler import SystemScheduler
    from planner.plugins.scheduler.windows import WindowScheduler
    from planner.plugins.science.astrometry.antennaarray import (
        EopObservationEngine,
        FisherScienceEngine,
    )
    from planner.plugins.science.astrometry.array_flux import ArrayFluxEngine
    from planner.plugins.science.astrometry.array_visibility import ArrayVisibilityEngine
    from planner.plugins.science.data_transport.delivery_metrics import DataFreshnessScienceEngine
    from planner.plugins.science.spacecraft.packet_observation import PacketDeliveryObservationEngine
    from planner.plugins.science.spacecraft.radiometer import (
        RadiometerObservationEngine,
        RadiometerScienceEngine,
    )
    from planner.plugins.science.spacecraft.solar_events import SolarEventScienceEngine
    from planner.plugins.science.spacecraft.solar_observation import SolarObservationEngine
    from planner.plugins.science.spacecraft.spacecraft import (
        SingleDishObservationEngine,
        SingleDishScienceEngine,
    )
    from planner.plugins.science.svlbi import VisibilityObservationEngine, VisibilityScienceEngine
    from planner.plugins.science.svlbi_geometry import (
        GeometryObservationEngine,
        GeometryScienceEngine,
    )
    from planner.plugins.science.workflow import (
        NominalAriadnaObservationEngine,
        WorkflowObservationEngine,
        WorkflowScienceEngine,
    )
    from planner.plugins.twin.antenna.antennaarray import AntennaTwin
    from planner.plugins.twin.spacecraft.soap_twin import SoapTwin
    from planner.plugins.twin.system import SystemTwin
    from planner.ports.execution_context import EngineFactory

    context = registry.context
    def add(instance, create):
        registry.register_factory(EngineFactory(instance.spec.kind, instance.spec.plugin_id, create), _instance=instance)

    ground_twin = AntennaTwin()
    add(ground_twin, lambda ctx: AntennaTwin())
    spacecraft_twin = SoapTwin(ground_twin=ground_twin, artifact_store=context.artifact_store, project_id=context.project_id,
                             run_directory=context.simulator_work_directory, pinned_inputs=context.model_inputs.get("soap"))
    add(spacecraft_twin, lambda ctx: SoapTwin(ground_twin=ctx.registry.get('twin','antenna'), artifact_store=ctx.artifact_store, project_id=ctx.project_id,
                             run_directory=ctx.simulator_work_directory, pinned_inputs=ctx.model_inputs.get("soap")))
    for cls in (EopObservationEngine, VisibilityObservationEngine, GeometryObservationEngine):
        add(cls(artifact_store=context.artifact_store, project_id=context.project_id),
            lambda ctx, cls=cls: cls(artifact_store=ctx.artifact_store, project_id=ctx.project_id))
    add(ArrayVisibilityEngine(context), lambda ctx: ArrayVisibilityEngine(ctx))
    add(ArrayFluxEngine(), lambda ctx: ArrayFluxEngine())
    add(SystemTwin(registry, context), lambda ctx: SystemTwin(ctx.registry, ctx))
    add(GdsScheduler(spacecraft_twin=spacecraft_twin), lambda ctx: GdsScheduler(spacecraft_twin=ctx.registry.get('twin', 'soap')))
    add(WindowScheduler(spacecraft_twin), lambda ctx: WindowScheduler(ctx.registry.get('twin', 'soap')))
    for cls in (WorkflowObservationEngine, NominalAriadnaObservationEngine, WorkflowScienceEngine):
        domains = ('antennaarray', 'spacecraft', 'svlbi', SYSTEM_SCENARIO)
        add(cls(scenarios=domains), lambda ctx, cls=cls, domains=domains: cls(scenarios=domains))
    for cls in (SystemScheduler, AntennaWindowScheduler, FisherScienceEngine,
                VisibilityScienceEngine, GeometryScienceEngine,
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

    from planner.domain import ExperimentIntent
    from planner.physics.antenna.antenna_network import attach_network_availability
    from planner.plugins.experiment.antenna.input_form import antenna_input_form
    from planner.plugins.experiment.antenna.system_inputs import describe_antenna_input
    from planner.plugins.experiment.antenna.system_program import prepare_antenna_program
    from planner.plugins.experiment.asset_studies import TASKS as ASSET_STUDIES
    from planner.plugins.experiment.composition import system_input_form
    from planner.plugins.experiment.data_transport.receiver_collection import (
        TASKS as RECEIVER_COLLECTION,
    )
    from planner.plugins.experiment.experiment_execution import TASKS as EXPERIMENT_EXECUTION
    from planner.plugins.experiment.experiment_tasks import TASKS as EXPERIMENT_TASKS
    from planner.plugins.experiment.intent_experiment import IntentEvaluationFamily
    from planner.plugins.experiment.measurement_task import EvaluationMeasurements
    from planner.plugins.experiment.spacecraft.input_form import spacecraft_input_form
    from planner.plugins.experiment.spacecraft.system_inputs import describe_spacecraft_input
    from planner.plugins.experiment.spacecraft.system_program import prepare_spacecraft_program
    from planner.plugins.experiment.system_tasks import TASKS as SYSTEM_TASKS
    from planner.plugins.experiment.workflow_form import processing_input_form
    from planner.plugins.outer.spacecraft.mission_tasks import TASKS as MISSION
    from planner.plugins.outer.spacecraft.orbit_tasks import TASKS as ORBIT
    from planner.plugins.outer.spacecraft.orbit_views import CANDIDATE_VIEW
    from planner.plugins.parameter_passports import TASKS as PARAMETER_PASSPORTS
    from planner.plugins.runtime_provenance import evaluation_inputs, provenance_inputs
    from planner.plugins.scheduler.antenna.antenna_routines import AntennaScanRoutine
    from planner.plugins.scheduler.antenna.antenna_tasks import TASKS as ANTENNA
    from planner.plugins.scheduler.optimization.statistics import measure_gds
    from planner.plugins.scheduler.planning_metrics import schedule_metrics
    from planner.plugins.scheduler.spacecraft.spacecraft_routines import SoapActionRoutine
    from planner.plugins.scheduler.spacecraft.spacecraft_tasks import TASKS as SPACECRAFT
    from planner.plugins.science.astrometry.antenna_quality_task import AntennaQuality
    from planner.plugins.science.astrometry.antenna_views import provide_plot
    from planner.plugins.science.astrometry.calibration_tasks import TASKS as CALIBRATION
    from planner.plugins.science.catalogue_views import provide_catalogue_plot
    from planner.plugins.science.instruments import SynthesizeInstrument
    from planner.plugins.science.spacecraft.spacecraft_catalogue import (
        CreateCatalogueIntent,
        ExportScienceCatalogue,
        GenerateScienceCatalogue,
    )
    from planner.plugins.science.spacecraft.spacecraft_observations import SpacecraftObservations
    from planner.plugins.science.visibility_views import provide_visibility_plot
    from planner.plugins.science_channels import TASKS as SCIENCE_CHANNELS
    from planner.plugins.training.core.contracts import operation_contracts
    from planner.plugins.training.graph_transformer.environment.adapters import (
        AntennaTrainingDomain,
        SpacecraftTrainingDomain,
    )
    from planner.plugins.training.graph_transformer.workflow.operations import (
        OPERATIONS as TRAINING_OPERATIONS,
    )
    from planner.plugins.training.graph_transformer.workflow.project import SaveTrainingProject
    from planner.plugins.training.graph_transformer.workflow.project_files import SaveTrainingFiles
    from planner.plugins.training.graph_transformer.workflow.results import TrainingResult
    from planner.plugins.twin.antenna.antenna_recovery import (
        assess_antenna_recovery,
        validate_configuration,
    )
    from planner.plugins.twin.failure_comparison_task import FailureComparison
    from planner.plugins.twin.ledger_task import EvaluateResourceLedger
    from planner.plugins.twin.recovery import assess_recovery
    from planner.plugins.twin.recovery import validate_configuration as validate_recovery
    from planner.plugins.twin.recovery_tasks import RecoverSchedule
    from planner.plugins.twin.spacecraft.spacecraft_link_views import provide_link_plot
    from planner.plugins.twin.spacecraft.transition_tasks import TASKS as TRANSITION_TASKS
    from planner.plugins.twin.telemetry_views import provide_telemetry
    from planner.runtime.extensions import ApplicationPlugin, AssessmentMode, SystemInputAdapter
    from planner import __version__
    return ApplicationPlugin(name='aps.builtin', version=__version__, register_engines=register_engines,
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
        assessment_annotations=(attach_network_availability,),
        routine_compilers=(AntennaScanRoutine, SoapActionRoutine), configuration_entries=configuration_entries,
         provenance_inputs=provenance_inputs, evaluation_inputs=evaluation_inputs,
        data_views={"orbit-windows-1.0": CANDIDATE_VIEW},
        tasks=(*ANTENNA, AntennaQuality, EvaluationMeasurements, FailureComparison, *SPACECRAFT, GenerateScienceCatalogue, ExportScienceCatalogue, CreateCatalogueIntent, SpacecraftObservations, *MISSION, *CALIBRATION, *ORBIT, *PARAMETER_PASSPORTS, *TRANSITION_TASKS, EvaluateResourceLedger, *EXPERIMENT_TASKS, *SYSTEM_TASKS, *EXPERIMENT_EXECUTION, *ASSET_STUDIES, *SCIENCE_CHANNELS, SynthesizeInstrument, *RECEIVER_COLLECTION, RecoverSchedule, TrainingResult, SaveTrainingProject, SaveTrainingFiles),
        experiment_families={'intent_evaluation': IntentEvaluationFamily()},
        measurement_scopes={'gds': lambda: measure_gds('instrumented_GDS_calls_inside_evaluate')},
        assessment_modes={'antenna_recovery': AssessmentMode(validate_configuration, assess_antenna_recovery),
                          'recovery': AssessmentMode(validate_recovery, assess_recovery)},
        plot_providers=(provide_plot, provide_catalogue_plot, provide_visibility_plot, provide_link_plot), telemetry_providers=(provide_telemetry,))


def configuration_entries():
    """Описания сценарных аргументов относятся к шагам, а не к новым MSB операциям."""
    from copy import deepcopy

    from planner.plugins.experiment.configuration_help import _entries
    tasks = {task.TASK for task in application_plugin().tasks}
    entries = deepcopy(_entries())
    for row in entries:
        if row['owner'].startswith('operation:') and row['owner'][10:] in tasks:
            row['owner'] = 'task:' + row['owner'][10:]
    return entries


