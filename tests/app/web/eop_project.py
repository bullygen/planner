"""S03 technical comparison for the actual ARIADNA tutorial and a five-step queued graph."""

import argparse
import hashlib
from importlib.util import find_spec
import json
from pathlib import Path
import runpy
import subprocess
import sys

from planner import MissionPlanner
from planner.client import RemotePlanner
from planner.plugins.science.astrometry.ariadna_inputs import CATALOGUES
from planner.storage.local_project_store import ProjectStore, digest

TUTORIAL = Path('tutorials/astrometry/02_eop_example.py')
STEPS = ('schedule', 'check', 'execute', 'measure', 'estimate')
CRITERIA = {'delay_abs_s': 1e-15, 'cross_route_relative': 1e-10, 'gls_scaled_relative': 1e-7,
            'gls_scaled_absolute': 1e-8, 'observations': 3, 'parameters': 10,
            'expected_data_rank': 2, 'expected_posterior_rank': 10, 'science_gate': 'OPEN'}


def save(path, data):
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False) + '\n')


def read(path):
    return json.loads(path.read_text())


def paths(ephemeris, eop):
    return {'ephemeris': ephemeris, 'eop': eop, **{name: eop.parent / name for name in CATALOGUES}}


def local(out, ephemeris, eop):
    import planner
    assert Path(planner.__file__).resolve().is_relative_to(Path(sys.prefix)) and find_spec('aps_app') is None
    tutorial = runpy.run_path(str(TUTORIAL))
    store = ProjectStore(out / 'local-store')
    project = store.create('eop-local')
    refs = {key: store.put_artifact_file(project.name, path, role='project-input',
        media_type='application/octet-stream' if key == 'ephemeris' else 'text/plain').to_dict()
        for key, path in paths(ephemeris, eop).items()}
    intent = tutorial['make_intent'](file_refs=refs)
    project.add_item(intent)
    save(out / 'criteria.json', CRITERIA)
    save(out / 'intent.json', intent.to_dict())
    with MissionPlanner(project, artifact_store=store, journal_path=out / 'local-journal.json') as engine:
        saved = tutorial['run_experiment'](engine, project)
    for name, value in zip(STEPS[1:], saved, strict=True):
        save(out / ('local-' + name + '.json'), value.to_dict())
    save(out / 'local-inputs.json', refs)


def submit(out, ephemeris, eop):
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from fixture_api import api_session, credential
    source = TUTORIAL.read_text()
    with api_session(out) as (url, session):
        created = session.post('/api/v1/projects', json={'title': 'ПВЗ по данным ARIADNA'}).raise_for_status().json()
        project, base = created['project_id'], created['revision']
        with credential(session, project, ['read', 'edit', 'fork', 'run']) as token:
            with RemotePlanner(url, project_id=project, token=token, allow_insecure=True, timeout=30) as remote:
                remote.fork(base, 'observations', request_key='branch')
                refs = {key: remote.upload_file(path, media_type='application/octet-stream' if key == 'ephemeris' else 'text/plain').to_dict()
                        for key, path in paths(ephemeris, eop).items()}
                assert refs == read(out / 'local-inputs.json')
                assert {row['reference']['sha256'] for row in remote.inputs()['inputs']} == {v['sha256'] for v in refs.values()}
                intent = runpy.run_path(str(TUTORIAL))['make_intent'](file_refs=refs)
                assert digest(intent) == digest(read(out / 'intent.json'))
                revision = remote.configure('observations', base, intent.to_dict(), request_key='intent')['revision']
                ws = remote.open_workspace('observations', revision)
                manifest = {'format_id': 'aps-project-code-2.0', 'entrypoint': 'main.py:main', 'sections': {
                    'world': {'symbol': 'main.py:make_intent', 'projection': 'snapshot'},
                    'program': {'symbol': 'main.py:run_experiment', 'projection': 'regions', 'region': 'observations',
                        'planner_parameter': 'planner', 'project_parameter': 'project', 'graph_name': 'eop-network',
                        'inputs': {'intent': {'entity': intent.name}}}}}
                source += '\n\nPROJECT_CODE = ' + repr(manifest) + '\n'
                saved = ws.save_files(ws.state()['version'], {'main.py': source}, request_key='program')
                checked = ws.validate(saved['version'], revision)
                assert checked['scope'] == 'selected_function_region'
                accepted = ws.apply_workflow(saved['version'], revision, 'eop-network', request_key='accept')
                program = remote.workflow('observations', 'eop-network', revision=accepted['revision'])
                assert set(program['source_map']) == set(STEPS) and program['source_text'] == source
                job = ws.submit_pipeline(accepted['workspace_version'], bindings={'intent': intent.name},
                    compute_budget={'cpu_count': 1, 'rss_bytes': 536870912, 'wall_time_s': 45, 'cpu_time_s': 45},
                    request_key='eop-run')
                save(out / 'queued.json', job.to_dict() | {'branch': 'observations', 'workspace': ws.workspace_id,
                     'graph': program['entity']['name'], 'source_hash': program['source_hash'], 'bundle_hash': program['bundle_hash'],
                     'nodes': list(program['source_map'])})


