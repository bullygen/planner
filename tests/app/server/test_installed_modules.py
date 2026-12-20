"""Install the five tutorial wheels described in docs/planner/L*/external.md for this suite."""

from importlib import import_module
from importlib.util import find_spec

import pytest
from aps_app.jobs.worker import run_worker

from .test_project_http import clients as clients  # noqa: PLC0414


def _request(level, package, engines, installed):
    if installed:
        example = import_module(package).example_intent
        if level == 'L1':
            intent, variables = example()
        elif level == 'L5':
            intent = example(steps=4)
        else:
            intent = example(science=True) if level == 'L4' else example()
    else:
        # A project may refer to a method not installed on this server.
        from planner.presets.antenna import build_antenna_input

        intent = build_antenna_input(scan_count=1)
        for role, name in engines.items():
            if role == 'training':
                intent.snapshot.config['training_module'] = name
            else:
                setattr(intent.snapshot.profile, role, name)
        variables = [{'kind': 'duration', 'goal_id': intent.goals.get_items()[0].name, 'bounds': [20, 25]}]
    if level == 'L1':
        return intent, 'optimize', {'variables': variables, 'parameters': {'maxiter': 0, 'popsize': 5}}
    return intent, 'train' if level == 'L5' else 'evaluate', {}


def _verify(level, result):
    if level == 'L1':
        assert result['results']['engine'] == 'scipy.differential_evolution'
        assert result['results']['evaluation_count'] > 0
        assert 20. <= result['results']['front'][0]['objectives']['exposure'] <= 25.
    elif level == 'L2':
        assert result['feasible']
        assignment = result['schedule']['diagnostics']['assignment']
        assert assignment['assignment_feasible'] and assignment['cost_s'] == 0.
    elif level == 'L3':
        assert result['feasible'] and result['twin']['success']
        assert result['schedule']['diagnostics']['external_dynamics']['native_prefix_evaluations'] >= 2
    elif level == 'L4':
        assert result['feasible']
        assert result['science']['metrics']['observations'] == 3
        assert result['science']['metric_units']['reference_flux_jy'] == 'Jy'
    else:
        assert result['state'] == 'COMPLETE'
        assert result['metrics']['steps'] == 4 and result['artifacts']


@pytest.mark.parametrize('level,package,engines', [
    ('L1', 'scipy_plan_optimizer', {'outer': 'example-scipy-de'}),
    ('L2', 'scipy_scheduler_example', {'scheduler': 'example-scipy-assignment'}),
    ('L3', 'mujoco_planner_example', {'twin': 'example-mujoco'}),
    ('L4', 'scipy_spectrum_example', {'observation': 'example-spectrum-observation', 'science': 'example-spectrum-fit'}),
    ('L5', 'external_ppo_example', {'training': 'example-external-ppo'}),
], ids=['L1', 'L2', 'L3', 'L4', 'L5'])
def test_installed_tutorial_job(clients, level, package, engines):
    """The API and a fresh executor must both discover the installed entry point."""
    app, users = clients
    owner = users['owner']
    created = owner.post('/api/v1/projects', json={'title': package}).json()
    root = '/api/v1/projects/' + created['project_id']
    catalogue = owner.get(root + '/runtime-catalogue').json()['catalogue']
    offered = {(spec['kind'], spec['plugin_id']) for spec in catalogue['engines']}
    installed = find_spec(package) is not None
    if installed:
        assert engines.items() <= offered
    else:
        assert offered.isdisjoint(engines.items())
    revision = created['revision']
    assert owner.post(root + '/branches', json={'revision': revision, 'branch_id': 'work'}).status_code == 200
    branch = root + '/branches/work'
    intent, operation, attributes = _request(level, package, engines, installed)
    configured = owner.post(branch + '/configure', json={'base_revision': revision, 'entity': intent.to_dict()})
    assert configured.status_code == 200, configured.text
    revision = configured.json()['revision']
    submitted = owner.post(branch + '/jobs', headers={'Idempotency-Key': package}, json={
        'revision': revision, 'operation': operation, 'object_name': intent.name, 'attributes': attributes})
    if not installed:
        assert submitted.status_code == 400, submitted.text
        error = submitted.json()
        assert error['code'] == '0376_ENGINE_UNAVAILABLE'
        assert error['details']['plugin_id'] == engines[error['details']['kind']]
        return
    assert submitted.status_code == 200, submitted.text
    job_id = submitted.json()['job_id']
    run_worker(app.state.store.root, once=True, job_id=job_id, kind='trainer' if level == 'L5' else 'worker')
    url = root + '/jobs/' + job_id
    response = owner.get(url + '/result')
    assert response.status_code == 200, owner.get(url).text
    published = response.json()
    assert published['manifest']['provenance']['experiment_revision']['revision'] == revision
    _verify(level, published['result'])
