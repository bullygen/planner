"""Движки с заданным числом попыток для проверки счётчиков L2–L4."""

from planner import MissionPlanner
from planner.domain import DynamicConstraintFeedback, ExperimentIntent, MissionProject, SyntheticDataset, TwinRunResult
from planner.domain.plans import schedule_hash
from planner.ports.execution.measurements import measured_engine_method
from planner.runtime.registry import EngineRegistry, engine_spec
from tests.fixtures.saved_evaluations import antenna_evaluation as fixture


class Scheduler:
    SCENARIOS = ('antennaarray',)

    def __init__(self):
        self.spec = engine_spec(type(self), 'scheduler', 'gds')

    def plan(self, intent):
        from planner.plugins.scheduler.optimization.statistics import count_gds
        count_gds(transition_provider_calls=5)
        plan = fixture().schedule
        plan.scenario = intent.scenario.clone()
        plan.checked_hash = schedule_hash(plan)
        return plan

    def repair(self, plan, feedback):
        from planner.plugins.scheduler.optimization.statistics import count_gds
        count_gds(transition_provider_calls=2)
        return plan.clone()

    def check(self, plan, *, twin, revalidate_block_configuration=False):
        raise NotImplementedError('Этот измерительный fixture не вызывает check')


class Twin:
    SCENARIOS = ('antennaarray',)

    def __init__(self, failures=0):
        self.spec = engine_spec(type(self), 'twin', 'antenna')
        self.failures, self.calls = failures, 0

    @measured_engine_method('l3_simulator_calls')
    def simulate_nominal(self, schedule, seed=42):
        self.calls += 1
        return TwinRunResult(name='twin-fixture', schedule=schedule.clone(),
            success=self.calls > self.failures, executed_actions=[a.clone() for a in schedule.actions],
            feedback=DynamicConstraintFeedback(name='feedback'), provenance={'seed': seed})


class Observation:
    SCENARIOS = ('antennaarray',)

    def __init__(self):
        self.spec = engine_spec(type(self), 'observation', 'eop')

    @measured_engine_method('l4_synthetic_runs')
    def generate(self, execution, seed=42):
        return SyntheticDataset(name='data-fixture', scenario=execution.schedule.scenario.clone(),
                                schedule_hash=schedule_hash(execution.schedule))

    def exposure_actions(self, schedule):
        return [a.name for a in schedule.actions]


class Science:
    SCENARIOS = ('antennaarray',)

    def __init__(self):
        self.spec = engine_spec(type(self), 'science', 'fisher')

    def infer(self, data):
        return fixture().science


def registry(*, failures=0):
    result = EngineRegistry()
    for engine in (Scheduler(), Twin(failures), Observation(), Science()):
        result.register(engine)
    return result


def setup(*, directory=None, failures=0):
    evaluation = fixture()
    intent = ExperimentIntent(name='intent', scenario=evaluation.schedule.scenario.clone(),
                              goals=evaluation.schedule.goals.clone(), seed=123)
    project = MissionProject(name='measured'); project.add_item(intent)
    planner = MissionPlanner(project, registry=registry(failures=failures), run_directory=directory)
    return planner, intent