def worker(out, filename='queued.json'):
    from aps_app.jobs.worker import run_worker
    from aps_app.jobs.job_manager import JobManager
    submitted = read(out / filename)
    job_id = submitted['job_id']
    jobs = JobManager(ProjectStore(out / 'data'))
    assert jobs.get(job_id)['status'] == 'QUEUED'
    run_worker(out / 'data', once=True, job_id=job_id)
    job = jobs.get(job_id)
    assert job['status'] == 'COMPLETE', (job['status'], job.get('error'))


def verify(out):
    import numpy as np
    from numpy.testing import assert_allclose
    criteria = read(out / 'criteria.json')
    assert criteria == CRITERIA
    submitted = read(out / 'queued.json')
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from fixture_api import api_session, credential
    with api_session(out, '--resume') as (url, session), credential(session, submitted['project_id'], ['read']) as token:
        with RemotePlanner(url, project_id=submitted['project_id'], token=token, allow_insecure=True) as remote:
            job = remote.job(submitted['job_id'])
            result = job.result()
            assert result['revision'] == submitted['revision']
            assert job.read_value('/metrics/data_rank', step='estimate')['value'] == criteria['expected_data_rank']
            assert job.read_value('/metrics/observations', step='estimate')['value'] == criteria['observations']
            save(out / 'result.json', result)
    run = out / 'data/projects' / submitted['project_id'] / 'runs' / submitted['job_id']
    manifest, project = read(run / 'manifest.json'), read(run / 'output-project.json')
    steps = result['result']['data']['steps']
    items = project['items']
    assert manifest['state'] == 'COMPLETE' and set(steps) == set(STEPS)
    assert manifest['provenance']['experiment_revision']['workspace']['source_hash'] == submitted['bundle_hash']
    assert all(step['status'] == 'COMPLETE' for step in steps.values())
    objects = {name: items[steps[name]['output']['name']] for name in STEPS}
    local_measure, local_estimate = (read(out / ('local-' + name + '.json')) for name in ('measure', 'estimate'))
    data, estimate = objects['measure'], objects['estimate']
    assert objects['execute']['executed_actions'] == read(out / 'local-execute.json')['executed_actions']
    assert len(data['records']) == len(local_measure['records']) == criteria['observations']
    for left, right in zip(data['records'], local_measure['records'], strict=True):
        for key in ('scan_id', 'source_id', 'station_a', 'station_b'):
            assert left[key] == right[key]
        for key in ('observed_delay_s','reference_delay_s','expected_delay_s','sigma_delay_s'):
            assert_allclose(left[key], right[key], atol=criteria['delay_abs_s'], rtol=criteria['cross_route_relative'])
    assert estimate['metric_units'] == local_estimate['metric_units']
    arrays = data['arrays']
    design, cov, residual = map(np.array, (arrays['design'], arrays['covariance'], arrays['residual']))
    scales = np.array(arrays['parameter_scales'])
    prior = np.array(data['snapshot']['config']['science']['prior_covariance_scaled'])
    # Solve the augmented whitened least-squares system independently of the planner estimator.
    root = np.linalg.cholesky(cov)
    matrix = np.vstack([np.linalg.solve(root, design), np.linalg.solve(np.linalg.cholesky(prior), np.eye(len(scales)))])
    observations = np.concatenate([np.linalg.solve(root, residual), np.zeros(len(scales))])
    independent = np.linalg.lstsq(matrix, observations, rcond=None)[0]
    inferred = estimate['inference']['estimate']
    values = [inferred[name] for name in arrays['parameter_names']] if isinstance(inferred, dict) else inferred
    assert_allclose(np.array(values) / scales, independent, rtol=criteria['gls_scaled_relative'], atol=criteria['gls_scaled_absolute'])
    assert_allclose(values, [local_estimate['inference']['estimate'][name] for name in arrays['parameter_names']]
                    if isinstance(inferred, dict) else local_estimate['inference']['estimate'], rtol=criteria['cross_route_relative'], atol=0)
    m = estimate['metrics']
    assert (m['data_rank'], m['posterior_rank']) == (criteria['expected_data_rank'], criteria['expected_posterior_rank'])
    assert not m['data_identifiable'] and m['posterior_identifiable'] and m['science_ready_time_s'] is None
    calls = data['provenance']['delay_model_calls']
    assert len(calls) >= 7 and all(call['inputs']['ephemeris']['path'].startswith('sha256:') for call in calls)
    report = {'status': 'PASS', 'job': submitted, 'criteria': criteria, 'inputs': read(out / 'local-inputs.json'),
              'observations': len(data['records']), 'data_rank': m['data_rank'], 'posterior_rank': m['posterior_rank'],
              'source_files_identical': True, 'native_calls': len(calls), 'independent_scaled_estimate': independent.tolist(),
              'sha256': {name: hashlib.sha256((run / name).read_bytes()).hexdigest() for name in
                         ('journal.json', 'request.json', 'input-project.json', 'output-project.json', 'manifest.json')},
              'scientific_acceptance': False, 'target_server': False}
    save(out / 'comparison.json', report)


