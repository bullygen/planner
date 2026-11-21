"""Compare both wheel payloads to their actual source owners, including schemas and UI assets."""

import argparse
import hashlib
import json
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def checksum(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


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
            assert path.parts[0] == prefix, ('foreign wheel namespace', member.filename)
            relative = str(Path(*path.parts[1:]))
            if path.suffix == '.so':
                extensions.append(member.filename)
                continue
            assert relative in expected, ('wheel contains an obsolete file', member.filename)
            with archive.open(member) as stream:
                value = hashlib.file_digest(stream, 'sha256').hexdigest()
            assert value == checksum(expected[relative]), ('source/wheel mismatch', member.filename)
            observed[relative] = value
    assert set(observed) == set(expected), ('missing files', sorted(set(expected) - observed.keys()))
    if prefix == 'planner':
        assert len(extensions) == 1 and '/_resource_core.' in extensions[0], extensions
        assert not any(path.endswith(('.js', '.html', '.css')) for path in observed)
        assert not any(path.startswith(('scenarios/', 'adapters/', 'security/', 'ui/')) for path in observed)
    else:
        assert not extensions
        assert 'web_assets/index.html' in observed
        assert not any(path.startswith(('ui/', 'legacy_views/')) for path in observed)
    return {'wheel': str(wheel), 'sha256': checksum(wheel), 'size_bytes': wheel.stat().st_size,
            'source': str(source), 'source_files_verified': len(observed), 'extensions': extensions,
            'files': observed}


def main(owner):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--wheels', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    pattern, prefix, source = (('asc_mission_planner-*.whl', 'planner', ROOT / 'src/planner') if owner == 'planner'
                               else ('aps_app-*.whl', 'aps_app', ROOT / 'src/app/backend/aps_app'))
    wheel, = args.wheels.glob(pattern)
    report = {'status': 'PASS', 'owner': owner, owner: check(wheel, prefix, source)}
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps({'status': report['status'], 'owner': owner,
                     'wheel': str(wheel), 'source_files_verified': report[owner]['source_files_verified']}, ensure_ascii=False))
