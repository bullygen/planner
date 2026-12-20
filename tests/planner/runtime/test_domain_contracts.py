"""Общие MSB-контракты проверяются на вымышленном приборе, без научных расчётов."""

import ast
from pathlib import Path

import pytest

from planner.runtime.extensions import ApplicationPlugin
from planner import MissionPlanner
from planner.domain import DataProduct, EngineProfile, MissionProject, ModelSnapshot
from planner.domain.content import content_identity
from planner.domain.rules.goal_references import rebind_goal_parameters
from planner.errors import PlannerError
from planner.ports.tasks import project_task
from planner.ports.operation import object_schema
from planner.storage.local_project_store import ProjectStore
from planner.storage.payloads import externalize, hydrate


def test_new_data_format_uses_same_msb_type_and_task_dispatch():
    @project_task('normalize_test_data', (DataProduct,), (DataProduct,),
        input_format_variants={'DataProduct': ('laboratory-readings-1.0',)},
        parameters_schema=object_schema({'scale': {'type': 'number', 'exclusiveMinimum': 0}}, required=('scale',)))
    def Normalize(task, obj, attributes):
        result = obj.clone()
        result.data['readings'] = [value / attributes['scale'] for value in obj.data['readings']]
        return task.keep(result)

    product = DataProduct(name='input', format_id='laboratory-readings-1.0',
        data={'readings': [4., 8.]}, data_schema={'type': 'object', 'required': ['readings'],
        'properties': {'readings': {'type': 'array', 'items': {'type': 'number'}}}})
    planner = MissionPlanner(MissionProject(name='generic'),
        plugins=(ApplicationPlugin(name='test', tasks=(Normalize,)),))
    planner.project.add_item(product)
    result = planner.run_task(product, task=Normalize.name, scale=2.)
    assert type(result) is DataProduct and result.data['readings'] == [2., 4.]
    assert product.data['readings'] == [4., 8.]
    assert DataProduct.from_dict(result.to_dict()).to_dict() == result.to_dict()
    assert planner.get_catalogue()['public_operations'][Normalize.name]['input_format_variants'] == {
        'DataProduct': ('laboratory-readings-1.0',)}
    with pytest.raises(ValueError):
        DataProduct(name='bad', format_id='laboratory-readings-1.0', data={'readings': ['bad']}, data_schema=product.data_schema)
    with pytest.raises(ValueError):
        DataProduct(name='external-schema', format_id='test', data_schema={'$ref': 'https://invalid.example/schema'})


def test_function_tasks_publish_and_read_through_run_task(tmp_path):
    from runpy import run_path
    from planner.runtime.source_version import registry_manifest

    @project_task('sample', (MissionProject,), (DataProduct,))
    def sample(context, obj, attributes):
        return context.keep(DataProduct(name='sample', format_id='sample', data={'reading': 42}))

    module = tmp_path / 'measure.py'
    module.write_text("""from planner.domain import DataProduct
from planner.ports.tasks import project_task

@project_task('read', (DataProduct,), (dict,), read_only=True)
def read(context, obj, attributes):
    return {'reading': obj.data['reading']}
""")
    read = run_path(str(module))['read']
    plugin = ApplicationPlugin(name='lab', tasks=(sample, read))
    with MissionPlanner(MissionProject(name='lab'), plugins=(plugin,)) as planner:
        result = planner.run_task(planner.project, task='sample')
        assert planner.run_task(result, task='read') == {'reading': 42}
        assert planner.get_catalogue()['public_operations']['read']['side_effect_class'] == 'read'
        before = registry_manifest(planner.registry)['providers']['lab']['tasks']
        module.write_text(module.read_text().replace("obj.data['reading']", "0"))
        after = registry_manifest(planner.registry)['providers']['lab']['tasks']
        assert before['sample'] == after['sample']
        assert before['read'] != after['read']


def test_reference_declarations_do_not_depend_on_instrument_name():
    scene = ModelSnapshot(name='generic', domain='laboratory', epoch_utc='2026-01-01T00:00:00Z',
        horizon_s=10., time_quantum_s=1., profile=EngineProfile(name='explicit'),
        goal_reference_fields={'predecessor': 'one', 'companions': 'many'})
    parameters = {'predecessor': 'a', 'companions': ['a', 'external'], 'label': 'a', 'nested': {'predecessor': 'a'}}
    result = rebind_goal_parameters(parameters, {'a': 'block:a'}, scene)
    assert result == dict(parameters, predecessor='block:a', companions=['block:a', 'external'])
    assert parameters['predecessor'] == 'a'
    assert scene.profile.twin == scene.profile.observation == scene.profile.science == ''
    assert scene.frame == ''
    with pytest.raises(PlannerError, match='BLOCK_GOAL_REFERENCE_INVALID'):
        rebind_goal_parameters({'predecessor': 3}, {}, scene)


