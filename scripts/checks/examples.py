"""Verify examples from the manuals and IDE against the installed packages."""

import argparse
import ast
from collections import Counter
import hashlib
import inspect
import json
from pathlib import Path
from pkgutil import resolve_name
import re
import sys
import time
import traceback

from scripts.checks.example_inputs import check_fixture, check_script

ROOT = Path(__file__).resolve().parents[2]
IDE = ROOT / 'src/app/ide_extension/README.md'
GUIDE = ROOT / 'docs/app/guide/code.md'
BLOCK = re.compile(r'^\s*```python[ \t]*\n(.*?)^```[ \t]*$', re.MULTILINE | re.DOTALL)
MARK = re.compile(r'<!-- example: (runnable|script|fixture|signature|fragment|remote|definition) ([a-zA-Z0-9_.,:]+) -->\s*\Z')


def blocks(path):
    text = path.read_text()
    relative = str(path.relative_to(ROOT))
    if path == IDE:
        scripts = {code: row['name'] for row, code in blocks(GUIDE) if row['kind'] == 'script'}
    matches = list(BLOCK.finditer(text))
    if len(matches) != sum(line.strip() == '```python' for line in text.splitlines()):
        raise ValueError(f'2532_DOC_EXAMPLE_FENCE: {relative}: проверьте границы примера Python')
    for match in matches:
        line = text.count('\n', 0, match.start(1))
        code = match[1].removesuffix('\n')
        if not code.strip():
            raise ValueError(f'2531_DOC_EXAMPLE_EMPTY: {relative}:{line}: пустой пример')
        if path == IDE:
            if code not in scripts:
                raise ValueError(f'2540_DOC_IDE_SOURCE: {relative}:{line}: пример IDE отличается от книги')
            kind, name = 'script', scripts[code]
        else:
            marker = MARK.search(text[:match.start()].rstrip())
            if not marker:
                raise ValueError(f'2534_DOC_EXAMPLE_MARKER: {relative}:{line}: укажите вид и имя проверки example')
            kind, name = marker.groups()
        yield {'file': relative, 'line': line, 'kind': kind, 'name': name,
               'code_sha256': hashlib.sha256(code.encode()).hexdigest()}, code


def examples(book=None):
    rows = []
    for section in ([book] if book else ['planner', 'app']):
        paths = sorted((ROOT / 'docs' / section).rglob('*.md'))
        if section == 'app':
            paths.append(IDE)
        for path in paths:
            if 'sources' not in path.relative_to(ROOT).parts:
                rows.extend(row for row, _ in blocks(path))
    if len({(row['file'], row['name']) for row in rows}) != len(rows):
        raise ValueError('2648_CHECK_EXAMPLE_DUPLICATE: Use unique example names within each file')
    return rows


def check_signatures(name, code):
    """Match the displayed call signatures without invoking scientific models."""
    module, symbols = name.split(':')
    calls = re.split(r'\n(?=\w)|(?<=\))\.(?=\w)', re.sub('#.*', '', code))
    for symbol, call in zip(symbols.split(','), calls, strict=True):
        target = resolve_name(module + ':' + symbol)
        function, arguments = call.split('(', 1)
        assert function.rsplit('.', 1)[-1] == symbol.rsplit('.', 1)[-1], (symbol, function)
        definition = ast.parse(f'def snippet({arguments.strip()}: pass').body[0].args
        signature = inspect.signature(target)
        params = dict(signature.parameters)
        params.pop('self', None)
        signature = signature.replace(parameters=params.values())
        positions = [item.arg for item in definition.args]
        keywords = [item.arg for item in definition.kwonlyargs]
        bound = signature.bind(*positions, **dict.fromkeys(keywords))
        assert list(bound.arguments)[:len(positions)] == positions, (positions, signature)
        defaults = [None] * (len(positions) - len(definition.defaults)) + definition.defaults
        for key, node in zip(positions + keywords, defaults + definition.kw_defaults, strict=True):
            if node is not None and ast.literal_eval(node) is not Ellipsis:
                assert params[key].default == ast.literal_eval(node), (key, signature)


