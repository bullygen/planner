"""Общие MSB-контракты проверяются на вымышленном приборе, без научных расчётов."""

import ast
from pathlib import Path

import pytest

from mission_planner.app.extensions import ApplicationPlugin
from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import DataProduct, EngineProfile, MissionProject, ScenarioSnapshot
from mission_planner.domain.content import content_identity
from mission_planner.domain.goal_references import rebind_goal_parameters
from mission_planner.errors import PlannerError
from mission_planner.ports.tasks import ScenarioTask
from mission_planner.ports.operation import object_schema
from mission_planner.storage.local_project_store import ProjectStore
from mission_planner.storage.payloads import externalize, hydrate


def test_new_data_format_uses_same_msb_type_and_task_dispatch():
    class Normalize(ScenarioTask):
        TASK = 'normalize_test_data'
        INPUT_FORMATS = {'dataproduct': ('laboratory-readings-1.0',)}
        PARAMETERS_SCHEMA = object_schema({'scale': {'type': 'number', 'exclusiveMinimum': 0}}, required=('scale',))
        RESULT_TYPES = (DataProduct,)

        def run_dataproduct(self, obj, attributes):
            result = obj.clone()
            result.data['readings'] = [value / attributes['scale'] for value in obj.data['readings']]
            return self.keep(result)

    product = DataProduct(name='input', format_id='laboratory-readings-1.0',
        data={'readings': [4., 8.]}, data_schema={'type': 'object', 'required': ['readings'],
        'properties': {'readings': {'type': 'array', 'items': {'type': 'number'}}}})
    planner = MissionPlanner(MissionProject(name='generic'),
        plugins=(ApplicationPlugin(name='test', tasks=(Normalize,)),))
    planner.project.add_item(product)
    result = planner.run_task(product, task=Normalize.TASK, scale=2.)
    assert type(result) is DataProduct and result.data['readings'] == [2., 4.]
    assert product.data['readings'] == [4., 8.]
    assert DataProduct.from_dict(result.to_dict()).to_dict() == result.to_dict()
    assert planner.get_catalogue()['tasks'][Normalize.TASK]['input_formats'] == Normalize.INPUT_FORMATS
    with pytest.raises(ValueError):
        DataProduct(name='bad', format_id='laboratory-readings-1.0', data={'readings': ['bad']}, data_schema=product.data_schema)
    with pytest.raises(ValueError):
        DataProduct(name='external-schema', format_id='test', data_schema={'$ref': 'https://invalid.example/schema'})


def test_reference_declarations_do_not_depend_on_instrument_name():
    scene = ScenarioSnapshot(name='generic', scenario='laboratory', epoch_utc='2026-01-01T00:00:00Z',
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


def test_content_identity_survives_externalization_without_scenario_names(tmp_path):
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


def test_common_domain_does_not_name_builtin_scenarios_or_import_their_models():
    root = Path(__file__).parents[2] / 'src/mission_planner/domain'
    for path in root.glob('*.py'):
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                assert not (node.module or '').startswith(('mission_planner.plugins.', 'mission_planner.scenarios.')), path
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                if serialized_condition_group(path, tree, node):
                    continue
                assert node.value not in {'antennaarray', 'spacecraft', 'svlbi', 'antenna', 'eop', 'fisher', 'ICRF', 'station_id'}, path


def test_condition_selector_is_opaque_to_common_domain():
    from mission_planner.domain import Action, ConstraintSpec
    from mission_planner.domain.routine_conditions import condition_value

    rule = ConstraintSpec(name='temperature', kind='hard', expression={
        'kind': 'formula', 'source': 'temperature > 300', 'state_source': 'laboratory_sensor',
        'state_selector': {'channel': 'detector-7'}, 'state_fields': {'temperature': 'measured_k'}},
        units={'temperature': 'K'})
    action = Action(name='read', goal_id='read', kind='measurement', target_id='sample', start_s=0., duration_s=1.)
    result, context = condition_value(rule, action, {'time_s': 0., 'values': {'measured_k': 301.}, 'units': {'measured_k': 'K'}})
    assert result and context == {'temperature': 301.}


def test_scenario_vocabulary_stays_outside_common_application():
    """Новый прибор не требует новой ветки Python/HTTP/JS в общей части."""
    root = Path(__file__).parents[2] / 'src/mission_planner'
    vocabulary = {'antennaarray', 'spacecraft', 'svlbi', 'station_id', 'antenna_execution', 'spectral_survey'}
    for folder in ('domain', 'operations', 'app', 'adapters', 'storage', 'security', 'ports'):
        for path in (root / folder).rglob('*.py'):
            tree = ast.parse(path.read_text())
            for item in ast.walk(tree):
                if isinstance(item, ast.Constant) and isinstance(item.value, str):
                    if serialized_condition_group(path, tree, item):
                        continue
                    assert item.value not in vocabulary, path
                if isinstance(item, ast.ImportFrom):
                    assert not any(name in (item.module or '') for name in ('physics.antenna', 'physics.icrf', 'plugins.twin.soap_adapter')), path
    for path in (root / 'ui').glob('*'):
        if path.suffix in {'.js', '.html', '.css'}:
            assert not any(word in path.read_text() for word in vocabulary), path
    assert {p.name for p in (root / 'plugins').iterdir() if p.is_dir() and p.name != '__pycache__'} == {'outer', 'scheduler', 'twin', 'science', 'training', 'experiment'}


def test_schema_properties_are_not_treated_as_payload_instructions(tmp_path):
    from mission_planner.domain import RoutineDefinition
    from mission_planner.storage.payloads import externalize, hydrate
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
