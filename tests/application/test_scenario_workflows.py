"""Installed workflow declarations drive common CLI/project behavior without physics."""

import json
import os
from pathlib import Path

import pytest

from mission_planner.app import scenario_runner
from mission_planner.app.extensions import ApplicationPlugin, ExampleTemplate, ScenarioWorkflow, validate_plugins
from mission_planner.app.registry import EngineRegistry
from mission_planner.domain import DataProduct, ScenarioGeneratorConfig
from mission_planner.errors import PlannerError


@pytest.fixture(autouse=True)
def isolated_cli_environment(tmp_path, monkeypatch):
    monkeypatch.setenv('MISSION_PLANNER_DATA', str(tmp_path / 'default-data'))


def product(**kwargs):
    return DataProduct(name='input', format_id='laboratory-input-1.0', data={'literal': True})


def declaration(prepare=None):
    def steps(name, source, operation, attributes, configuration):
        return [(operation or 'run_task', {**attributes, 'task': 'prepare_lab'}),
                ('run_task', {'task': 'inspect_lab', 'configuration': configuration})]
    return ApplicationPlugin(name='laboratory',
        examples={'laboratory': ExampleTemplate(title='Laboratory', factory=product, instruction='Choose inputs')},
        scenario_workflows={'laboratory': ScenarioWorkflow(input_type=DataProduct, prepare=prepare or steps)})


def fake_executor(monkeypatch):
    calls = []
    def execute(store, project_id, operation, object_name, attributes):
        calls.append((operation, object_name, attributes))
        result = DataProduct(name=f'output-{len(calls)}', format_id='laboratory-result-1.0', data={'literal': True})
        store.mutate(project_id, lambda project: project.add_item(result))
        return result, f'job-{len(calls)}'
    monkeypatch.setattr(scenario_runner, 'execute_operation', execute)
    return calls


def test_unknown_domain_runs_declared_steps_and_preserves_source(tmp_path, monkeypatch):
    calls = fake_executor(monkeypatch)
    source = product()
    before = source.to_dict()
    receipt = scenario_runner.run('laboratory', data_root=tmp_path / 'data', project_id='lab', source=source,
        attributes={'compute_budget': {'cpu_count': 1}}, workflow_configuration={'inspection': 2},
        plugins=(declaration(),))
    assert source.to_dict() == before
    assert [call[0] for call in calls] == ['run_task', 'run_task']
    assert calls[1][1] == 'output-1' and calls[1][2]['configuration'] == {'inspection': 2}
    assert receipt['jobs'] == ['job-1', 'job-2'] and receipt['result_name'] == 'output-2'
    assert json.loads(Path(receipt['receipt_path']).read_text()) == receipt


def test_generic_cli_loads_declared_type_without_calling_example(tmp_path, monkeypatch, capsys):
    calls = fake_executor(monkeypatch)
    source = tmp_path / 'input.json'
    source.write_text(json.dumps(product().to_dict()))
    configuration = tmp_path / 'settings.json'
    configuration.write_text('{"inspection":3}')
    scenario_runner.main('laboratory', plugins=(declaration(),), argv=[
        '--intent', str(source), '--workflow-config', str(configuration),
        '--project', 'lab', '--data-root', str(tmp_path / 'data')])
    assert json.loads(capsys.readouterr().out)['result_name'] == 'output-2'
    assert calls[1][2]['configuration'] == {'inspection': 3}


@pytest.mark.parametrize('steps', [[], [('run_task', [])], [('', {})], [('run_task', {'bad': float('nan')})]])
def test_invalid_workflow_never_creates_project_or_job(tmp_path, monkeypatch, steps):
    calls = fake_executor(monkeypatch)
    plugin = declaration(lambda *args: steps)
    with pytest.raises(PlannerError, match='SCENARIO_WORKFLOW_INVALID'):
        scenario_runner.run('laboratory', data_root=tmp_path / 'absent', project_id='lab',
                            source=product(), plugins=(plugin,))
    assert not (tmp_path / 'absent').exists() and not calls


def test_wrong_input_and_missing_training_config_fail_before_mutation(tmp_path):
    with pytest.raises(PlannerError, match='SCENARIO_INPUT'):
        scenario_runner.run('training', data_root=tmp_path / 'absent', project_id='lab', source=product())
    with pytest.raises(PlannerError, match='TRAINING_CONFIGURATION_REQUIRED'):
        scenario_runner.run('training', data_root=tmp_path / 'absent', project_id='lab',
                            source=ScenarioGeneratorConfig(name='generator', config={'literal': True}))
    assert not (tmp_path / 'absent').exists()