def test_content_identity_survives_externalization_without_snapshot_names(tmp_path):
    store = ProjectStore(tmp_path)
    project = store.create('generic')
    product = DataProduct(name='version', format_id='laboratory-1.0', data={
        'content_fields': ['readings'], 'readings': [{'value': 3.}], 'calibration_id': 'explicit'})
    inline = content_identity(product.to_dict())
    stored = externalize(product, store, project.name, threshold_bytes=0)
    assert stored.data['readings'] == []
    assert content_identity(stored.to_dict()) == inline
    restored = hydrate(stored, store, project.name)
    assert restored.data == product.data
    assert content_identity(restored.to_dict()) == inline
    stored.data['readings'] = [{'value': 4.}]
    with pytest.raises(PlannerError, match='PAYLOAD_CONTENT_MISMATCH'):
        content_identity(stored.to_dict())


def serialized_condition_group(path, tree, node):
    """Точное исключение для сохранённой категории условий, не имени модели.

    Существующие программы используют ключ spacecraft в фиксированной группе.
    Он не выбирает сценарий или вычислитель; любое его использование вне
    объявления GROUPS по-прежнему запрещено в общей предметной модели.
    """
    return (path.name == 'observation_conditions.py' and node.value == 'spacecraft'
            and any(isinstance(statement, ast.Assign)
                    and len(statement.targets) == 1 and isinstance(statement.targets[0], ast.Name)
                    and statement.targets[0].id == 'GROUPS' and isinstance(statement.value, ast.Tuple)
                    and node in statement.value.elts for statement in tree.body))


def test_common_domain_does_not_name_builtin_domains_or_import_their_models():
    root = Path(__file__).parents[3] / 'src/planner'
    names = {'antennaarray', 'spacecraft', 'svlbi', 'station_id', 'antenna_execution', 'spectral_survey'}
    models = ('physics.antenna', 'physics.astrometry.icrf3', 'plugins.twin.spacecraft.soap_adapter')
    for folder in ('domain', 'operations', 'storage', 'ports'):
        forbidden = names | {'antenna', 'eop', 'fisher', 'ICRF'} if folder == 'domain' else names
        paths = list((root / folder).rglob('*.py'))
        assert paths, folder
        for path in paths:
            tree = ast.parse(path.read_text())
            for node in ast.walk(tree):
                if isinstance(node, (ast.Import, ast.ImportFrom)):
                    prefix = node.module + '.' if isinstance(node, ast.ImportFrom) and node.module else ''
                    for alias in node.names:
                        module = (prefix + alias.name).removeprefix('planner.')
                        assert not any(name in module for name in models), (path, module)
                        if folder == 'domain':
                            assert not module.startswith(('plugins.', 'domains.')), (path, module)
                if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value in forbidden:
                    assert serialized_condition_group(path, tree, node), path


def test_condition_selector_is_opaque_to_common_domain():
    from planner.domain import Action, ConstraintSpec
    from planner.domain.simulation.routine_conditions import condition_spec, sample_value

    rule = ConstraintSpec(name='temperature', kind='hard', expression={
        'kind': 'formula', 'source': 'temperature > 300', 'state_source': 'laboratory_sensor',
        'state_selector': {'channel': 'detector-7'}, 'state_fields': {'temperature': 'measured_k'}},
        units={'temperature': 'K'})
    action = Action(name='read', goal_id='read', kind='measurement', target_id='sample', start_s=0., duration_s=1.)
    result, context = sample_value(condition_spec(rule), action, {'time_s': 0., 'values': {'measured_k': 301.}, 'units': {'measured_k': 'K'}})
    assert result and context == {'temperature': 301.}


def test_schema_properties_are_not_treated_as_payload_instructions(tmp_path):
    from planner.domain import RoutineDefinition
    from planner.storage.payloads import externalize, hydrate
    schema = {'type': 'object', 'properties': {'content_fields': {'const': ['readings']},
              'readings': {'type': 'array', 'items': {'type': 'number'}}}}
    product = DataProduct(name='input', format_id='laboratory-1.0', data_schema=schema,
        data={'content_fields': ['readings'], 'readings': [3., 4.]})
    routine = RoutineDefinition(name='procedure', kind='measurement', parameters_schema=schema)
    store = ProjectStore(tmp_path)
    project = store.create('generic')
    for entity in (product, routine):
        expected = content_identity(entity.to_dict())
        stored = externalize(entity, store, project.name, threshold_bytes=0)
        assert content_identity(stored.to_dict()) == expected
        assert hydrate(stored, store, project.name).to_dict() == entity.to_dict()
