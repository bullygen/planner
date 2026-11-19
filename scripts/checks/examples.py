"""Run current marked Python examples against an installed planner, one guarded cell at a time."""

import argparse
import hashlib
import json
import re
import sys
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BLOCK = re.compile(r'<!-- example: runnable ([a-z0-9_]+) -->\s*```python\n(.*?)\n```', re.DOTALL)


def examples(book=None):
    rows = []
    for path in sorted((ROOT / 'docs').rglob('*.md')):
        parts = path.relative_to(ROOT / 'docs').parts
        if parts[0] not in {'planner', 'app'} or 'sources' in parts or book is not None and parts[0] != book:
            continue
        for name, code in BLOCK.findall(path.read_text()):
            rows.append({'file': str(path.relative_to(ROOT)), 'name': name,
                         'code_sha256': hashlib.sha256(code.encode()).hexdigest()})
    assert len({(row['file'], row['name']) for row in rows}) == len(rows)
    return rows


def main(book):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=('prepare', 'run', 'report'))
    parser.add_argument('--directory', required=True, type=Path)
    parser.add_argument('--index', type=int)
    parser.add_argument('--rerun-directory', type=Path, action='append', default=[])
    args = parser.parse_args()
    work = args.directory.resolve()
    plan = work / 'plan.json'
    if args.mode == 'prepare':
        if plan.exists():
            raise SystemExit('Refusing to replace an example plan')
        rows = examples(book)
        work.mkdir(parents=True, exist_ok=True)
        plan.write_text(json.dumps(rows, ensure_ascii=False, indent=2) + '\n')
        print(json.dumps({'examples': len(rows)}))
        return
    rows = json.loads(plan.read_text())
    if args.mode == 'report':
        current = examples(book)
        history = {}
        for directory in [work, *args.rerun_directory]:
            for path in sorted(directory.glob('result-*.json')):
                record = json.loads(path.read_text()) | {'evidence': str(path)}
                history.setdefault((record['file'], record['name']), []).append(record)
        expected = {(row['file'], row['name']): row['code_sha256'] for row in current}
        latest = {key: records[-1] for key, records in history.items()}
        failed = [record for key, record in latest.items() if record['exit_code'] != 0
                  or record['code_sha256'] != expected.get(key)]
        missing = [list(key) for key in expected if key not in latest]
        complete = not failed and not missing and latest.keys() == expected.keys()
        report = {'status': 'PASS' if complete else 'INCOMPLETE', 'examples': len(current),
                  'observed': len(latest), 'passed': sum(record['exit_code'] == 0 and
                    record['code_sha256'] == expected.get(key) for key, record in latest.items()),
                  'current_source_coverage': complete, 'original_plan_changed': current != rows,
                  'scientific_acceptance': False, 'missing': missing, 'failures': failed,
                  'reruns': [{'file': key[0], 'name': key[1], 'attempts': records}
                             for key, records in history.items() if len(records) > 1]}
        (work / 'summary.json').write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
        print(json.dumps({key: value for key, value in report.items() if key != 'reruns'}, ensure_ascii=False))
        raise SystemExit(0 if complete else 1)
    row = rows[args.index]
    receipt = work / f'result-{args.index:03d}.json'
    if receipt.exists():
        raise SystemExit('Refusing to replace a completed example receipt')
    import planner
    assert sys.flags.isolated and Path(planner.__file__).resolve().is_relative_to(Path(sys.prefix).resolve())
    code, = [code for name, code in BLOCK.findall((ROOT / row['file']).read_text()) if name == row['name']]
    assert hashlib.sha256(code.encode()).hexdigest() == row['code_sha256']
    started = time.monotonic()
    result = {**row, 'package': planner.__file__, 'exit_code': 1, 'scientific_acceptance': False}
    try:
        # Explicitly marked repository examples, checksum-checked above, run only
        # under local_check. This is verification tooling, not an app evaluator.
        exec(compile(code, row['file'] + ':' + row['name'], 'exec'), {'__name__': '__documentation_example__'})  # noqa: S102
        result['exit_code'] = 0
    except Exception:
        result['error'] = traceback.format_exc()
        raise
    finally:
        result['seconds'] = time.monotonic() - started
        receipt.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n')
        print(json.dumps({key: result[key] for key in ('file', 'name', 'exit_code', 'seconds')}))
