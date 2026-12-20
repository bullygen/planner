"""Execute one ordinary Python program; this process has no queue credentials."""

import argparse
import json
import os
import random
import runpy
import sys
from importlib import metadata
from pathlib import Path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--context', required=True, type=Path)
    parser.add_argument('--sandbox-parent', type=int)
    parser.add_argument('--disk-bytes', type=int)
    args = parser.parse_args()
    value = json.loads(args.context.read_text())
    if args.sandbox_parent is not None:
        try:
            from aps_app.scripts.sandbox import confine
            confine(args.context, value, args.sandbox_parent, args.disk_bytes)
        except Exception as error:
            print(f'1179_SCRIPT_ISOLATION_REQUIRED: Не удалось изолировать программу: {error}', file=sys.stderr)
            raise SystemExit(126) from error
    import planner
    if Path(planner.__file__).resolve() != Path(metadata.distribution('asc-mission-planner').locate_file('planner/__init__.py')).resolve():
        raise RuntimeError('1174_SCRIPT_ENVIRONMENT_INVALID: RunScript requires an installed planner distribution')
    from planner.ports.runtime_budget import install_budget
    from planner.runtime.compute_budget import RuntimeBudget
    install_budget(RuntimeBudget(Path(value['run_directory']), value['compute_budget']))
    os.environ['APS_JOB_ID'] = value['job_id']
    os.environ['APS_SCRIPT_CONTEXT'] = str(args.context)
    random.seed(value['seed'])
    code = Path(value['code_directory'])
    sys.path.insert(0, str(code))
    sys.argv = [str(code / value['entrypoint']), *value['argv']]
    runpy.run_path(sys.argv[0], run_name='__main__')


if __name__ == '__main__':
    main()
