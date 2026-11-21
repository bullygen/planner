"""Create a private two-account installed-wheel fixture and exercise its browser routes."""

import json
from pathlib import Path
import subprocess
import sys

from planner.client import RemotePlanner

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fixture_api import api_session, credential


def main(directory):
    directory.mkdir(parents=True, exist_ok=False)
    with api_session(directory) as (url, session):
        created = session.post('/api/v1/projects', json={'title': 'Совместное наблюдение'}).raise_for_status().json()
        project, initial = created['project_id'], created['revision']
        with credential(session, project, ['read', 'fork', 'edit']) as token:
            with RemotePlanner(url, project_id=project, token=token, allow_insecure=True) as remote:
                remote.fork(initial, 'laboratory')
                revision = initial
                for name in ('visible', 'private-receiver'):
                    row = remote.configure('laboratory', revision, {'type': 'DataProduct', 'name': name,
                        'format_id': 'collaboration-check', 'data': {'duration_s': 25}})
                    revision = row['revision']
                lineage = remote.history(revision)['revisions']
                assert lineage[-1]['id'] == initial and len(lineage) == 3
                assert len(remote.branches()['branches']) == 2
                assert remote.compare_revisions(initial, revision)['changes']
        (directory / 'project.json').write_text(json.dumps({'project_id': project, 'initial': initial,
            'visible': lineage[1]['id'], 'head': revision}))
        node = Path('build/tools/node-v26.13.1-linux-x64/bin/node')
        subprocess.run([node, Path(__file__).with_suffix('.mjs'), url, directory], check=True)


if __name__ == '__main__':
    main(Path(sys.argv[1]).resolve())
