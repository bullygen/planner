"""Compare both wheel payloads to their actual source owners, including schemas and UI assets."""

import argparse
import hashlib
import json
import zipfile
from pathlib import Path

from scripts.checks.build import checksum

ROOT = Path(__file__).resolve().parents[2]


def check(wheel, prefix, source):
    expected = {str(path.relative_to(source)): path for path in source.rglob('*')
                if path.is_file() and '__pycache__' not in path.parts and path.suffix not in {'.pyc', '.so'}}
    observed, extensions = {}, []
    with zipfile.ZipFile(wheel) as archive:
        for member in archive.infolist():
            if member.is_dir():
                continue
            path = Path(member.filename)
            if path.parts[0].endswith('.dist-info'):
                continue
            if path.parts[0] != prefix:
                raise ValueError(f'2659_CHECK_WHEEL_NAMESPACE: Foreign wheel namespace: {member.filename}')
            relative = str(Path(*path.parts[1:]))
            if path.suffix == '.so':
                extensions.append(member.filename)
                continue
            with archive.open(member) as stream:
                value = hashlib.file_digest(stream, 'sha256').hexdigest()
            if relative in expected and value != checksum(expected[relative]):
                raise ValueError(f'2657_CHECK_WHEEL_CONTENT: Source/wheel mismatch: {member.filename}')
            observed[relative] = value
    if differences := expected.keys() ^ observed.keys():
        raise ValueError(f'2657_CHECK_WHEEL_CONTENT: Source/wheel file list differs: {sorted(differences)}')
    if (prefix == 'planner' and (len(extensions) != 1 or '/_resource_core.' not in extensions[0])
            or prefix != 'planner' and extensions):
        raise ValueError(f'2658_CHECK_WHEEL_EXTENSION: Check native modules for {prefix}: {extensions}')
    if prefix == 'planner' and any(path.endswith(('.js', '.html', '.css')) for path in observed):
        raise ValueError('2657_CHECK_WHEEL_CONTENT: Web content in planner wheel')
    if prefix == 'aps_app' and 'web_assets/index.html' not in observed:
        raise ValueError('2468_CHECK_APP_ENTRY: Missing web_assets/index.html')
    return {'wheel': str(wheel), 'sha256': checksum(wheel), 'size_bytes': wheel.stat().st_size,
            'source': str(source), 'source_files_verified': len(observed), 'extensions': extensions,
            'files': observed}


def main(owner):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--wheels', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    pattern, prefix, source = (('asc_mission_planner-*.whl', 'planner', ROOT / 'src/planner') if owner == 'planner'
                               else ('aps_app-*.whl', 'aps_app', ROOT / 'src/app/backend'))
    wheel, = args.wheels.glob(pattern)
    report = {'status': 'PASS', 'owner': owner, owner: check(wheel, prefix, source)}
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps({'status': report['status'], 'owner': owner,
                     'wheel': str(wheel), 'source_files_verified': report[owner]['source_files_verified']}, ensure_ascii=False))
