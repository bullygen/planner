"""Границы расширения: неизвестный прибор, общий MSB шаг и сохранённые изменения."""
from pathlib import Path

import pytest
from msb_arch import Super

from planner.runtime.extensions import ApplicationPlugin, validate_plugins
from planner import MissionPlanner
from planner.runtime.registry import EngineRegistry
from planner.domain import MissionProject
from planner.domain.mission.decision_changes import decision_changes
from planner.domain.plans import schedule_hash
from planner.errors import PlannerError
from planner.ports.operation import object_schema
from planner.ports.tasks import ProjectTask
from tests.fixtures.measurement_engines import setup


class ReadFixture(ProjectTask):
    TASK = 'fixture_read'
    READ_ONLY = True
    PARAMETERS_SCHEMA = object_schema({'value': {'type': 'integer'}}, required=('value',))
    RESULT_TYPES = (dict,)

    def run_missionproject(self, obj, attributes):
        return {'name': obj.name, 'value': attributes['value']}


def test_extension_adds_task_without_new_msb_operation_or_builtin_engines():
    plugin = ApplicationPlugin(name='test.lab', tasks=(ReadFixture,))
    planner = MissionPlanner(MissionProject(name='lab'), registry=EngineRegistry(plugins=(plugin,)))
    assert planner.registry.engines == {}
    assert not issubclass(ReadFixture, Super)
    assert 'fixture_read' not in planner.describe_operations()
    assert 'fixture_read' in planner.get_catalogue()['public_operations']
    assert 'antenna_report' not in planner.describe_operations()
    assert planner.run_task(planner.project, task='fixture_read', value=17) == {'name': 'lab', 'value': 17}
    assert planner.registry.describe_tasks()['fixture_read']['read_only'] is True
    with pytest.raises(PlannerError, match='PLUGIN_TASK_DUPLICATE'):
        validate_plugins((plugin, ApplicationPlugin(name='duplicate', tasks=(ReadFixture,))))


def test_catalogue_and_dispatch_share_the_registered_task_schema(monkeypatch):
    plugin = ApplicationPlugin(name='test.lab', tasks=(ReadFixture,))
    with MissionPlanner(MissionProject(name='lab'), plugins=(plugin,)) as planner:
        monkeypatch.setattr(ReadFixture, 'PARAMETERS_SCHEMA', object_schema({'value': {'type': 'string'}}))
        view = planner.get_catalogue()
        task = view['tasks']['fixture_read']['parameters_schema']
        contract = view['public_operations']['fixture_read']['parameters_schema']
        assert task == contract and task['properties']['value']['type'] == 'integer'
        task['properties'].clear()
        assert 'value' in contract['properties']
        assert planner.run_task(planner.project, task='fixture_read', value=17)['value'] == 17
    with MissionPlanner(MissionProject(name='updated'), plugins=(plugin,)) as current:
        assert current.run_task(current.project, task='fixture_read', value='new')['value'] == 'new'
        assert not current.run_task(current.project, task='fixture_read', value=17, raise_on_error=False).ok


def test_new_instrument_id_roundtrips_and_unsupported_engine_is_rejected():
    planner, intent = setup()
    snapshot = intent.snapshot.clone()
    snapshot.domain = 'laboratory.detector'
    assert type(snapshot).from_dict(snapshot.to_dict()).domain == 'laboratory.detector'
    with pytest.raises(PlannerError, match='ENGINE_DOMAIN_MISMATCH'):
        planner.registry.resolve('twin', snapshot)


def test_changed_fields_use_actions_not_echoed_decisions_and_keep_null_distinct():
    planner, intent = setup()
    plan = planner.registry.get('scheduler', 'gds').plan(intent)
    action = plan.actions[0]
    intent.decisions = {'preferred_starts_s': {action.goal_id: action.start_s+3},
                        'nullable': None, 'nested': {'changed': 1}}
    plan.repaired_decisions = {'preferred_starts_s': {action.goal_id: action.start_s+3},
                              'nested': {'changed': 2}, 'added': None}
    intent.provenance['decision_variables'] = [{'kind': 'config', 'path': ['coefficient']}]
    intent.snapshot.config['coefficient'] = 3
    plan.snapshot.config['coefficient'] = 4
    report = decision_changes(intent, plan)
    rows = {tuple(row['path']): row for row in report['entries']}
    start = rows['decisions', 'preferred_starts_s', action.goal_id]
    assert start['after'] == action.start_s and start['before'] == action.start_s+3
    assert start['unit'] == 's'
    assert rows['decisions', 'nullable']['before_present'] and not rows['decisions', 'nullable']['after_present']
    assert rows['decisions', 'added']['after_present'] and rows['decisions', 'added']['after'] is None
    assert rows['snapshot', 'config', 'coefficient']['after'] == 4
    assert report['schedule_hash'] == schedule_hash(plan)


def test_decision_report_compares_opaque_instrument_parameters():
    """Новый прибор не добавляет свои ключи в общий domain для отчёта L1/L2."""
    planner, intent = setup()
    plan = planner.registry.get('scheduler', 'gds').plan(intent)
    from planner.domain import ObservationGoal
    action = plan.actions[0]
    intent.goals.add(ObservationGoal(name=action.goal_id, kind=action.kind,
        target_id=action.target_id, duration_s=action.duration_s, resources=action.resources))
    goal = intent.goals.get(action.goal_id)
    goal.parameters['instrument_setting'] = {'voltage': 1., 'mode': 'A'}
    action.parameters['instrument_setting'] = {'voltage': 2., 'mode': 'A'}
    rows = decision_changes(intent, plan)['entries']
    changed = next(row for row in rows if row['path'] == ['goals', goal.name, 'parameters', 'instrument_setting', 'voltage'])
    assert changed['before'] == 1. and changed['after'] == 2. and changed['unit'] is None
    assert changed['action_ids'] == [action.name]
    assert not any(row['path'][-1] == 'mode' for row in rows)


