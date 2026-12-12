"""Continue a real hosted-IDE edit with the public installed Python client."""

import argparse
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import subprocess
import sys

from planner.client import RemotePlanner

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fixture_api import api_session, credential


def load(path):
    return json.loads(path.read_text())


def save(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n')


def experiment_files(source):
    """Explicit edits to the user's copy of the tutorial, outside the application."""
    code = source['source_text']
    assert '# Личный комментарий вне графа' in code
    steps = []
    for suffix, seed in [('a', 17), ('b', 23)]:
        steps.extend([f'    # aps:node measure_{suffix}',
                      f"    data_{suffix} = planner.run_task(execution, task='synthesize_instrument', instrument_id='receiver_{suffix}', seed={seed})",
                      f'    # aps:node infer_{suffix}', f'    science_{suffix} = planner.infer(data_{suffix})'])
    replacements = [
        ("name='carrier-and-instruments'", "name='sdk-instruments'"),
        ("compose_experiment('user-program'", "compose_experiment('sdk-world'"),
        ("project.get_item('user-program')", "project.get_item('sdk-world')"),
        ('duration_s=20.)', 'duration_s=25.)'),
        ('    # aps:end simulation', '\n'.join([*steps, '    # aps:end simulation'])),
        ("    for identity, seed in [('receiver_a', 17), ('receiver_b', 23)]:\n"
         "        data = planner.run_task(execution, task='synthesize_instrument', instrument_id=identity, seed=seed)\n"
         "        science = planner.infer(data)",
         "    for identity, data, science in [('receiver_a', data_a, science_a), ('receiver_b', data_b, science_b)]:")]
    for old, new in replacements:
        assert code.count(old) == 1, old
        code = code.replace(old, new)
    manifest = deepcopy(source['manifest'])
    manifest['sections']['program']['inputs'] = {'system': {'entity': 'sdk-world'}}
    manifest['sections']['goals']['target']['entity'] = 'sdk-world'
    return {**source['files'], 'main.py': code, 'aps-project.json': json.dumps(manifest, ensure_ascii=False, indent=2)}


def submit_preparation(remote, ws, output, original):
    prior = remote.job(original['job_id'])
    assert prior.read_value('/actions/0/duration_s', step='plan')['value'] == 20
    workflow = remote.revision(ws.branch_id, revision=prior.revision)['active_workflow']
    assert workflow
    source = remote.workflow(ws.branch_id, workflow, revision=prior.revision)
    assert source['source_hash'] == hashlib.sha256(source['source_text'].encode()).hexdigest()
    state = ws.state()
    changes = experiment_files(source)
    private = ws.read_file('analysis.py')['text']
    saved = ws.save_files(state['version'], changes, request_key='sdk-program-files')
    assert ws.read_file('analysis.py')['text'] == private and 'analysis.py' not in changes
    shape = {'type': 'object', 'required': ['format_id', 'entities'], 'additionalProperties': False,
             'properties': {'format_id': {'const': 'aps-prepared-configurations-1.0'},
                            'entities': {'type': 'array', 'minItems': 1,
                                         'items': {'type': 'object', 'required': ['name', 'type']}}}}
    config = {'files': list(changes), 'entrypoint': 'main.py', 'argv': ['--prepare-output', 'prepared-project.json'],
              'environment': {}, 'inputs': {}, 'outputs': {'project': {'path': 'prepared-project.json',
                  'media_type': 'application/json', 'max_bytes': 524288, 'json_schema': shape}},
              'seed': 42, 'network': 'none', 'disk_bytes': 33554432, 'log_bytes': 8192}
    accepted = ws.apply_script(saved['version'], prior.revision, 'sdk-preparation', config, request_key='sdk-script')
    options = {'environment': {'id': 'browser-script', 'revision': 1}, 'request_key': 'sdk-run-script',
               'compute_budget': {'cpu_count': 1, 'rss_bytes': 536870912, 'wall_time_s': 25, 'cpu_time_s': 25}}
    job = ws.submit_script(accepted['workspace_version'], accepted['script_request'], **options)
    assert job.to_dict() == ws.submit_script(accepted['workspace_version'], accepted['script_request'], **options).to_dict()
    save(output / 'sdk-preparation.json', {'job': job.to_dict(), 'source_sha256': source['source_hash'],
         'prior_revision': prior.revision, 'workspace_id': ws.workspace_id, 'graph': workflow, 'applied': accepted})


def submit_workflow(remote, ws, output):
    prepared = load(output / 'sdk-preparation.json')
    job = remote.job(prepared['job']['job_id'])
    assert job.status()['status'] == 'COMPLETE'
    version = prepared['applied']['workspace_version']
    revision = job.revision
    workflow = prepared['graph']
    before = remote.revision(ws.branch_id)['revision']
    preview = ws.preview_preparation(version, revision, job.job_id, 'project', request_key='sdk-preview')
    assert preview['status'] == 'ready' and remote.revision(ws.branch_id)['revision'] == before
    adopted = ws.accept_preparation(version, preview['request_id'], request_key='sdk-adopt')
    assert adopted['status'] == 'accepted', adopted
    bindings = {'system': 'sdk-world'}
    version = adopted['workspace_version']
    if remote.revision(ws.branch_id)['revision'] == adopted['revision']:
        validated = ws.validate(version, adopted['revision'], bindings=bindings)
        assert validated['bindings'] == bindings and validated['entity']['name'] == workflow
    accepted = ws.apply_workflow(version, adopted['revision'], workflow, bindings=bindings, request_key='sdk-graph')
    generator = ws.generator(accepted['revision'], 'sdk-world')
    assert generator['source_job'] == job.job_id and generator['output_name'] == 'project'
    assert remote.revision(ws.branch_id, revision=accepted['revision'])['active_workflow'] == workflow
    source = remote.workflow(ws.branch_id, workflow, revision=accepted['revision'])
    assert set(source['source_map']) == {'bind', 'compile', 'inspect_model', 'plan', 'execute',
                                        'measure_a', 'infer_a', 'measure_b', 'infer_b'}
    path = output / 'sdk-source'
    path.mkdir(exist_ok=True)
    (path / 'main.py').write_text(source['source_text'])
    save(path / 'aps-project.json', source['manifest'])
    budget = {'cpu_count': 1, 'rss_bytes': 536870912, 'wall_time_s': 25, 'cpu_time_s': 25}
    job = ws.submit_pipeline(accepted['workspace_version'], bindings=bindings, compute_budget=budget,
                             request_key='sdk-pipeline-512m')
    save(output / 'sdk-pipeline.json', {'job': job.to_dict(), 'graph': workflow, 'source_hash': source['source_hash'],
         'source_map': source['source_map'], 'bundle_hash': source['bundle_hash'], 'generator': generator, 'adopted': adopted})


def results(remote, ws, output, original):
    submitted = load(output / 'sdk-pipeline.json')
    job = remote.job(submitted['job']['job_id'])
    assert job.status()['status'] == 'COMPLETE'
    saved = job.result()
    membership = saved['manifest']['provenance']['experiment_revision']['workspace']
    assert membership['source_hash'] == submitted['bundle_hash'] and membership['workspace_id'] == ws.workspace_id
    assert set(saved['result']['data']['steps']) == set(submitted['source_map'])
    before = remote.job(original['job_id'])
    assert before.read_value('/executed_actions/0/duration_s', step='execute')['value'] == 20
    rows = [job.read_value('/actions/0/duration_s', step='plan'), job.read_value('/executed_actions/0/duration_s', step='execute')]
    assert all(row['value'] == 25 for row in rows)
    for suffix in ('a', 'b'):
        for field in ('instrument_id', 'action_id', 'exposure_s', 'start_s', 'flux_jy', 'sigma_jy'):
            rows.append(job.read_value('/records/0/' + field, step='measure_' + suffix))
        for field in ('flux', 'flux_sigma'):
            rows.append(job.read_value('/metrics/' + field, step='infer_' + suffix))
            rows.append(job.read_value('/metric_units/' + field, step='infer_' + suffix))
    save(output / 'sdk-values.json', rows)
    save(output / 'sdk-result.json', saved)


def board(url, remote, output):
    receipt = output / 'sdk-board.json'
    if not receipt.exists():
        node = Path('build/tools/node-v26.13.1-linux-x64/bin/node')
        subprocess.run([node, Path(__file__).with_name('sdk-board.mjs'), url, output], check=True)
    edit = load(receipt)
    published = load(output / 'sdk-pipeline.json')
    workflow = published['graph']
    assert edit['graph'] == workflow and edit['source_revision'] == published['job']['revision']
    before = remote.workflow('work', workflow, revision=edit['source_revision'])
    after = remote.workflow('work', workflow, revision=edit['revision'])
    assert before['source_hash'] == edit['source_sha256']
    assert before['source_text'].replace("instrument_id='receiver_a', seed=17", "instrument_id='receiver_a', seed=29") == after['source_text']
    assert set(after['source_map']) == set(before['source_map'])
    job = remote.submit_pipeline('work', edit['revision'], workflow, bindings={'system': 'sdk-world'},
        compute_budget={'cpu_count': 1, 'rss_bytes': 536870912, 'wall_time_s': 25, 'cpu_time_s': 25}, request_key='sdk-run-board')
    save(output / 'sdk-board-job.json', {'job': job.to_dict(), 'source_hash': after['source_hash']})


def compare_board(remote, output):
    first = remote.job(load(output / 'sdk-pipeline.json')['job']['job_id'])
    second = remote.job(load(output / 'sdk-board-job.json')['job']['job_id'])
    comparison = {}
    for step, path in [('plan', '/actions/0/duration_s'), ('execute', '/executed_actions/0/duration_s'),
                       ('measure_a', '/records/0/flux_jy'), ('measure_b', '/records/0/flux_jy'),
                       ('infer_a', '/metrics/flux'), ('infer_b', '/metrics/flux')]:
        values = [job.read_value(path, step=step)['value'] for job in (first, second)]
        assert (values[0] != values[1]) == (step in {'measure_a', 'infer_a'}), (step, values)
        comparison[step] = values
    save(output / 'sdk-board-comparison.json', {'status': 'PASS', 'jobs': [first.job_id, second.job_id], 'values': comparison})


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('stage', choices=('prepare', 'workflow', 'results', 'board', 'compare-board'))
    parser.add_argument('directory', type=Path)
    args = parser.parse_args()
    output = args.directory.resolve()
    original = load(output / 'report.json')
    with api_session(output, '--resume-hosted', '--script-environment') as (url, session):
        with credential(session, original['project_id'], ['read', 'edit', 'run']) as token:
            with RemotePlanner(url, project_id=original['project_id'], token=token, allow_insecure=True) as remote:
                ws = remote.open_workspace('work', remote.revision('work')['revision'])
                assert original['workspace_id'] == ws.workspace_id
                if args.stage == 'prepare':
                    submit_preparation(remote, ws, output, original)
                elif args.stage == 'workflow':
                    submit_workflow(remote, ws, output)
                elif args.stage == 'results':
                    results(remote, ws, output, original)
                elif args.stage == 'board':
                    board(url, remote, output)
                else:
                    compare_board(remote, output)
    print(json.dumps({'status': 'PASS', 'stage': args.stage, 'project_id': original['project_id']}))


if __name__ == '__main__':
    main()
