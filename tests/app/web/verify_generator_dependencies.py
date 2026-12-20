"""Inspect persisted preparation inputs and the graph result after the browser closes."""

from planner.domain import ArtifactRef
import hashlib
import json
import sys
from pathlib import Path


def verify(directory):
    report = json.loads((directory / 'report.json').read_text())
    response = json.loads((directory / 'result.json').read_text())
    assert report['status'] == 'PASS' and report['dependencyStudy']
    from_ide = report.get('fromIDE', False)
    expected_settle = 4 if from_ide else 3
    product = 'carrier-and-instruments-v3' if from_ide else 'carrier-and-instruments-v2'
    project = directory / 'data/projects' / report['project_id']
    run = project / 'runs' / response['manifest']['name']
    items = json.loads((run / 'output-project.json').read_text())['items']
    assert items['carrier-and-instruments']['snapshot']['config']['stations'][0]['settle_s'] == 2
    assert items['carrier-and-instruments-v2']['snapshot']['config']['stations'][0]['settle_s'] == 3
    assert items[product]['snapshot']['config']['stations'][0]['settle_s'] == expected_settle
    assert all(step['status'] == 'COMPLETE' for step in response['result']['data']['steps'].values())
    steps = response['result']['data']['steps']
    compiled = items[steps['compile']['output']['name']]
    plan = items[steps['plan']['output']['name']]
    execution = items[steps['execute']['output']['name']]
    assert compiled['snapshot']['config']['stations'][0]['settle_s'] == expected_settle
    assert plan['state_trace'][0]['movement']['settle_s'] == expected_settle
    assert execution['telemetry'][0]['movement']['settle_s'] == expected_settle
    preparation = json.loads((project / 'runs' / report['preparationJob'] / 'request.json').read_text())
    input_ref = preparation['input_project']
    raw = (project / ArtifactRef.from_dict(input_ref).relative_path).read_bytes()
    assert hashlib.sha256(raw).hexdigest() == input_ref['sha256']
    source = json.loads(raw)['items'][preparation['object_name']]
    def read(ref):
        content = (project / ArtifactRef.from_dict(ref).relative_path).read_bytes()
        assert len(content) == ref['size_bytes'] and hashlib.sha256(content).hexdigest() == ref['sha256']
        return content
    bundle = json.loads(read(source['data']['code_ref']))
    from aps_app.projects.code.embedded import declaration
    description = declaration(read(bundle['files']['main.py']).decode())[3]
    generator = description['generators']['instruments']
    assert json.loads(read(bundle['files']['tuning.json'])) == {'settle_s': expected_settle}
    assert generator['data_files'] == ['tuning.json']
    expected = generator['execution']
    for key in ('argv', 'environment', 'inputs', 'seed'):
        assert expected[key] == source['data'][key]
    assert expected['runtime_digest'] == preparation['execution_requirements']['environment_digest']
    assert expected['runtime_digest'] == preparation['provenance']['environment']['manifest_digest']
    evidence = {'status': 'PASS', 'project_id': report['project_id'], 'preparation_job': report['preparationJob'],
        'graph_run': response['manifest']['name'], 'execution': expected, 'data_ref': bundle['files']['tuning.json'],
        'old_settle_s': 2, 'new_settle_s': expected_settle, 'result_revision': response['revision'],
        'derived_inputs': {'compiled_settle_s': expected_settle, 'plan_movement_settle_s': expected_settle, 'L3_telemetry_settle_s': expected_settle},
        'scientific_acceptance': False, 'target_acceptance': False, 'container_transport': report['container_transport']}
    (directory / 'dependency-evidence.json').write_text(json.dumps(evidence, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps({'status': 'PASS', 'old_settle_s': 2, 'new_settle_s': expected_settle, 'preparation_job': report['preparationJob']}))


if __name__ == '__main__':
    verify(Path(sys.argv[1]))
