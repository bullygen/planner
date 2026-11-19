"""User-authored MSB graphs replace per-experiment Python workflow callbacks."""

import json

import pytest
from aps_app.jobs import scenario_runner

from planner.domain import DataProduct, EngineProfile, PipelineDefinition
from planner.errors import PlannerError

from planner.integration import PlannerOperation


class Scale(PlannerOperation):
    OPERATION = 'laboratory__scale'

    def _laboratory__scale_dataproduct(self, obj, attributes):
        if attributes['factor'] == 0:
            raise PlannerError('LAB_INVALID_FACTOR', 'Нулевой коэффициент запрещён моделью')
        return self.keep(DataProduct(name='scaled', format_id='lab-1.0',
                                     data={'value': obj.data['value'] * attributes['factor']}))


def graph(steps):
    return PipelineDefinition(name='experiment', profile=EngineProfile(name='explicit-inputs'), steps=steps)


def test_cli_uses_same_arguments_for_any_domain_without_factory_registration(tmp_path, monkeypatch, capsys):
    from aps_app.adapters.cli import main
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
    from planner.storage.local_project_store import ProjectStore
    receipt = scenario_runner.run('user-experiment', data_root=tmp_path / 'data', project_id='lab',
        source=DataProduct(name='source', format_id='lab-1.0', data={'value': 7}),
        definition=graph({'read': {'operation': 'inspect', 'obj': '@input', 'get': 'data'}}))
    assert receipt['status'] == 'COMPLETE' and len(receipt['jobs']) == 1
    result = ProjectStore(tmp_path / 'data').open('lab').get_item(receipt['result_name'])
    assert result.data['steps']['read']['output']['value'] == {'value': 7}
