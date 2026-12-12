"""Композиция штатных плагинов APS; сценарные зависимости принадлежат этому пакету.

Ядро приложения не знает классов SOAP, антенн, L4 или learned engines.
Независимый пакет прибора подключает собственный ApplicationPlugin.
"""

from functools import partial

from planner.plugins.outer import decision_handlers as decision_handlers


def register_engines(registry, *, artifact_store=None, project_id=None, missing=()):
    """Установленные реализации, доступные стандартному профилю без dynamic imports."""
    from planner.plugins.experiment.system_runtime import SYSTEM_SCENARIO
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
    from planner.plugins.twin.system import SystemTwin
    from planner.ports.execution_context import EngineFactory

    def add(create):
        instance = create(registry.context)
        registry.register_factory(EngineFactory(instance.spec.kind, instance.spec.plugin_id, create), _instance=instance)

    add(lambda ctx: AntennaTwin())
    if 'soap_adapter' not in missing:
        from planner.plugins.twin.spacecraft.soap_twin import SoapTwin
        add(lambda ctx: SoapTwin(ground_twin=ctx.registry.get('twin', 'antenna'), artifact_store=ctx.artifact_store,
                                 project_id=ctx.project_id, run_directory=ctx.simulator_work_directory,
                                 pinned_inputs=ctx.model_inputs.get("soap")))
    if 'astropy_healpix' not in missing:
        from planner.plugins.science.astrometry.antennaarray import EopObservationEngine, FisherScienceEngine
        add(lambda ctx: EopObservationEngine(artifact_store=ctx.artifact_store, project_id=ctx.project_id))
    for cls in (VisibilityObservationEngine, GeometryObservationEngine):
        add(lambda ctx, cls=cls: cls(artifact_store=ctx.artifact_store, project_id=ctx.project_id))
    add(ArrayVisibilityEngine)
    add(lambda ctx: ArrayFluxEngine())
    add(lambda ctx: SystemTwin(ctx.registry, ctx))
    if 'gds' not in missing:
        from planner.plugins.scheduler.antenna.antenna_windows import AntennaWindowScheduler
        from planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler
        from planner.plugins.scheduler.optimization.system_scheduler import SystemScheduler
        from planner.plugins.scheduler.windows import WindowScheduler
        from planner.plugins.scheduler.optimization.learned import LearnedScheduler
        add(lambda ctx: GdsScheduler(spacecraft_twin=ctx.registry.engines.get(('twin', 'soap'))))
        add(lambda ctx: WindowScheduler(ctx.registry.engines.get(('twin', 'soap'))))
    domains = ('antennaarray', 'spacecraft', 'svlbi', SYSTEM_SCENARIO)
    for cls in (WorkflowObservationEngine, NominalAriadnaObservationEngine, WorkflowScienceEngine):
        add(lambda ctx, cls=cls: cls(scenarios=domains))
    if 'gds' not in missing:
        add(lambda ctx: SystemScheduler())
        add(lambda ctx: AntennaWindowScheduler())
    if 'astropy_healpix' not in missing:
        add(lambda ctx: FisherScienceEngine())
    if 'skimage' not in missing:
        add(lambda ctx: VisibilityScienceEngine())
    for cls in (GeometryScienceEngine,
                SingleDishObservationEngine, SingleDishScienceEngine, RadiometerObservationEngine, RadiometerScienceEngine,
                PacketDeliveryObservationEngine, DataFreshnessScienceEngine, SolarObservationEngine, SolarEventScienceEngine):
        add(lambda ctx, cls=cls: cls())
    if 'pymoo' not in missing:
        from planner.plugins.outer.optimization.nsga import OuterOptimizer
        add(lambda ctx: OuterOptimizer(context=ctx))
    if 'gds' not in missing:
        add(LearnedScheduler)
        if 'pymoo' not in missing:
            from planner.plugins.outer.optimization.learned import LearnedOuterOptimizer
            add(LearnedOuterOptimizer)


def application_plugin():
    """Штатная поставка: классы сценарных операций зарегистрированы внутри плагина."""
    from planner import __version__
    from planner.ports import ApplicationPlugin, AssessmentMode, SystemInputAdapter
    from planner.runtime.dependencies import builtin_availability
    availability = builtin_availability()
    if availability['status'] == 'disabled':
        return ApplicationPlugin(name='aps.builtin', version=__version__, availability=availability)
    missing = tuple(availability.get('missing_modules', ()))
    if 'soap_adapter' in missing:
        CONFIGURATION_FILE_KEYS = CONFIGURATION_FILES = ()
        availability['unavailable_engines'] = {'twin:soap': 'asc-soap-adapter'}
    else:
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
    TRANSITION_TASKS, scopes = (), {}
    if 'gds' not in missing:
        from planner.plugins.scheduler.optimization.statistics import measure_gds
        from planner.plugins.twin.spacecraft.transition_tasks import TASKS as TRANSITION_TASKS
        scopes['gds'] = lambda: measure_gds('instrumented_GDS_calls_inside_evaluate')
    from planner.plugins.twin.telemetry_views import provide_telemetry
    tasks = (*ANTENNA, AntennaQuality, EvaluationMeasurements, FailureComparison, *SPACECRAFT, GenerateScienceCatalogue, ExportScienceCatalogue, CreateCatalogueIntent, SpacecraftObservations, *MISSION, *CALIBRATION, *ORBIT, *PARAMETER_PASSPORTS, *TRANSITION_TASKS, EvaluateResourceLedger, *EXPERIMENT_TASKS, *SYSTEM_TASKS, *EXPERIMENT_EXECUTION, *ASSET_STUDIES, *SCIENCE_CHANNELS, SynthesizeInstrument, *RECEIVER_COLLECTION, RecoverSchedule, TrainingResult, SaveTrainingProject, SaveTrainingFiles)
    return ApplicationPlugin(name='aps.builtin', version=__version__, availability=availability,
        register_engines=partial(register_engines, missing=missing),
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
        routine_compilers=(AntennaScanRoutine, SoapActionRoutine), configuration_entries=partial(configuration_entries, tasks),
        provenance_inputs=partial(provenance_inputs, missing=missing), evaluation_inputs=evaluation_inputs,
        data_views={"orbit-windows-1.0": CANDIDATE_VIEW},
        tasks=tasks,
        experiment_families={'intent_evaluation': IntentEvaluationFamily()},
        measurement_scopes=scopes,
        assessment_modes={'antenna_recovery': AssessmentMode(validate_configuration, assess_antenna_recovery),
                          'recovery': AssessmentMode(validate_recovery, assess_recovery)},
        plot_providers=(provide_plot, provide_catalogue_plot, provide_visibility_plot, provide_link_plot), telemetry_providers=(provide_telemetry,))


def configuration_entries(tasks=None):
    """Описания сценарных аргументов относятся к шагам, а не к новым MSB операциям."""
    from copy import deepcopy

    from planner.plugins.experiment.configuration_help import _entries
    tasks = {task.TASK for task in (application_plugin().tasks if tasks is None else tasks)}
    entries = deepcopy(_entries())
    for row in entries:
        if row['owner'].startswith('operation:') and row['owner'][10:] in tasks:
            row['owner'] = 'task:' + row['owner'][10:]
    return entries