def board(out):
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from fixture_api import api_session, credential
    original = read(out / 'queued.json')
    branch = 'observations-board'
    with api_session(out, '--resume') as (url, session), credential(session, original['project_id'], ['read','fork']) as token:
        with RemotePlanner(url, project_id=original['project_id'], token=token, allow_insecure=True) as remote:
            remote.fork(original['revision'], branch, request_key='eop-board-branch')
        subprocess.run([Path('build/tools/node-v26.13.1-linux-x64/bin/node'), Path(__file__).with_name('eop-board.mjs'), url, out, branch], check=True)


def compare_board(out):
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from fixture_api import api_session, credential
    original, edited = read(out / 'queued.json'), read(out / 'board-job.json')
    project = original['project_id']
    original_name = original.get('graph', 'eop-network')
    with api_session(out, '--resume') as (url, session), credential(session, project, ['read']) as token:
        with RemotePlanner(url, project_id=project, token=token, allow_insecure=True) as remote:
            assert edited['graph'] == original_name
            old = remote.workflow(original['branch'], original_name, revision=original['revision'])
            new = remote.workflow(edited['branch'], edited['graph'], revision=edited['revision'])
            assert new['source_text'] == old['source_text'].replace('planner.synthesize(execution, seed=42)', 'planner.synthesize(execution, seed=43)')
            handles = [remote.job(job['job_id']) for job in (original, edited)]
            values = {}
            for step, path in [('execute', '/executed_actions/0/duration_s'), ('measure','/records/0/observed_delay_s'),
                    ('measure','/records/0/reference_delay_s'), ('measure','/records/0/sigma_delay_s'),
                    ('estimate','/metrics/data_rank'), ('estimate','/metrics/posterior_rank')]:
                values[path] = [job.read_value(path, step=step)['value'] for job in handles]
                assert (values[path][0] != values[path][1]) == path.endswith('/observed_delay_s'), (path, values[path])
            save(out / 'board-comparison.json', {'status':'PASS','project_id':project,
                'graph_source_hashes':[old['source_hash'], new['source_hash']], 'jobs':[job.job_id for job in handles],
                'values':values, 'scientific_acceptance':False, 'target_server':False})


