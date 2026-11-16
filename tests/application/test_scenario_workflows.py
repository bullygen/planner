"""User-authored MSB graphs replace per-experiment Python workflow callbacks."""

import json
from dataclasses import replace

import pytest

from mission_planner.app.manipulator import MissionPlanner
from mission_planner.app.pipelines import validate_pipeline
from mission_planner.app import scenario_runner
from mission_planner.domain import DataProduct, EngineProfile, MissionProject, PipelineDefinition
from mission_planner.errors import PlannerError
from mission_planner.integration import ApplicationPlugin, OperationDescriptor, PlannerOperation, object_schema


class Scale(PlannerOperation):
    OPERATION = 'laboratory__scale'

    def _laboratory__scale_dataproduct(self, obj, attributes):
        if attributes['factor'] == 0:
            raise PlannerError('LAB_INVALID_FACTOR', 'Нулевой коэффициент запрещён моделью')
        return self.keep(DataProduct(name='scaled', format_id='lab-1.0',
                                     data={'value': obj.data['value'] * attributes['factor']}))


CONTRACT = OperationDescriptor(id=Scale.OPERATION, provider_id='laboratory', provider_version='0.1.0',
    role='analysis', input_types=(DataProduct,), result_types=(DataProduct,), execution_kind='worker',
    parameters_schema=object_schema({'factor': {'type': 'number'}}, required=('factor',)))


def graph(steps):
    return PipelineDefinition(name='experiment', profile=EngineProfile(name='explicit-inputs'), steps=steps)


def setup(*, trainer=False):
    project = MissionProject(name='laboratory')
    project.add_item(DataProduct(name='input', format_id='lab-1.0', data={'value': 3}))
    plugin = ApplicationPlugin(name='laboratory', operations=((Scale,
        replace(CONTRACT, execution_kind='trainer') if trainer else CONTRACT),))
    return MissionPlanner(project, plugins=(plugin,))


def test_saved_graph_restores_and_composes_values_without_scenario_code():
    planner = setup()
    original = planner.project.get_item('input').to_dict()
    definition = PipelineDefinition.from_dict(graph({
        'amount': {'operation': 'inspect', 'obj': '@input', 'get': 'data'},
        'scaled': {'operation': Scale.OPERATION, 'obj': '@input', 'factor': '@amount.value'},
        'read': {'operation': 'inspect', 'obj': '@scaled', 'get': 'data'},
    }).to_dict())
    result = planner.run_pipeline(definition, bindings={'input': 'input'})
    assert result.data['status'] == 'COMPLETE'
    assert result.data['steps']['read']['output']['value'] == {'value': 9}
    assert planner.project.get_item('input').to_dict() == original
    output = result.data['steps']['scaled']['output']
    assert planner.project.get_item(output['name']).fingerprint() == output['fingerprint']
    assert result.provenance['definition']['steps'] == definition.steps


def test_failure_skips_dependent_branch_and_preserves_independent_results():
    planner = setup()
    result = planner.run_pipeline(graph({
        'broken': {'operation': Scale.OPERATION, 'obj': '@input', 'factor': 0},
        'dependent': {'operation': 'inspect', 'obj': '@broken', 'get': 'data'},
        'independent': {'operation': Scale.OPERATION, 'obj': '@input', 'factor': 2},
    }), bindings={'input': 'input'})
    rows = result.data['steps']
    assert result.data['status'] == 'FAILED'
    assert [row['status'] for row in rows.values()] == ['FAILED', 'SKIPPED', 'COMPLETE']
    assert 'LAB_INVALID_FACTOR' in rows['broken']['error']
    assert planner.project.get_item(rows['independent']['output']['name']).data == {'value': 6}


