"""Shared mechanics for isolated wheel consumers; ownership is selected by each entrypoint."""

import hashlib
import json
import subprocess
import tempfile
from contextlib import contextmanager
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


@contextmanager
def app_source():
    """Expose the checkout under the import name used by installed packages."""
    with tempfile.TemporaryDirectory(prefix='aps-source-') as directory:
        (Path(directory) / 'aps_app').symlink_to(ROOT / 'src/app/backend', target_is_directory=True)
        yield directory


def run(*arguments):
    subprocess.run([str(arg) for arg in arguments], cwd=ROOT, check=True)


def checksum(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def receipt(path):
    path = Path(path).resolve()
    return {'file': str(path), 'sha256': checksum(path), 'size_bytes': path.stat().st_size}


def environment(output, wheels, *, dependency_site=None):
    target = output / 'venv'
    if target.exists():
        raise SystemExit('2455_BUILD_OUTPUT_OCCUPIED: Refusing to overwrite an existing consumer')
    run(sys.executable, '-m', 'venv', target)
    if dependency_site is not None:
        site, = (target / 'lib').glob('python*/site-packages')
        (site / 'verification-dependencies.pth').write_text(str(Path(dependency_site).resolve()) + '\n')
    arguments = ['--no-deps', '--no-index'] if dependency_site is not None else []
    run(target / 'bin/python', '-I', '-m', 'pip', 'install', '--ignore-installed', '--no-compile', *arguments, *wheels)
    value = {'python': str((target / 'bin/python').absolute()), 'dependency_site': str(dependency_site) if dependency_site else None,
        'dependency_mode': 'prior dependencies via pth; not a clean dependency installation' if dependency_site else 'fresh pip dependencies',
        'checkout_src_on_path': False, 'wheels': [receipt(wheel) for wheel in wheels]}
    (output / 'environment.json').write_text(json.dumps(value, indent=2) + '\n')


def default_dependencies():
    site, = (ROOT / '.venv/lib').glob('python*/site-packages')
    return site