def test_evaluate_saves_deterministic_decision_comparison():
    planner, intent = setup()
    intent.decisions = {'preferred_starts_s': {'g0': 3.}}
    first = planner.evaluate(intent)
    second = planner.evaluate(intent)
    assert first.name == second.name
    assert first.provenance['decision_changes']['entries']
    assert first.provenance['decision_changes'] == second.provenance['decision_changes']


def test_engine_descriptions_do_not_load_builtin_registration():
    """Read GDS and L1 capabilities without registering all other engines."""
    import subprocess
    import sys
    import planner

    script = """
import sys
sys.path.insert(0, sys.argv[1])
from planner.ports.schema import finite_number
assert finite_number(0) and not finite_number(10**400)
assert 'jsonschema' not in sys.modules and 'referencing' not in sys.modules
from planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler
spec = GdsScheduler().spec
assert spec.plugin_id == 'gds' and spec.implementation_digest
assert 'planner.runtime.registry' not in sys.modules
assert 'planner.runtime.provenance' not in sys.modules
from types import SimpleNamespace
from planner.runtime.registry import EngineRegistry
from planner.domain import EngineSpec
custom = EngineSpec(name='lab', kind='outer', plugin_id='lab', plugin_version='1', implementation_digest='fixture',
                    domains=['lab'], capabilities={'optimizer_modes': {'pareto': {'type': 'object'}}})
registry = EngineRegistry(plugins=())
registry.register(SimpleNamespace(spec=custom, optimize=lambda: None))
registry.close()
assert 'planner.runtime.provenance' not in sys.modules
from planner.plugins.outer.optimization.nsga import OuterOptimizer
optimizer = OuterOptimizer()
assert optimizer.spec.plugin_id == 'nsga' and 'roll' in optimizer.decision_handlers
assert 'planner.plugins.builtin' not in sys.modules
"""
    subprocess.run([sys.executable, "-I", "-c", script, str(Path(planner.__file__).parents[1])], check=True)


def test_builtin_computation_levels_and_experiment_operations_are_registered():
    with MissionPlanner(MissionProject(name='levels')) as planner:
        for kind, name in [('outer', 'nsga'), ('scheduler', 'gds'), ('twin', 'antenna'),
                           ('observation', 'eop'), ('science', 'fisher')]:
            assert planner.registry.get(kind, name).spec.plugin_id == name
        catalogue = planner.get_catalogue()
        assert {'train', 'benchmark', 'propose'} <= catalogue['public_operations'].keys()
        assert {'compile_experiment_system', 'evaluate_experiment_system'} <= catalogue['tasks'].keys()


@pytest.mark.parametrize('missing', ['soap_adapter', 'gds', 'pymoo,astropy_healpix,skimage'])
def test_builtin_engines_do_not_require_unrelated_model_packages(missing):
    """Start a clean interpreter so already imported providers cannot mask a dependency."""
    import subprocess
    import sys
    import planner

    script = """
import sys
sys.path[:0] = [sys.argv[1], '.']
missing = sys.argv[2].split(',')
for name in missing:
    sys.modules[name] = None
from planner import MissionPlanner
from planner.domain import MissionProject
from planner.errors import PlannerError
from planner.runtime.provenance import software_manifest
from tests.fixtures.antenna import demo_intent

with MissionPlanner(MissionProject(name='ground')) as planner:
    registry = planner.registry
    assert registry.get('twin', 'antenna').spec.plugin_id == 'antenna'
    info = planner.get_catalogue()['providers']['aps.builtin']
    assert info['status'] == 'partial' and set(info['missing_modules']) == set(missing)
    snapshot = software_manifest(planner=planner)
    if 'soap_adapter' in missing:
        assert snapshot['plugin_inputs']['aps.builtin']['soap_active'] is None
        with registry.get('twin', 'system').candidate_checks():
            assert sys.modules['soap_adapter'] is None
        try:
            registry.get('twin', 'soap')
        except PlannerError as error:
            assert error.code == '0376_ENGINE_UNAVAILABLE' and 'asc-soap-adapter' in str(error)
        else:
            raise AssertionError('The absent SOAP adapter was registered')
    else:
        assert registry.get('twin', 'soap').spec.plugin_id == 'soap'
    if 'gds' in missing:
        assert ('scheduler', 'gds') not in registry.engines
    else:
        schedule = planner.schedule(demo_intent(scan_count=1))
        assert schedule.status == 'FEASIBLE'
        result = planner.simulate(schedule)
        assert result.success and len(result.executed_actions) == 1
"""
    subprocess.run([sys.executable, '-I', '-c', script, str(Path(planner.__file__).parents[1]), missing], check=True)


def test_physics_plugins_take_a_model_independently_of_the_project():
    import re
    from tests.fixtures.antenna import demo_intent

    library = Path(__file__).parents[3] / 'src/planner'
    embedded = re.compile(r'scenario|сценар|\bS0[1-9]\b|tutorials[./]', re.I)
    assert not [p for p in library.rglob('*') if p.suffix in {'.py', '.json'} and embedded.search(p.name + '\n' + p.read_text())]
    intent = demo_intent()
    assert intent.snapshot.domain == 'antennaarray'
    assert intent.to_dict()['snapshot']['domain'] == 'antennaarray'
    assert type(intent).from_dict(intent.to_dict()).snapshot.to_dict() == intent.snapshot.to_dict()
