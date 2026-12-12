"""Factories reuse declarations, never mutable project/run state or a live Manipulator."""
import gc
from weakref import ref

import pytest

from planner import MissionPlanner
from planner.runtime.registry import EngineRegistry
from planner.domain import EngineSpec, MissionProject, TimeWindow
from planner.errors import PlannerError
from planner.integration import ApplicationPlugin, EngineContext, EngineFactory


class CounterTwin:
    def __init__(self, context):
        self.context = context
        self.calls = []
        self.closed = False
        self.spec = EngineSpec(name='counter', kind='twin', plugin_id='counter', plugin_version='1',
            scenarios=['laboratory'], implementation_digest='1'*64)

    def close(self):
        self.closed = True


def factory(context):
    return CounterTwin(context)


def test_two_project_runs_receive_distinct_factory_instances_and_contexts(tmp_path):
    plugin = ApplicationPlugin(name='laboratory', engine_factories=(EngineFactory('twin', 'counter', factory),))
    first = MissionPlanner(MissionProject(name='one'), plugins=(plugin,), run_directory=tmp_path/'one')
    a = first.registry.get('twin', 'counter');a.calls.append('first run')
    second = MissionPlanner(MissionProject(name='two'), registry=first.registry, run_directory=tmp_path/'two')
    b = second.registry.get('twin', 'counter')
    assert b is not a and b.calls == [] and a.calls == ['first run']
    assert a.context.project_id == 'one' and b.context.project_id == 'two'
    assert a.context.registry is first.registry and b.context.registry is second.registry
    assert a.context.run_directory == tmp_path/'one' and b.context.run_directory == tmp_path/'two'
    first.close()
    assert a.closed and not b.closed
    assert second.registry.get('twin','counter') is b


def test_context_dispatches_through_msb_without_owning_the_planner():
    plugin = ApplicationPlugin(name='laboratory', engine_factories=(EngineFactory('twin','counter',factory),))
    planner = MissionPlanner(MissionProject(name='lifetime'), plugins=(plugin,))
    context = planner.registry.get('twin','counter').context
    window = TimeWindow(name='window', start_s=2., end_s=3.)
    planner.project.add_item(window)
    value = context.invoke('inspect', window, get='start_s')
    assert value == 2.
    owner = ref(planner)
    del planner
    gc.collect()
    assert owner() is None
    with pytest.raises(PlannerError, match='ENGINE_CONTEXT_CLOSED'):
        context.invoke('inspect', window, get='start_s')


def test_singleton_return_is_rejected_even_after_the_first_context_closes():
    first_context = EngineContext(project=MissionProject(name='one'))
    instance = CounterTwin(first_context)
    declaration = EngineFactory('twin','counter',lambda context: instance)
    first = EngineRegistry(plugins=(), context=first_context)
    first.register_factory(declaration)
    first_context.close()
    second = EngineRegistry(plugins=(), context=EngineContext(project=MissionProject(name='two')))
    with pytest.raises(PlannerError, match='ENGINE_FACTORY_SHARED_INSTANCE'):
        second.register_factory(declaration)
    assert not second.engines


def test_legacy_explicit_instances_are_copied_instead_of_shared():
    class Legacy:
        def __init__(self):
            self.values=[]
            self.spec=EngineSpec(name='legacy',kind='twin',plugin_id='legacy',scenarios=['laboratory'],
                                 plugin_version='1', implementation_digest='1'*64)
    template=EngineRegistry(plugins=());engine=Legacy();template.register(engine)
    first=MissionPlanner(MissionProject(name='one'),registry=template)
    second=MissionPlanner(MissionProject(name='two'),registry=template)
    first.registry.get('twin','legacy').values.append(1)
    assert not second.registry.get('twin','legacy').values and not engine.values


