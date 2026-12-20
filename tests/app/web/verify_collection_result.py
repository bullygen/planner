"""Check a saved browser route after its server and browser have stopped."""

from planner.domain import ArtifactRef
import hashlib
import json
import sys
from pathlib import Path


def verify(directory):
    report = json.loads((directory / 'report.json').read_text())
    response = json.loads((directory / 'result.json').read_text())
    manifest = response['manifest']
    project = directory / 'data/projects' / report['project_id']
    run = project / 'runs' / manifest['name']
    items = json.loads((run / 'output-project.json').read_text())['items']
    steps = response['result']['data']['steps']
    assert report['collectionStudy'] and report['status'] == 'PASS'
    assert manifest['state'] == 'COMPLETE'
    assert all(row['status'] == 'COMPLETE' for row in steps.values())
    assert items['user-program']['data']['observations'][0]['duration_s'] == 20
    assert items['user-program-v2']['data']['observations'][0]['duration_s'] == 25
    # Check transport all the way into scheduling, real L3 and both measurements.
    plan = items[steps['plan']['output']['name']]
    execution = items[steps['execute']['output']['name']]
    for actions in (plan['actions'], execution['executed_actions']):
        assert len(actions) == 1
        assert actions[0]['goal_id'] == 'common-exposure' and actions[0]['duration_s'] == 25
    datasets = {}
    for step, instrument in [('measure_a', 'receiver_a'), ('measure_b', 'receiver_b')]:
        dataset = items[steps[step]['output']['name']]
        assert len(dataset['records']) == 1
        record = dataset['records'][0]
        assert record['instrument_id'] == instrument and record['exposure_s'] == 25
        datasets[instrument] = {'record': record, 'fidelity': dataset['fidelity'], 'provenance': dataset['provenance']}
    evidence = {'status': 'PASS', 'project_id': report['project_id'], 'revision': response['revision'],
        'run_id': manifest['name'], 'original_duration_s': 20, 'revised_duration_s': 25,
        'plan': plan['actions'], 'execution': execution['executed_actions'], 'datasets': datasets,
        'files': {}, 'scientific_acceptance': False, 'target_acceptance': False,
        'container_transport': report['container_transport']}
    for name in ('input-project.json', 'output-project.json', 'journal.json', 'manifest.json'):
        data = (run / name).read_bytes()
        evidence['files'][name] = {'sha256': hashlib.sha256(data).hexdigest(), 'bytes': len(data)}
    for ref in manifest['artifacts']:
        data = (project / ArtifactRef.from_dict(ref).relative_path).read_bytes()
        assert len(data) == ref['size_bytes'] and hashlib.sha256(data).hexdigest() == ref['sha256']
    (directory / 'collection-evidence.json').write_text(json.dumps(evidence, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps({'status': 'PASS', 'run_id': manifest['name'], 'duration_s': 25, 'instruments': list(datasets)}))


if __name__ == '__main__':
    verify(Path(sys.argv[1]))
