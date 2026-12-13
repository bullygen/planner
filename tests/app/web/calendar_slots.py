"""Run one stage per local check. Use a fresh directory per schedule type.

Stages: seed, then for each of insert and gesture run the stage, worker-STAGE,
verify-STAGE and worker-verify-STAGE. Use compare last, after both checks.
For kind block, run the four stages for block only.
"""

from pathlib import Path
import json
import os
import subprocess
import sys

from sqlalchemy import URL

from aps_app.jobs.worker import run_worker
from aps_app.jobs.job_manager import JobManager
from planner.client import RemotePlanner
from planner.plugins.experiment.experiment_system import system_product
from planner.storage.local_project_store import ProjectStore

sys.path.insert(0, str(Path(__file__).parent))
sys.path.append(str(Path(__file__).resolve().parents[3]))
from fixture_api import api_session, credential
from tests.fixtures.antenna import demo_intent, scan_pair
from tests.planner.antenna.system_program_cases import observing_system
from tests.planner.experiment.test_program_preferences import preference


def inputs(program):
    peaks = '1 / (1 + abs(abs(start - 90) - 30))'
    ends = [160., 240.]
    if program:
        _, physical, world = observing_system()
        physical.scenario.horizon_s = world.data['horizon_s'] = 300.
        for row, start, end in zip(world.data['observations'], [60., 180.], ends, strict=True):
            row.update(window_s=[start, end], duration_s=25.)
        world.data['constraints'] = [preference('common-first', peaks, suitability=True)]
        world.data['observations'][0]['predicates'] = {'science':['preferred']}
        return [physical, system_product(world.name, world.data)], 'run_task', dict(task='evaluate_experiment_system', repair_limit=0)
    task = demo_intent(scan_count=2)
    for goal, end in zip(task.goals.get_items(), ends, strict=True):
        goal.windows[0].end_s = end
    task.scenario.config['constraints'] = [preference('scan-0', peaks, suitability=True) | {'approval_state':'released'}]
    return [task], 'schedule', {}


def seed(directory, kind):
    entities, operation, attributes = inputs(kind == 'program')
    if kind == 'block':
        entities.insert(0, scan_pair(entities[0]))
    with api_session(directory) as (_, client):
        created = client.post('/api/v1/projects', json={'title':'Расписание'}).raise_for_status().json()
        pid, rev = created['project_id'], created['revision']
        branches = '/api/v1/projects/' + pid + '/branches'
        client.post(branches, json=dict(revision=rev, branch_id='work')).raise_for_status()
        for obj in entities:
            result = client.post(branches + '/work/configure', json=dict(base_revision=rev, entity=obj.to_dict()))
            rev = result.raise_for_status().json()['revision']
        submitted = client.post(branches + '/work/jobs', headers={'Idempotency-Key':'plan-' + pid},
            json=dict(revision=rev, operation=operation, object_name=obj.name, attributes=attributes))
        job = submitted.raise_for_status().json()['job_id']
        (directory/'compiled-job.json').write_text(json.dumps(dict(project=pid, branch='work', revision=rev,
                                                                   job_id=job, name=obj.name)))