def check_fragment(code, filename, *, remote):
    """Compile partial recipes and bind calls to imported APIs without external I/O."""
    tree = ast.parse(code, filename)
    compile(tree, filename, 'exec')
    namespace = {}
    if remote:
        from planner.client.remote import JobHandle, RemotePlanner, WorkspaceHandle
        namespace.update(job=JobHandle, remote=RemotePlanner, ws=WorkspaceHandle)
    for statement in tree.body:
        if isinstance(statement, (ast.Import, ast.ImportFrom)):
            exec(compile(ast.Module([statement], []), filename, 'exec'), namespace)
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        if isinstance(node.func, ast.Name):
            target = namespace.get(node.func.id)
        elif isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name) and node.func.value.id in namespace:
            target = getattr(namespace[node.func.value.id], node.func.attr)
        else:
            continue
        if target is not None:
            signature = inspect.signature(target)
            args = [None] * (len(node.args) + ('self' in signature.parameters))
            signature.bind(*args, **{key.arg: None for key in node.keywords if key.arg})


def verify(row, code):
    filename = f"{row['file']}:{row['line']}"
    kind, name = row['kind'], row['name']
    if kind == 'signature':
        check_signatures(name, code)
    elif kind in {'fragment', 'remote'}:
        check_fragment(code, filename, remote=kind == 'remote')
    elif kind == 'fixture':
        check_fixture(name, code)
    elif kind == 'script':
        check_script(name, compile(code, filename, 'exec'))
    else:
        assert kind in {'runnable', 'definition'}
        exec(compile(code, filename, 'exec'), {'__name__': '__documentation_example__'})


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
            raise SystemExit('2492_CHECK_PLAN_OCCUPIED: Refusing to replace an example plan')
        rows = examples(book)
        work.mkdir(parents=True, exist_ok=True)
        plan.write_text(json.dumps(rows, ensure_ascii=False, indent=2) + '\n')
        print(json.dumps({'examples': len(rows), 'kinds': Counter(row['kind'] for row in rows)}))
        return
    rows = json.loads(plan.read_text())
    if args.mode == 'report':
        current = examples(book)
        history = {}
        for directory in [work, *args.rerun_directory]:
            for path in sorted(directory.glob('result-*.json')):
                record = json.loads(path.read_text()) | {'evidence': str(path)}
                history.setdefault((record['file'], record['name']), []).append(record)
        expected = {(row['file'], row['name']): (row['kind'], row['code_sha256']) for row in current}
        latest = {key: records[-1] for key, records in history.items()}
        failed = [record for key, record in latest.items() if record['exit_code'] != 0
                  or (record.get('kind'), record['code_sha256']) != expected.get(key)]
        missing = [list(key) for key in expected if key not in latest]
        complete = not failed and not missing and latest.keys() == expected.keys()
        report = {'status': 'PASS' if complete else 'INCOMPLETE', 'examples': len(current),
                  'observed': len(latest), 'passed': len(latest) - len(failed),
                  'kinds': Counter(row['kind'] for row in current), 'current_source_coverage': complete, 'original_plan_changed': current != rows,
                  'scientific_acceptance': False, 'missing': missing, 'failures': failed,
                  'reruns': [{'file': key[0], 'name': key[1], 'attempts': records}
                             for key, records in history.items() if len(records) > 1]}
        (work / 'summary.json').write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
        print(json.dumps({key: value for key, value in report.items() if key != 'reruns'}, ensure_ascii=False))
        raise SystemExit(0 if complete else 1)
    row = rows[args.index]
    receipt = work / f'result-{args.index:03d}.json'
    if receipt.exists():
        raise SystemExit('2496_CHECK_RECEIPT_OCCUPIED: Refusing to replace a completed example receipt')
    import planner
    if not sys.flags.isolated or not Path(planner.__file__).resolve().is_relative_to(Path(sys.prefix).resolve()):
        raise SystemExit('2484_CHECK_ISOLATION_REQUIRED: Use python -I with the installed planner wheel')
    # Each row includes the SHA-256 of its Python block.
    code = next((code for item, code in blocks(ROOT / row['file']) if item == row), None)
    if code is None:
        raise SystemExit('2647_CHECK_EXAMPLE_CHANGED: Prepare a new plan for the changed example')
    started = time.monotonic()
    result = {**row, 'package': planner.__file__, 'exit_code': 1, 'scientific_acceptance': False}
    try:
        # Explicitly marked repository examples, checksum-checked above, run only
        # under local_check. This is verification tooling, not an app evaluator.
        verify(row, code)
        result['exit_code'] = 0
    except Exception:
        result['error'] = traceback.format_exc()
        raise
    finally:
        result['seconds'] = time.monotonic() - started
        receipt.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n')
        print(json.dumps({key: result[key] for key in ('file', 'name', 'exit_code', 'seconds')}))