@pytest.mark.parametrize('bad,code', [
    ({'operation': Scale.OPERATION, 'obj': '@missing', 'factor': 2}, 'PIPELINE_REFERENCE'),
    ({'operation': Scale.OPERATION, 'obj': '@input', 'factor': 2, 'typo': True}, 'OPERATION_PARAMETERS_INVALID'),
    ({'operation': Scale.OPERATION, 'obj': '@input', 'factor': 'wrong'}, 'OPERATION_PARAMETERS_INVALID'),
    ({'operation': Scale.OPERATION, 'obj': '@input'}, 'OPERATION_PARAMETERS_INVALID'),
    ({'operation': Scale.OPERATION, 'obj': '@input', 'factor': float('nan')}, 'PIPELINE_INVALID'),
    ({'operation': 'save', 'obj': '@input', 'path': '/tmp/should-never-exist'}, 'PIPELINE_OPERATION'),
    ({'operation': 'run_pipeline', 'obj': '@input'}, 'PIPELINE_OPERATION'),
    ({'operation': Scale.OPERATION, 'obj': '@input', 'factor': 1, 'after': 'late'}, 'PIPELINE_CYCLE'),
])
def test_invalid_late_step_is_rejected_before_early_publication(bad, code):
    planner = setup()
    before = planner.project.to_dict()
    definition = graph({'early': {'operation': Scale.OPERATION, 'obj': '@input', 'factor': 2}, 'late': bad})
    with pytest.raises(PlannerError, match=code):
        planner.validate_request('run_pipeline', definition, {'bindings': {'input': 'input'}})
    assert planner.project.to_dict() == before


def test_same_graph_selects_trainer_by_declared_operations():
    planner = setup(trainer=True)
    definition = graph({'trained': {'operation': Scale.OPERATION, 'obj': '@input', 'factor': 2}})
    with pytest.raises(PlannerError, match='PIPELINE_QUEUE'):
        validate_pipeline(planner, definition, bindings={'input': 'input'})
    assert planner.run_training_pipeline(definition, bindings={'input': 'input'}).data['status'] == 'COMPLETE'


def test_cli_uses_same_arguments_for_any_domain_without_factory_registration(tmp_path, monkeypatch, capsys):
    from mission_planner.adapters.cli import main
    path = tmp_path / 'input.json'
    path.write_text(json.dumps(DataProduct(name='source', format_id='new-domain-1.0', data={}).to_dict()))
    calls = []
    def capture(label, **kwargs):
        calls.append((label, kwargs))
        return {'status': 'COMPLETE', 'result_name': 'captured'}
    monkeypatch.setattr(scenario_runner, 'run', capture)
    main(['scenario', 'user-experiment', '--intent', str(path), '--operation', 'inspect',
          '--data-root', str(tmp_path / 'data')])
    assert calls[0][0] == 'user-experiment'
    assert calls[0][1]['source'].format_id == 'new-domain-1.0'
    assert json.loads(capsys.readouterr().out)['result_name'] == 'captured'
    assert not (tmp_path / 'data').exists()
    with pytest.raises(SystemExit) as missing:
        main(['scenario', 'user-experiment', '--data-root', str(tmp_path / 'data')])
    assert missing.value.code == 2 and '--intent' in capsys.readouterr().err
    assert len(calls) == 1 and not (tmp_path / 'data').exists()


def test_invalid_graph_never_creates_project(tmp_path):
    with pytest.raises(PlannerError, match='OPERATION_UNAVAILABLE'):
        scenario_runner.run('user-experiment', data_root=tmp_path / 'absent', project_id='lab',
            source=DataProduct(name='source', format_id='lab-1.0', data={}),
            definition=graph({'bad': {'operation': 'not_installed', 'obj': '@input'}}), plugins=())
    assert not (tmp_path / 'absent').exists()


def test_saved_graph_runs_in_separate_worker_and_survives_reopen(tmp_path):
    from mission_planner.storage.local_project_store import ProjectStore
    receipt = scenario_runner.run('user-experiment', data_root=tmp_path / 'data', project_id='lab',
        source=DataProduct(name='source', format_id='lab-1.0', data={'value': 7}),
        definition=graph({'read': {'operation': 'inspect', 'obj': '@input', 'get': 'data'}}))
    assert receipt['status'] == 'COMPLETE' and len(receipt['jobs']) == 1
    result = ProjectStore(tmp_path / 'data').open('lab').get_item(receipt['result_name'])
    assert result.data['steps']['read']['output']['value'] == {'value': 7}