def main():
    directory, kind, phase = sys.argv[1:]
    program = kind == 'program'
    assert kind in ('program', 'simple', 'block')
    directory = Path(directory).resolve()
    root = directory/'data'
    os.environ['APS_DATABASE_URL'] = str(URL.create('sqlite', database=str(root/'system/jobs.sqlite')))
    if phase == 'seed':
        seed(directory, kind)
    case = json.loads((directory/'compiled-job.json').read_bytes())
    pid, job = case['project'], case['job_id']
    if phase.startswith('worker-'):
        job = json.loads((directory/(phase[7:]+'-job.json')).read_bytes())['job_id']
    if phase == 'seed' or phase.startswith('worker-'):
        manager = JobManager(ProjectStore(root))
        if manager.get(job)['status'] == 'QUEUED':
            run_worker(root, once=True, job_id=job, executor='offline-process')
        status = manager.get(job)
        assert status['status'] == 'COMPLETE', status.get('error')
    flags = ['--resume']
    if phase == 'compare':
        flags.append('--script-environment')
    with api_session(directory, *flags) as (url, client):
        endpoint = '/api/v1/projects/' + pid + '/jobs/' + job + '/calendar'
        view = client.get(endpoint).raise_for_status().json()
        assert view['status'] == 'FEASIBLE' and not view['violations'], (view['status'], view['violations'], view['diagnostics'].get('stop_reason'))
        if phase.startswith('worker-'):
            assert len(view['actions']) == (4 if kind == 'block' else 3)
            if kind == 'block':
                pair = [row for row in view['actions'] if row['block_id']]
                assert sorted(row['start_s'] for row in pair) == [60.,85.]
                assert all(row['locked'] and row['duration_s']==20. for row in pair)
            if phase in ('worker-verify-insert', 'worker-verify-block'):
                result = client.get(endpoint.removesuffix('calendar') + 'result').raise_for_status().json()['result']
                assert result['type'] == 'PlanEvaluation' and result['feasible'] and result['twin']['success']
                actual = {row['name']:row['start_s'] for row in result['twin']['executed_actions']}
                assert actual == {row['id']:row['start_s'] for row in view['actions']}
            return
        if phase in ('seed', 'compare'):
            with credential(client, pid, ['read', 'edit', 'fork', 'run']) as token, RemotePlanner(
                    url, project_id=pid, token=token, allow_insecure=True) as remote:
                if phase == 'compare':
                    compare(remote, directory, case, program)
                    return
                handle = remote.job(job)
                file = handle.export_schedule('work')
                data = json.loads(file)
                assert len(data['actions']) == 2 and (data['program'] is not None) == program
                remote.fork(case['revision'], 'copy')
                result = handle.import_schedule('copy', case['revision'], 'imported', file)
                assert result['status'] == 'accepted'
            return
        args = (['tests/app/web/calendar-program.mjs', url, directory, phase] if program else
                ['tests/app/web/calendar_route.mjs', phase, url, directory, pid, 'work', job, '[]', '50'])
        subprocess.run(['build/tools/node-v26.13.1-linux-x64/bin/node', *args], check=True)


def compare(remote, directory, case, program):
    selected, expected = {}, {}
    head = remote.revision('work')['revision']
    def include(name, source):
        selected[name] = dict(job_id=source['job_id'], revision=source['revision'])
        calendar = remote.job(source['job_id']).calendar()
        expected[name] = sorted([a['start_s'], a['duration_s']] for a in calendar['actions'])

    include('initial', case)
    for stage in ['insert', 'gesture']:
        repair = json.loads((directory/(stage+'-job.json')).read_bytes())
        include(stage, repair)
        include('verify-'+stage, json.loads((directory/('verify-'+stage+'-job.json')).read_bytes()))
        assert expected[stage] == expected['verify-'+stage]
        selected['manual-'+stage] = dict(manual_schedule=repair['name']+'-import', revision=head)
        repeated = [None, 25.] if program else expected['initial'][0]
        expected['manual-'+stage] = expected['initial'] + [repeated] if program else [repeated] + expected['initial']
    code = """import json
import sys
from pathlib import Path
from planner.client.script import read_result

def times(name):
    value = read_result(name)
    plan = value.get('manual_schedule', value.get('schedule', value))
    rows = plan['actions'] if 'actions' in plan else plan['data']['observations']
    return sorted(([row.get('start_s'), row['duration_s']] for row in rows),
                  key=lambda row: (row[0] is None, row[0]))

Path('report.json').write_text(json.dumps({key:times(key) for key in sys.argv[1:]}))
"""
    ws = remote.open_workspace('work', head)
    saved = ws.save_files(ws.state()['version'], {'compare.py':code})
    config = dict(files=['compare.py'], entrypoint='compare.py', inputs={}, results=selected, outputs={
        'report':dict(path='report.json', media_type='application/json', max_bytes=2048, json_schema=True)},
        network='none', disk_bytes=8*1024**2, log_bytes=8192, seed=7, argv=list(selected), environment={})
    applied = ws.apply_script(saved['version'], head, 'Сравнение расписаний', config)
    assert applied['status'] == 'accepted', applied
    job = ws.submit_script(applied['workspace_version'], applied['script_request'], compute_budget=dict(cpu_count=1,
        rss_bytes=256*1024**2, wall_time_s=20., cpu_time_s=20.), environment={'id':'browser-script','revision':1})
    subprocess.run([sys.executable, '-I', Path(__file__).with_name('script_worker.py'), '--job', job.job_id,
                    '--output', directory, '--output-name', 'report'], check=True)
    actual = json.loads((directory/'script-worker.json').read_bytes())['output']
    assert expected == actual, (expected, actual)


if __name__ == '__main__':
    main()
