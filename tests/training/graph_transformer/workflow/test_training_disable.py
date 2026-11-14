"""Training §48: смена L1/L2 на тех же входах; один шаг L1, подставной L2.

Никаких весов, обучения, физических сценариев или native SOAP. Проверяются
настоящий MSB dispatch/configure/reopen и штатный малый outer над буквальным
результатом, а не качество алгоритма на задаче прибора.
"""

import importlib.abc
import runpy
import sys
from types import SimpleNamespace as NS

import pytest

from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import (
    Action,
    EngineProfile,
    ExperimentIntent,
    Goals,
    ModelRegistryEntry,
    ObservationGoal,
    PlanEvaluation,
    ScenarioSnapshot,
    ScheduleCandidate,
)
from mission_planner.domain.plans import schedule_hash
from mission_planner.storage.local_project_store import ProjectStore


@pytest.fixture
def selection(tmp_path, monkeypatch):
    forbidden_modules = ('torch', 'mission_planner.plugins.training.graph_transformer.inference.engine', 'mission_planner.plugins.training.graph_transformer.model.network')
    loaded = sys.modules.get('mission_planner.plugins.training.graph_transformer.inference.engine')
    if loaded is not None:
        def no_weights(*args, **kwargs): pytest.fail('Disabled model loaded weights')
        monkeypatch.setattr(loaded, 'ModelBundle', no_weights)
    class NoLearnedImports(importlib.abc.MetaPathFinder):
        def find_spec(self, fullname, path=None, target=None):
            if any(fullname == name or fullname.startswith(name + '.') for name in forbidden_modules):
                pytest.fail('Disabled model imported neural runtime: ' + fullname)
    monkeypatch.setattr(sys, 'meta_path', [NoLearnedImports(), *sys.meta_path])
    store = ProjectStore(tmp_path/'data')
    planner = MissionPlanner(store.create('switch'), artifact_store=store, run_directory=tmp_path/'run')
    entry = ModelRegistryEntry(name='retained-production', state='PRODUCTION', contract={'fixture': 'do not load'})
    planner.project.add_item(entry)
    goals = Goals(name='goals', items={'sample': ObservationGoal(name='sample', kind='sample', duration_s=1., target_id='source')})
    scene = ScenarioSnapshot(name='physical-input', scenario='antennaarray', epoch_utc='2026-01-01T00:00:00Z',
        horizon_s=10., time_quantum_s=1., sandbox=False, frame='literal-frame',
        profile=EngineProfile(name='learned', scheduler='learned', outer='learned', twin='antenna', observation='eop', science='fisher'),
        config={'literal_physical_state': {'position': [1.,2.,3.], 'temperature_k': 20.},
                'literal_resources': {'remaining': 5.}, 'literal_environment': {'sun': [1.,0.,0.]},
                'learned_scheduler': {'model_entry': entry.name, 'search': {'mode': 'teacher_assist'}},
                'learned_outer': {'model_entry': entry.name, 'offspring_multiplier': 2, 'exploration_fraction': .25},
                'objectives': [{'name': 'duration', 'source': 'science', 'metric': 'duration', 'direction': 'min', 'unit': 's'}]})
    intent = ExperimentIntent(name='original', scenario=scene, goals=goals, decisions={'literal_decision': 7})
    data = NS(planner=planner, store=store, intent=intent, calls=[], entry=entry)
    def plan(engine):
        def calculate(candidate):
            data.calls.append(('scheduler', engine))
            goal = candidate.goals.get('sample')
            result = ScheduleCandidate(name='literal', scenario=candidate.scenario.clone(), goals=candidate.goals.clone(), status='FEASIBLE',
                actions=[Action(name='sample', kind=goal.kind, goal_id=goal.name, target_id=goal.target_id, start_s=0., duration_s=goal.duration_s)])
            result.checked_hash = schedule_hash(result)
            return result
        return calculate
    for engine in ('gds','learned'):
        monkeypatch.setattr(planner.registry.get('scheduler',engine), 'plan', plan(engine))
    def learned_outer(*args, **kwargs):
        data.calls.append(('outer','learned'))
        return {'front': [], 'fixture_only': True, 'objective_units': {'duration':'s'},
                'evaluation_count': 0, 'feasible_count': 0}
    monkeypatch.setattr(planner.registry.get('outer','learned'), 'optimize', learned_outer)
    original_outer = planner.registry.get('outer','nsga').optimize
    def classical_outer(*args, **kwargs):
        data.calls.append(('outer','nsga'))
        return original_outer(*args, **kwargs)
    monkeypatch.setattr(planner.registry.get('outer','nsga'), 'optimize', classical_outer)
    def evaluator(candidate):
        # Выбор L1 сохраняет выбор L2 и все физические данные. Меняется только
        # длительность единственной цели согласно явно переданной переменной.
        assert candidate.scenario.config == data.intent.scenario.config
        assert candidate.scenario.profile.twin == data.intent.scenario.profile.twin
        plan = planner.schedule(candidate)
        return PlanEvaluation(name='literal-evaluation', schedule=plan, feasible=True,
            objectives={'duration': plan.actions[0].duration_s}, objective_units={'duration': 's'})
    monkeypatch.setattr(planner, 'evaluate', evaluator)
    data.switch = runpy.run_path('tutorials/training/02_disable_learned.py')['use_classical_engines']
    return data


