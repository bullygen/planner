"""Композиция штатных плагинов APS; сценарные зависимости принадлежат этому пакету.

Ядро приложения не знает классов SOAP, антенн, L4 или learned engines.
Независимый пакет прибора подключает собственный ApplicationPlugin.
"""

from functools import partial

from planner.plugins.outer import decision_handlers as decision_handlers


def register_engines(registry, *, artifact_store=None, project_id=None, missing=()):
    """Установленные реализации, доступные стандартному профилю без dynamic imports."""
    from planner.plugins.experiment.design.programs import SYSTEM_SCENARIO
    from planner.plugins.science.astrometry.flux.array_flux import ArrayFluxEngine
    from planner.plugins.science.astrometry.flux.array_visibility import ArrayVisibilityEngine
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
    from planner.plugins.twin import antenna_twin, spacecraft_twin
    from planner.plugins.twin.system import SystemTwin
    from planner.ports.execution.context import EngineFactory

    def add(create):
        instance = create(registry.context)
        registry.register_factory(EngineFactory(instance.spec.kind, instance.spec.plugin_id, create), _instance=instance)

    add(antenna_twin)
    if 'soap_adapter' not in missing:
        add(spacecraft_twin)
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
    from planner.runtime import __version__
    from planner.ports import ApplicationPlugin, AssessmentMode, SystemInputAdapter
    from planner.runtime.engines.dependencies import builtin_availability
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
    from planner.plugins.experiment.runs.execution import TASKS as EXPERIMENT_EXECUTION
    from planner.plugins.experiment.runs.tasks import TASKS as EXPERIMENT_TASKS
    from planner.plugins.experiment.intent_experiment import IntentEvaluationFamily
    from planner.plugins.experiment.runs.measurement_task import EvaluationMeasurements
    from planner.plugins.experiment.spacecraft.input_form import spacecraft_input_form
    from planner.plugins.experiment.spacecraft.system_inputs import describe_spacecraft_input
    from planner.plugins.experiment.spacecraft.system_program import prepare_spacecraft_program
    from planner.plugins.experiment.system_tasks import TASKS as SYSTEM_TASKS
    from planner.plugins.experiment.forms.workflow import processing_input_form
    from planner.plugins.outer.spacecraft.mission_tasks import TASKS as MISSION
    from planner.plugins.outer.spacecraft.orbit_tasks import CANDIDATE_VIEW, TASKS as ORBIT
    from planner.plugins.parameter_passports import TASKS as PARAMETER_PASSPORTS
    from planner.plugins.runtime_provenance import evaluation_inputs, provenance_inputs
    from planner.plugins.scheduler.antenna.antenna_routines import AntennaScanRoutine
    from planner.plugins.scheduler.antenna.antenna_tasks import TASKS as ANTENNA
    from planner.plugins.scheduler.planning_metrics import schedule_metrics
    from planner.plugins.scheduler.spacecraft.dynamics.routines import SoapActionRoutine
    from planner.plugins.scheduler.spacecraft.spacecraft_tasks import TASKS as SPACECRAFT
    from planner.plugins.science.astrometry.views.quality_view import AntennaQuality
    from planner.plugins.science.astrometry.views.antenna import provide_plot
    from planner.plugins.science.astrometry.flux.calibration_tasks import TASKS as CALIBRATION
    from planner.plugins.science.views.catalogue import provide_catalogue_plot
    from planner.plugins.science.instruments import SynthesizeInstrument
    from planner.plugins.science.spacecraft.spacecraft_catalogue import (
        CreateCatalogueIntent,
        ExportScienceCatalogue,
        GenerateScienceCatalogue,
    )
    from planner.plugins.science.spacecraft.spacecraft_observations import SpacecraftObservations
    from planner.plugins.science.views.visibility import provide_visibility_plot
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
    from planner.plugins.twin.failures.comparison_task import FailureComparison
    from planner.plugins.twin.ledger_task import EvaluateResourceLedger
    from planner.plugins.twin.recovery import RecoverSchedule, assess_recovery, validate_configuration as validate_recovery
    from planner.plugins.twin.spacecraft.radio.link_views import provide_link_plot
    TRANSITION_TASKS, scopes = (), {}
    if 'gds' not in missing:
        from planner.plugins.scheduler.optimization.statistics import measure_gds
        from planner.plugins.twin.spacecraft.telemetry.transition_tasks import TASKS as TRANSITION_TASKS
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
    from planner.plugins.experiment.antenna import configuration_help as antenna
    from planner.plugins.science.astrometry.metadata import calibration_help as calibration, delay_help
    from planner.plugins.experiment.configuration_help import (
        common, models, operations, scenario_operations, svlbi, training,
    )
    from planner.plugins.experiment.configuration_help.risks import failures, recovery, uncertainty
    from planner.plugins.experiment.spacecraft import configuration_help as spacecraft, propulsion_help as propulsion
    tasks = {task.TASK for task in (application_plugin().tasks if tasks is None else tasks)}
    entries = [row for module in (common, antenna, spacecraft, svlbi, training, uncertainty, models,
                                  calibration, delay_help, propulsion, recovery, failures, operations)
               for row in module.entries()]
    entries.extend(scenario_operations.spacecraft_entries())
    entries.extend(scenario_operations.antenna_entries())
    entries.extend(scenario_operations.orbit_entries())
    entries += operations.argument_aliases(entries)
    for row in entries:
        if row['owner'].startswith('operation:') and row['owner'][10:] in tasks:
            row['owner'] = 'task:' + row['owner'][10:]
    return entries


