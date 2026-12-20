"""Package the private APS extension with pinned vsce; preserve source/artifact receipts."""

import argparse
import hashlib
import json
import os
import subprocess
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / 'src/app/ide_extension'


def sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if 'aps-local-check-' not in Path('/proc/self/cgroup').read_text():
        raise SystemExit('2480_CHECK_GUARD_REQUIRED: Run through scripts/local_check.py')
    package_extension(args.output.resolve())


def package_extension(output):
    output.mkdir(parents=True, exist_ok=True)
    package = json.loads((SOURCE / 'package.json').read_text())
    lock = json.loads((SOURCE / 'package-lock.json').read_text())
    toolchain = json.loads((ROOT / 'src/app/web/toolchain.json').read_text())
    node = ROOT / 'build/tools' / ('node-' + toolchain['version'] + '-linux-x64/bin/node')
    version = subprocess.check_output([node, '--version'], text=True).strip()
    if version != toolchain['version']:
        raise SystemExit('2488_CHECK_NODE_RUNTIME: Unexpected Node version')
    vsce = json.loads((SOURCE / 'node_modules/@vscode/vsce/package.json').read_text())
    if not vsce['version'] == package['devDependencies']['@vscode/vsce'] == lock['packages']['node_modules/@vscode/vsce']['version']:
        raise SystemExit('2652_CHECK_VSCE_VERSION: Install VSCE from the extension lock file')
    artifact = output / f'{package["name"]}-{package["version"]}.vsix'
    if artifact.exists():
        raise SystemExit('2455_BUILD_OUTPUT_OCCUPIED: Choose a fresh output; do not replace an earlier receipt')
    env = dict(os.environ, PATH=str(node.parent) + os.pathsep + os.environ['PATH'], NODE_OPTIONS='--max-old-space-size=384')
    subprocess.run([node, 'node_modules/@vscode/vsce/vsce', 'package', '--no-dependencies',
        '--allow-missing-repository', '--out', artifact], cwd=SOURCE, env=env, check=True)
    with zipfile.ZipFile(artifact) as archive:
        members = {name: hashlib.sha256(archive.read(name)).hexdigest() for name in archive.namelist() if not name.endswith('/')}
        for name in ('extension.cjs', 'presentation.cjs', 'scm.cjs', 'client.cjs', 'project.cjs', 'merge.cjs', 'live-preview.cjs', 'tls.cjs', 'package.json', 'README.md', 'LICENSE.txt'):
            target = 'readme.md' if name == 'README.md' else name
            if members.get('extension/' + target) != sha(SOURCE / name):
                raise SystemExit(f'2653_CHECK_VSIX_CONTENT: Check the packaged file {target}')
        if any('/node_modules/' in name for name in members):
            raise SystemExit('2654_CHECK_VSIX_DEPENDENCIES: Build dependencies leaked into VSIX')
    receipt = {'status': 'PASS', 'artifact': str(artifact), 'sha256': sha(artifact),
        'bytes': artifact.stat().st_size, 'members': members, 'node': version, 'vsce': vsce['version'],
        'sources': {str(path.relative_to(ROOT)): sha(path) for path in sorted(SOURCE.iterdir()) if path.is_file()},
        'build_dependencies': [{key: row[key] for key in ('name', 'version', 'resolved', 'integrity', 'license') if key in row}
            | {'path': path} for path, row in lock['packages'].items() if path]}
    (output / 'extension.json').write_text(json.dumps(receipt, indent=2) + '\n')
    print(json.dumps({'status': 'PASS', 'artifact': str(artifact), 'sha256': receipt['sha256']}))


if __name__ == '__main__':
    main()
