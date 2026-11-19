"""Training §10: неизвестный прибор, готовые планы и подставные методы без GDS/SOAP."""
from types import SimpleNamespace as NS

import pytest

from planner.runtime.extensions import ApplicationPlugin

from planner.domain import Action, EngineSpec, ModelRegistryEntry, ScheduleCandidate
from planner.domain.plans import schedule_hash
from planner.plugins.training.graph_transformer.environment.teachers import PreparedTeacher
from planner.plugins.training.graph_transformer.inference import engine as inference
from tests.app.training.graph_transformer.data.test_training_instance_contract import LaboratoryDomain, input_factory


@pytest.fixture
def runtime_fixture(input_factory, monkeypatch):
    planner, make = input_factory
    intent, record = make()
    intent.scenario.sandbox = True
    intent.scenario.config['objectives'] = [{'name': 'score', 'direction': 'max', 'unit': '1', 'source': 'science', 'metric': 'score'}]
    data = NS(planner=planner, intent=intent, record=record, events=[], bindings=[], repair_success=True)
    class Solver:
        def __init__(self, twin=None):
            self.spec = EngineSpec(name='laboratory-baseline', kind='scheduler', plugin_id='laboratory-baseline',
                plugin_version='1.0', implementation_digest='a' * 64, scenarios=['laboratory'])
            self.twin = twin

        def plan(self, candidate):
            data.events.append(('plan', candidate.seed))
            result = ScheduleCandidate(name='ready-' + str(candidate.seed), scenario=candidate.scenario.clone(),
                goals=candidate.goals.clone(), status='FEASIBLE',
                actions=[Action(name=g.name, kind=g.kind, goal_id=g.name, target_id=g.target_id,
                                start_s=float(i), duration_s=g.duration_s) for i, g in enumerate(candidate.goals.get_items())])
            result.checked_hash = schedule_hash(result)
            return result

        def check(self, plan, **kwargs):
            data.events.append(('check', plan.name, kwargs))
            return plan

        def repair(self, plan, feedback):
            data.events.append(('repair', plan.name))
            result = plan.clone()
            result.status = 'FEASIBLE' if data.repair_success else 'INFEASIBLE'
            result.checked_hash = schedule_hash(result) if data.repair_success else None
            return result

    class Domain(LaboratoryDomain):
        def runtime_scheduler(self, context, scenario, *, twin=None):
            assert scenario.scenario == 'laboratory'
            data.bindings.append(twin)
            return Solver(twin)

        def native_calls(self, counted):
            return counted.calls  # Literal test counter, no executable is run.

        def teacher(self, context, candidate, *, restart, physical_checks):
            data.events.append(('teacher', candidate.seed, restart, physical_checks))
            return PreparedTeacher(candidate, Solver(), 'REFERENCE_SOLVER', {'restart': restart},
                                   'physical' if physical_checks else 'structural_only')

    data.adapter, data.solver = Domain(), Solver
    planner.registry.plugins = (ApplicationPlugin(name='laboratory', training_domains={'laboratory': data.adapter}),)
    def forbidden(*args, **kwargs):
        pytest.fail('Unknown instrument must not construct built-in GDS')
    from planner.plugins.scheduler.optimization import gds_adapter
    monkeypatch.setattr(gds_adapter, 'GdsScheduler', forbidden)
    data.bundle = NS(contract={'model_id': 'literal', 'weights_sha256': 'literal', 'trained_stages': ['simulator_value_training'],
        'head_label_sources': {'objective:score': {'trained': True}}, 'regression_heads': ['objective:score']},
        ood=lambda *args, **kwargs: {'detected': False, 'reasons': []})
    monkeypatch.setattr(inference, 'ModelBundle', lambda *args: data.bundle)
    monkeypatch.setattr(inference, 'value_prediction', lambda bundle, source, plan, graph, **kwargs:
        {'metrics': {'objective:score': float(plan.name.rsplit('-', 1)[-1])}})
    data.entry = ModelRegistryEntry(name='literal-model', contract={'model_id': 'literal'})
    planner.project.add_item(data.entry)
    return data

__test__ = False