@pytest.mark.parametrize('scenario,profile', [('antennaarray',('antenna','eop','fisher')),
    ('spacecraft',('soap','single_dish','single_dish')), ('svlbi',('soap','visibility','image'))])
@pytest.mark.parametrize('levels', [('scheduler',), ('outer',), ('scheduler','outer')])
def test_manual_disable_keeps_physical_snapshot_and_dispatches_selected_engines(selection, scenario, profile, levels):
    data = selection; planner = data.planner
    data.intent.scenario.scenario = scenario
    data.intent.scenario.profile.twin, data.intent.scenario.profile.observation, data.intent.scenario.profile.science = profile
    planner.project.add_item(data.intent)
    original = data.intent.to_dict(); model = data.entry.to_dict()
    # Обе первоначально выбранные ветви действительно доступны через тот же MSB.
    planner.schedule(data.intent)
    planner.optimize(data.intent, variables=[{'kind':'duration','goal_id':'sample','bounds':[1.,2.]}], generations=1, population=4)
    assert data.calls == [('scheduler','learned'),('outer','learned')]
    data.calls.clear()
    revised = data.switch(planner, data.intent, name='classical-copy',
        scheduler='gds' if 'scheduler' in levels else None, outer='nsga' if 'outer' in levels else None)
    expected = data.intent.to_dict();expected['name'] = revised.name
    for level in levels:expected['scenario']['profile'][level] = {'scheduler':'gds','outer':'nsga'}[level]
    assert revised.to_dict() == expected
    assert data.intent.to_dict() == original and planner.project.get_item(data.entry.name).to_dict() == model
    plan = planner.schedule(revised)
    assert plan.scenario.to_dict() == revised.scenario.to_dict()
    result = planner.optimize(revised, variables=[{'kind':'duration','goal_id':'sample','bounds':[1.,2.]}], generations=1, population=4)
    chosen_scheduler = 'gds' if 'scheduler' in levels else 'learned'
    assert data.calls[0] == ('scheduler',chosen_scheduler)
    assert data.calls[1] == ('outer','nsga' if 'outer' in levels else 'learned')
    if 'outer' in levels:
        assert result.results['front']
        assert all(call == ('scheduler',chosen_scheduler) for call in data.calls[2:])
        assert result.results.get('candidate_selector') is None
    data.store.save(planner.project.name,planner.project)
    reopened = data.store.open(planner.project.name)
    assert reopened.get_item(revised.name).to_dict() == revised.to_dict()
    assert reopened.get_item(data.intent.name).to_dict() == original
    assert reopened.get_item(data.entry.name).to_dict() == model


def test_unknown_instrument_selects_its_declared_baseline_without_core_changes(selection):
    from mission_planner.domain import EngineSpec
    data = selection; data.intent.scenario.scenario = 'laboratory'
    class LaboratoryScheduler:
        spec = EngineSpec(name='bench', kind='scheduler', plugin_id='bench', plugin_version='1.0',
                          implementation_digest='b'*64, scenarios=['laboratory'])
        def plan(self, intent):
            data.calls.append(('scheduler','bench'))
            return ScheduleCandidate(name='bench', scenario=intent.scenario.clone(), goals=intent.goals.clone())
        def check(self, schedule, *, twin=None, dynamics=True, revalidate_block_configuration=False):
            return schedule.clone()
        def repair(self, schedule, feedback):
            return schedule.clone()
    class LaboratoryOuter:
        spec = EngineSpec(name='bench-search', kind='outer', plugin_id='bench-search', plugin_version='1.0',
                          implementation_digest='c'*64, scenarios=['laboratory'], capabilities={
                              'optimizer_modes': {'pareto': {'type':'object', 'properties': {
                                  'generations': {'type':'integer'}, 'population': {'type':'integer'}},
                                  'additionalProperties':False}}})
        def optimize(self, *args, **kwargs):
            data.calls.append(('outer','bench-search'))
            return {'fixture': True, 'front': [], 'objective_units': {'duration':'s'},
                    'evaluation_count': 0, 'feasible_count': 0}
    for engine in (LaboratoryScheduler(), LaboratoryOuter()): data.planner.registry.register(engine)
    before = data.intent.to_dict()
    revised = data.switch(data.planner, data.intent, name='bench-copy', scheduler='bench', outer='bench-search')
    data.planner.schedule(revised)
    data.planner.optimize(revised, variables=[{'kind':'duration','goal_id':'sample','bounds':[1.,2.]}], generations=1, population=4)
    assert data.calls == [('scheduler','bench'),('outer','bench-search')]
    assert data.intent.to_dict() == before and revised.scenario.config == data.intent.scenario.config
