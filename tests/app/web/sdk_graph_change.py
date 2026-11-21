"""Publish a diagram edit through installed planner[remote] while the IDE holds a conflicting draft."""

import json
import ssl
import sys

from planner.client import RemotePlanner


def main():
    config = json.load(sys.stdin)
    ca = ssl.create_default_context(cafile=config['ca'])
    with RemotePlanner(config['origin'], project_id=config['project'], token=config['token'], ssl_context=ca) as remote:
        name, revision = 'from_project_ide', config['revision']
        original = remote.workflow('work', name, revision=revision)
        workspace = remote.open_workspace('work', revision, graph_name=name)
        assert workspace.workspace_id == config['workspace']
        files = workspace.state()
        assert workspace.read_file(original['source_path'])['text'] == original['source_text']
        graph = original['entity']
        graph['name'] = 'graph_edit'
        graph['steps']['inspect_model']['attributes']['get'] = 'provenance'
        options = {'source_origin': name, 'request_key': 'sdk-to-ide'}
        accepted = remote.configure('work', revision, graph, **options)
        assert accepted == remote.configure('work', revision, graph, **options)
        new = remote.workflow('work', 'graph_edit', revision=accepted['revision'])
        assert new['scope'] == 'selected_function_region' and "get='provenance'" in new['source_text']
        assert workspace.state()['head_commit'] == files['head_commit']
        assert remote.workflow('work', name, revision=revision)['source_hash'] == original['source_hash']
        print(json.dumps({'status': 'PASS', 'workspace_id': workspace.workspace_id, 'project_id': config['project'],
            'base_revision': revision, 'new_revision': accepted['revision'], 'source_hash': new['source_hash'],
            'source_path': new['source_path'], 'nodes': list(new['source_map']), 'unchanged_private_commit': files['head_commit']}))


if __name__ == '__main__':
    main()