def test_training_cli_spelling_and_budget_still_belong_to_training(tmp_path, monkeypatch, capsys):
    from mission_planner.adapters.cli import main
    calls = fake_executor(monkeypatch)
    source = tmp_path / 'input.json'
    source.write_text(json.dumps(ScenarioGeneratorConfig(name='generator', config={'literal': True}).to_dict()))
    configuration = tmp_path / 'configuration.json'
    configuration.write_text('{"literal":true}')
    attributes = tmp_path / 'attributes.json'
    attributes.write_text('{"compute_budget":{"cpu_count":1}}')
    main(['scenario', 'training', '--intent', str(source), '--training-config', str(configuration),
        '--attributes', str(attributes), '--data-root', str(tmp_path / 'data')])
    assert [call[0] for call in calls] == ['dataset', 'train']
    assert calls[0][2]['compute_budget'] == calls[1][2]['compute_budget'] == {'cpu_count': 1}
    assert calls[1][2]['configuration'] == {'literal': True}
    assert json.loads(capsys.readouterr().out)['result_name'] == 'output-2'


@pytest.mark.parametrize('scenario,domain_option', [
    ('antennaarray', None), ('spacecraft', '--soap-root'),
    ('svlbi', '--soap-root'), ('training', '--training-config')])
def test_application_cli_delegates_help_without_creating_data(tmp_path, capsys, scenario, domain_option):
    from mission_planner.adapters.cli import main
    with pytest.raises(SystemExit) as error:
        main(['scenario', scenario, '--help'])
    assert error.value.code == 0
    help_text = capsys.readouterr().out
    assert f'mission-planner scenario {scenario}' in help_text
    assert '--intent' in help_text and '--attributes' in help_text
    if domain_option:
        assert domain_option in help_text
    if scenario == 'antennaarray':
        assert '--soap-root' not in help_text and '--training-config' not in help_text
    assert not (tmp_path / 'default-data').exists()


@pytest.mark.parametrize('location', ['global', 'workflow', 'both', 'environment'])
def test_application_cli_uses_selected_data_root_for_project_and_dependencies(tmp_path, monkeypatch, capsys, location):
    from mission_planner.adapters.cli import main
    selected = tmp_path / 'selected-data'
    args = ['scenario', 'antennaarray', '--options', '{"scan_count":1}']
    if location in ('global', 'both'):
        args = ['--data-root', str(selected if location == 'global' else tmp_path / 'unused'), *args]
    if location in ('workflow', 'both'):
        args += ['--data-root', str(selected)]
    if location == 'environment':
        monkeypatch.setenv('MISSION_PLANNER_DATA', str(selected))
    def capture(scenario, **kwargs):
        assert scenario == 'antennaarray'
        assert kwargs['data_root'].resolve() == selected
        assert os.environ['MISSION_PLANNER_DATA'] == str(selected)
        return {'result_name': 'captured'}
    monkeypatch.setattr(scenario_runner, 'run', capture)
    main(args)
    assert json.loads(capsys.readouterr().out)['result_name'] == 'captured'
    assert not selected.exists()


def test_application_cli_reports_unknown_workflow_without_creating_data(tmp_path, capsys):
    from mission_planner.adapters.cli import main
    with pytest.raises(SystemExit) as error:
        main(['scenario', 'unknown-workflow'])
    assert error.value.code == 2
    assert 'SCENARIO_WORKFLOW_UNAVAILABLE' in capsys.readouterr().err
    assert not (tmp_path / 'default-data').exists()


def test_duplicate_workflow_ids_and_unknown_selection_are_rejected():
    plugin = declaration()
    other = ApplicationPlugin(name='other', scenario_workflows=plugin.scenario_workflows)
    with pytest.raises(PlannerError, match='PLUGIN_WORKFLOW_INVALID'):
        validate_plugins((plugin, other))
    with pytest.raises(PlannerError, match='SCENARIO_WORKFLOW_UNAVAILABLE'):
        EngineRegistry(plugins=(plugin,)).scenario_workflow('undeclared')


def test_training_example_uses_existing_planning_objectives_without_science():
    registry = EngineRegistry()
    source = registry.make_example('training', seed=7)
    assert source.config['science']['enabled'] is False
    for family in source.config['generation']['families']:
        instance = registry.make_example(family['scenario'], seed=family['seed'], options=family['options'])
        assert set(family['objective_names']) <= {row['name'] for row in instance.scenario.config['objectives']}
        assert not instance.scenario.profile.observation and not instance.scenario.profile.science
