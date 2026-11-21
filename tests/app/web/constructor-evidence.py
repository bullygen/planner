"""Capture a saved scenario in the installed app, without queueing another run."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fixture_api import api_session

parser = argparse.ArgumentParser(description=__doc__)
for key in ('fixture', 'output', 'project', 'branch', 'revision', 'graph', 'title'):
    parser.add_argument('--' + key, required=True)
args = parser.parse_args()
output = Path(args.output).resolve()
output.mkdir(parents=True, exist_ok=True)
with api_session(Path(args.fixture).resolve(), '--resume') as (url, session):
    base = f'/api/v1/projects/{args.project}/branches/{args.branch}'
    head = session.get(base).raise_for_status().json()
    if head['revision'] != args.revision:
        raise ValueError('Branch moved from the requested revision')
    item = head['project']['items'][args.graph]
    if item['type'] != 'PipelineDefinition':
        raise ValueError('Expected a saved PipelineDefinition')
    subprocess.run(['build/tools/node-v26.13.1-linux-x64/bin/node', Path(__file__).with_suffix('.mjs'),
                    url, output, args.project, args.branch, args.revision, args.graph, args.title,
                    json.dumps(list(item['steps']))], check=True)