def statistics(out):
    """Independent fixed-design Gaussian sampling check on the saved native measurements."""
    import numpy as np
    from scipy.stats import binom, chi2, norm
    model = read(out / 'local-measure.json')
    estimate = read(out / 'local-estimate.json')['inference']
    arrays, config = model['arrays'], model['snapshot']['config']['science']
    scales = np.array(arrays['parameter_scales'])
    criteria = {'seed': 20261121, 'trials': 8192, 'familywise_alpha': .001, 'coverage_probability': .95, 'scaled_atol': 1e-8,
                'analytic_rtol': 1e-7, 'scope': 'fixed one-scan design and prior, repeated synthetic Gaussian noise'}
    save(out / 'sampling-criteria.json', criteria)
    whitening = np.linalg.cholesky(arrays['covariance'])
    design = np.linalg.solve(whitening, arrays['design'])
    n, k = design.shape
    penalty = np.linalg.solve(np.linalg.cholesky(config['prior_covariance_scaled']), np.eye(k))
    system = np.vstack((design, penalty))
    gain = np.linalg.lstsq(system, np.vstack((np.eye(n), np.zeros((k, n)))), rcond=None)[0]
    sampling = gain @ gain.T
    stored = np.array(estimate['sampling_covariance']) / np.outer(scales, scales)
    np.testing.assert_allclose(sampling, stored, rtol=criteria['analytic_rtol'], atol=criteria['scaled_atol'])
    noise = np.random.default_rng(criteria['seed']).standard_normal((criteria['trials'], n))
    draws = noise @ gain.T
    # Zero truth and fixed zero prior mean are part of this specific open example.
    assert not np.any(arrays['truth_scaled']) and not np.any(estimate['prior_mean_scaled'])
    ratios = np.var(draws, axis=0, ddof=1) / np.diag(sampling)
    df, tail = criteria['trials'] - 1, criteria['familywise_alpha'] / (2 * k)
    lower, upper = chi2.ppf([tail, 1 - tail], df) / df
    assert ((lower <= ratios) & (ratios <= upper)).all()
    z = norm.ppf((1 + criteria['coverage_probability']) / 2)
    coverage_count = (abs(draws) <= z * np.sqrt(np.diag(stored))).sum(axis=0)
    lo, hi = binom.ppf([tail, 1 - tail], criteria['trials'], criteria['coverage_probability'])
    assert ((lo <= coverage_count) & (coverage_count <= hi)).all()
    posterior_sd = np.sqrt(np.diag(estimate['covariance'])) / scales
    posterior_coverage = (abs(draws) <= z * posterior_sd).mean(axis=0)
    measured = {}
    for i, name in enumerate(arrays['parameter_names']):
        error = draws[:, i] * scales[i]
        unit = 'rad' if name in ('xp_rad', 'yp_rad') else 'm' if name.startswith('zwd:') else 's/s' if name.startswith('clock_drift:') else 's'
        measured[name] = {'unit': unit, 'bias': float(error.mean()), 'rmse': float(np.sqrt(np.mean(error**2))),
            'sampling_interval_coverage': float(coverage_count[i] / criteria['trials']), 'posterior_interval_coverage_at_fixed_zero_truth': float(posterior_coverage[i])}
    save(out / 'sampling.json', {'status':'PASS', 'criteria':criteria, 'variance_ratio_interval':[lower,upper],
        'empirical_to_predicted_variance':dict(zip(arrays['parameter_names'], ratios.tolist(), strict=True)),
        'independent_scaled_sampling_covariance':sampling.tolist(), 'coverage_count_interval':[lo,hi], 'parameters':measured,
        'physical_validation':False, 'scientific_acceptance':False})


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('phase', choices=('local', 'submit', 'worker', 'verify', 'board', 'board-worker', 'compare-board', 'statistics'))
    parser.add_argument('output', type=Path)
    parser.add_argument('--ephemeris', type=Path)
    parser.add_argument('--eop', type=Path)
    args = parser.parse_args()
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=True)
    if args.phase in ('local', 'submit'):
        {'local': local, 'submit': submit}[args.phase](out, args.ephemeris.resolve(), args.eop.resolve())
    else:
        {'worker': worker, 'verify': verify, 'board': board, 'board-worker': lambda folder: worker(folder, 'board-job.json'),
         'compare-board': compare_board, 'statistics': statistics}[args.phase](out)