def test_uncopyable_legacy_state_requires_a_factory():
    from threading import Lock
    class Legacy:
        spec=EngineSpec(name='locked',kind='twin',plugin_id='locked',scenarios=['laboratory'],
                        plugin_version='1', implementation_digest='1'*64)
        def __init__(self):self.lock=Lock()
    template=EngineRegistry(plugins=());template.register(Legacy())
    with pytest.raises(PlannerError,match='ENGINE_FACTORY_REQUIRED'):
        MissionPlanner(MissionProject(name='one'),registry=template)


def test_factory_identity_mismatch_is_rejected_before_registration():
    registry=EngineRegistry(plugins=())
    with pytest.raises(PlannerError,match='ENGINE_FACTORY_RESULT_INVALID'):
        registry.register_factory(EngineFactory('twin','wrong',factory))
    assert not registry.engines

    from dataclasses import replace

    from planner.operations.contracts import planning_contracts
    from planner.operations.workflow import Configure
    created = []
    def recording_factory(context):
        engine = CounterTwin(context)
        created.append(engine)
        return engine
    contract = next(item for item in planning_contracts() if item.operation == 'configure')
    incompatible = replace(contract, provider_id='broken', provider_version='0.1.0',
                           contract_version='unsupported')
    plugin = ApplicationPlugin(name='broken',
        engine_factories=(EngineFactory('twin', 'counter', recording_factory),),
        operations=((Configure, incompatible),))
    with pytest.raises(PlannerError, match='OPERATION_CONTRACT_MISMATCH'):
        MissionPlanner(MissionProject(name='bad-registration'), plugins=(plugin,))
    assert created and created[0].closed


def test_notebook_factory_has_code_identity_without_pretending_to_be_installed():
    from types import FunctionType
    notebook_factory = FunctionType(factory.__code__.replace(co_filename='<notebook>'), globals())
    declaration = EngineFactory('twin', 'counter', notebook_factory)
    registry = EngineRegistry(plugins=())
    registry.register_factory(declaration)
    identity = declaration.provenance()['implementation']
    assert identity['origin'] == 'notebook' and identity['worker_installation_required']
    assert len(identity['code']) == 64


def test_function_engine_checks_current_project_control_and_close():
    from planner.integration import Module, plugin
    stopped = False

    class StopRequested(BaseException):
        pass

    def check():
        if stopped:
            raise StopRequested()

    def numerical_function(source, context):
        raise AssertionError('Control binding does not execute the model')

    module = Module('controlled', 'L3', numerical_function, ('laboratory',))
    planner = MissionPlanner(MissionProject(name='controlled'), plugins=(plugin(module),), control=check)
    engine = planner.registry.get('twin', module.name)
    engine.check_control()
    stopped = True
    with pytest.raises(StopRequested):
        engine.check_control()
    planner.control = None
    engine.check_control()
    planner.control = check
    with pytest.raises(StopRequested):
        planner.engine_context.check()
    stopped = False
    planner.close()
    with pytest.raises(PlannerError, match='ENGINE_CONTEXT_CLOSED'):
        engine.check_control()


def test_manifest_releases_only_its_own_engines(monkeypatch):
    from planner.runtime import extensions
    from planner.runtime.provenance import software_manifest

    created = []

    def make(context):
        created.append(CounterTwin(context))
        return created[-1]

    def inputs(*, data_root):
        if data_root == 'broken':
            raise ValueError('missing input')
        return data_root

    plugin = ApplicationPlugin(name='laboratory', provenance_inputs=inputs,
                               engine_factories=(EngineFactory('twin', 'counter', make),))
    monkeypatch.setattr(extensions, 'installed_plugins', lambda: (plugin,))
    with MissionPlanner(MissionProject(name='lab'), plugins=(plugin,)) as planner:
        assert planner.engine_context.software_manifest()['engines'][0]['spec']['plugin_id'] == 'counter'
        assert len(created) == 1 and not created[0].closed
        assert software_manifest(data_root='standalone')['plugin_inputs'] == {'laboratory': 'standalone'}
        with pytest.raises(ValueError, match='missing input'):
            software_manifest(data_root='broken')
        assert len(created) == 3
        assert [engine.closed for engine in created] == [False, True, True]
        assert [engine.context.cancelled() for engine in created] == [False, True, True]
