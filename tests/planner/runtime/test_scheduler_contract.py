"""Ошибки внешнего L2 отклоняются до сохранения и не портят исходный проект."""
from types import SimpleNamespace

import pytest

from tests.planner.runtime.test_scheduler_twin_binding import BoundScheduler, context
from planner.runtime.registry import EngineRegistry
from planner.runtime.engines.scheduling import scheduler_contract
from planner.domain.plans import schedule_hash
from planner.errors import PlannerError
from planner.plugins.scheduler.checker import check_schedule


@pytest.mark.parametrize('method', ['plan', 'check', 'repair', 'with_twin'])
def test_missing_method_rejected_at_registration(method):
    engine = BoundScheduler()
    setattr(engine, method, None)
    registry = EngineRegistry(plugins=())
    with pytest.raises(PlannerError, match='SCHEDULER_CONTRACT_INVALID'):
        registry.register(engine)
    assert registry.engines == {}


def test_declared_window_requires_accepting_window_arguments():
    engine = BoundScheduler()
    engine.spec.capabilities['local_window'] = True
    with pytest.raises(PlannerError, match='SCHEDULER_CONTRACT_INVALID'):
        scheduler_contract(engine)


@pytest.mark.parametrize('capabilities', [{'local_quantum': True}, {'physical_checks': 'false'}])
def test_contradictory_or_untyped_capabilities_rejected(capabilities):
    engine = BoundScheduler()
    engine.spec.capabilities.update(capabilities)
    with pytest.raises(PlannerError, match='SCHEDULER_CONTRACT_INVALID'):
        scheduler_contract(engine)


@pytest.mark.parametrize('damage', ['wrong_type', 'false_certificate', 'mutate_then_fail'])
def test_bad_plan_does_not_change_project(damage):
    planner, intent, _, engine = context()
    before = planner.project.to_dict()
    def plan(source):
        source.scenario.horizon_s = 123.
        if damage == 'mutate_then_fail':
            raise PlannerError('EXTERNAL_FAILED', 'Расчёт оборвался')
        if damage == 'wrong_type':
            return SimpleNamespace(status='FEASIBLE')
        from tests.planner.runtime.test_external_twin_check import schedule
        result = schedule()
        result.status = 'FEASIBLE'
        return result
    engine.plan = plan
    response = planner.schedule(intent, raise_on_error=False)
    assert not response.ok
    assert planner.project.to_dict() == before


@pytest.mark.parametrize('revalidate', [False, True])
def test_check_cannot_silently_move_actions_even_with_new_certificate(revalidate):
    planner, intent, _, engine = context()
    plan = planner.schedule(intent)
    before = plan.to_dict()
    def changed(source, *, twin, **options):
        source.actions[0].start_s = 1.
        return check_schedule(source, dynamics=True, twin=twin)
    engine.check = changed
    response = planner.check(plan, revalidate_block_configuration=revalidate, raise_on_error=False)
    assert not response.ok and '1128_SCHEDULER_CHECK_CHANGED' in response.error
    assert plan.to_dict() == before


@pytest.mark.parametrize('protected', ['locked', 'past'])
def test_repair_cannot_change_protected_action(protected):
    planner, intent, _, engine = context()
    plan = planner.schedule(intent).clone()
    if protected == 'locked':
        plan.actions[0].locked = True
    else:
        plan.scenario.config['past_until_s'] = 1.
    before = plan.to_dict()
    def repair(source, feedback):
        source.actions[0].start_s = 1.
        source.checked_hash = schedule_hash(source)
        return source
    engine.repair = repair
    response = planner.repair(plan, raise_on_error=False)
    assert not response.ok and '1133_SCHEDULER_PROTECTED_CHANGED' in response.error
    assert plan.to_dict() == before


def test_public_structural_check_works_without_installed_twin():
    planner, intent, _, engine = context()
    engine.spec.capabilities['physical_checks'] = False
    intent.scenario.profile.twin = ''
    from tests.planner.runtime.test_external_twin_check import schedule
    plan = schedule()
    plan.scenario = intent.scenario.clone()
    engine.check = lambda source, **options: check_schedule(source, dynamics=False)
    checked = planner.check(plan)
    assert checked.status == 'FEASIBLE'
    assert checked.diagnostics['check_level'] == 'structure'
