"""Pinned app frontend toolchain; every local command stays inside local_check."""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import tarfile
from pathlib import Path
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[2]
WEB = ROOT / 'src/app/web'
ASSETS = ROOT / 'src/app/backend/web_assets'


def schema_sources():
    names = ('scripts/app/export_form_schemas.py', 'src/app/backend/projects/catalogue/forms.py',
             'src/app/backend/projects/catalogue/manifest.py', 'src/app/web/compile-forms.mjs',
             'src/app/web/package-lock.json')
    return {name: checksum(ROOT / name) for name in names}


def verify_schemas():
    receipt = json.loads((WEB / 'generated/receipt.json').read_text())
    if receipt['sources'] != schema_sources() or receipt['schemas_sha256'] != checksum(WEB / 'generated/schemas.json'):
        raise RuntimeError('2478_CHECK_FORM_SCHEMAS: Form validators are stale: run check_web.py schemas --planner-python ...')


def checksum(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def source_hashes():
    paths = list((WEB / 'src').rglob('*')) + list((WEB / 'generated').glob('*')) + [WEB / name for name in
        ('package.json', 'package-lock.json', 'tsconfig.json', 'vite.config.ts', 'index.html', 'toolchain.json', 'compile-forms.mjs','build-orbit.mjs','orbit-runtime.mjs')]
    paths.append(WEB.parent / 'ide_extension/presentation.cjs')
    return {os.path.relpath(path, WEB): checksum(path) for path in sorted(paths) if path.is_file()}


def verify_assets():
    verify_schemas()
    manifest = json.loads((ASSETS / 'build-manifest.json').read_text())
    if manifest['sources'] != source_hashes():
        raise RuntimeError('2525_CHECK_WEB_ASSETS: Web assets are stale: run scripts/app/check_web.py build before packaging app')
    for name, expected in manifest['assets'].items():
        if checksum(ASSETS / name) != expected:
            raise RuntimeError('2526_CHECK_WEB_ASSET_HASH: Web asset hash mismatch: ' + name)


def notices():
    lock = json.loads((WEB / 'package-lock.json').read_text())
    packages, texts = [], []
    for relative, metadata in sorted(lock['packages'].items()):
        if not relative:
            continue
        directory = WEB / relative
        if not directory.is_dir():  # optional binaries for another OS/architecture
            continue
        package = json.loads((directory / 'package.json').read_text())
        license_id = package.get('license')
        selected_license = {'(MPL-2.0 OR Apache-2.0)': 'Apache-2.0',
                            '(MIT OR Apache-2.0)': 'MIT', '(Apache-2.0 OR MIT)': 'MIT'}.get(license_id, license_id)
        if (selected_license not in {'MIT', 'ISC', 'Apache-2.0', 'BSD-2-Clause', 'BSD-3-Clause', '0BSD', 'Python-2.0', 'OFL-1.1', '(MIT AND Zlib)'}
                and not (selected_license == 'MPL-2.0' and (metadata.get('dev') or package['name'] == 'pyodide'))):
            raise RuntimeError(f'2485_CHECK_LICENSE: License needs review: {relative}: {license_id}')
        found = [path for path in directory.iterdir() if path.is_file() and path.name.lower().startswith(('license', 'licence', 'copying'))]
        row = {'name': package['name'], 'version': package['version'], 'license': license_id,
            'selected_license': selected_license,
            'integrity': metadata.get('integrity'), 'resolved': metadata.get('resolved'),
            'development': metadata.get('dev', False), 'license_files': {path.name: checksum(path) for path in found}}
        packages.append(row)
        texts.append(f'{row["name"]} {row["version"]} — {license_id}\n' + '\n'.join(path.read_text(errors='replace') for path in found))
    return {'format_id': 'aps-web-dependencies-1.0', 'packages': packages}, '\n\n'.join(texts) + '\n'


def build_browser_python():
    """Package the runtime and a matching NumPy wheel. No external runtime requests."""
    source = WEB / 'node_modules/pyodide'
    target = WEB / 'dist'
    version = json.loads((source / 'package.json').read_text())['version']
    for name in ('pyodide.asm.wasm', 'python_stdlib.zip', 'pyodide-lock.json'):
        shutil.copyfile(source / name, target / name)
    scripts = (source / 'pyodide.js', source / 'pyodide.asm.js', WEB / 'src/workspace/editor/local-worker.js')
    (target / 'local-python.js').write_bytes(b'\n'.join(path.read_bytes() for path in scripts))
    numpy = json.loads((source / 'pyodide-lock.json').read_text())['packages']['numpy']
    expected = json.loads((WEB / 'toolchain.json').read_text())['numpy']
    if any(numpy[key] != value for key, value in expected.items()):
        raise RuntimeError('2495_CHECK_PYODIDE_LOCK: Check the NumPy version and checksum after changing Pyodide')
    wheel = source / numpy['file_name']
    if not wheel.exists() or checksum(wheel) != numpy['sha256']:
        url = f"https://cdn.jsdelivr.net/pyodide/v{version}/full/{wheel.name}"
        with urlopen(url, timeout=30) as response:
            data = response.read(16 * 1024**2)
        if hashlib.sha256(data).hexdigest() != numpy['sha256']:
            raise RuntimeError('2489_CHECK_NUMPY_WHEEL: NumPy wheel does not match the Pyodide package lock')
        wheel.write_bytes(data)
    shutil.copyfile(wheel, target / 'numpy.whl')
    return {
        'name': 'numpy', 'version': numpy['version'], 'license': 'BSD-3-Clause',
        'selected_license': 'BSD-3-Clause', 'integrity': 'sha256-' + numpy['sha256'],
        'resolved': f"https://cdn.jsdelivr.net/pyodide/v{version}/full/{wheel.name}",
        'development': False, 'license_files': {},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('bootstrap', 'install', 'schemas', 'build', 'check', 'test', 'browser-install'))
    parser.add_argument('--planner-python', type=Path, help='Installed planner interpreter for form metadata')
    args = parser.parse_args()
    if 'aps-local-check-' not in Path('/proc/self/cgroup').read_text():
        raise SystemExit('2480_CHECK_GUARD_REQUIRED: Run through python3 scripts/local_check.py -- ...')
    run_action(args.action, planner_python=args.planner_python)


def run_action(action, *, planner_python=None):
    """Build steps shared by the bounded checkout CLI and the image builder."""
    toolchain = json.loads((WEB / 'toolchain.json').read_text())
    node_root = ROOT / 'build/tools' / ('node-' + toolchain['version'] + '-linux-x64')
    if action == 'bootstrap':
        archive = node_root.parent / (node_root.name + '.tar.xz')
        archive.parent.mkdir(parents=True, exist_ok=True)
        if not archive.exists():
            with urlopen(toolchain['url'], timeout=20) as source, archive.open('wb') as target:
                shutil.copyfileobj(source, target, length=1024**2)
        if checksum(archive) != toolchain['sha256']:
            raise RuntimeError('2443_BUILD_ARTIFACT_HASH: Node archive checksum mismatch')
        if not node_root.exists():
            with tarfile.open(archive) as bundle:
                bundle.extractall(archive.parent, filter='data')
        return
    env = dict(os.environ, PATH=str(node_root / 'bin') + os.pathsep + os.environ['PATH'],
        NODE_OPTIONS='--max-old-space-size=512', GOMAXPROCS='1', RAYON_NUM_THREADS='1')
    observed = subprocess.check_output([node_root / 'bin/node', '--version'], text=True).strip()
    if observed != toolchain['version']:
        raise RuntimeError('2488_CHECK_NODE_RUNTIME: Unexpected Node runtime')
    if action == 'schemas':
        if not planner_python:
            raise ValueError('2456_BUILD_PLANNER_WHEEL_REQUIRED: schemas requires an installed planner wheel interpreter')
        if (WEB / 'generated').exists():
            shutil.rmtree(WEB / 'generated')
        subprocess.run([planner_python.absolute(), '-I', ROOT / 'scripts/app/export_form_schemas.py',
            '--output', WEB / 'generated/schemas.json'], check=True)
        subprocess.run([node_root / 'bin/node', 'compile-forms.mjs'], cwd=WEB, env=env, check=True)
        (WEB / 'generated/receipt.json').write_text(json.dumps({'sources': schema_sources(),
            'schemas_sha256': checksum(WEB / 'generated/schemas.json')}, indent=2) + '\n')
        return
    if action in ('build', 'check'):
        verify_schemas()
    if action == 'install':
        command = ['npm', 'ci', '--ignore-scripts', '--no-audit', '--no-fund', '--fetch-retries=0']
    elif action == 'browser-install':
        command = [str(node_root / 'bin/node'), 'node_modules/playwright/cli.js', 'install', 'chromium']
    else:
        command = ['npm', 'run', action]
    subprocess.run(command, cwd=WEB, env=env, check=True)
    if action == 'build':
        # Ship Cesium's prebuilt worker modules beside the lazy runtime, from the pinned npm package.
        cesium = WEB/'node_modules/cesium/Build/Cesium'
        destination = WEB/'dist/cesium'
        destination.mkdir(exist_ok=True)
        subprocess.run([node_root/'bin/node', 'build-orbit.mjs'], cwd=WEB, env=env, check=True)
        for notice in ('LICENSE.md','ThirdParty.json','ThirdParty.extra.json'):
            shutil.copy2(cesium.parents[1]/notice,destination/notice)
        for directory in ('Workers','Assets','ThirdParty'):
            shutil.copytree(cesium/directory,destination/directory)
        sbom, licenses = notices()
        sbom['packages'].append(build_browser_python())
        licenses += ('\nPyodide (MPL-2.0) https://www.mozilla.org/MPL/2.0/\n'
                     'Source: https://github.com/pyodide/pyodide/tree/' +
                     json.loads((WEB / 'node_modules/pyodide/package.json').read_text())['version'] +
                     '\nPython: https://docs.python.org/3/license.html\n')
        import zipfile
        with zipfile.ZipFile(WEB / 'dist/numpy.whl') as wheel:
            licenses += '\n'.join(wheel.read(n).decode() for n in wheel.namelist()
                                   if '.dist-info/' in n and 'LICENSE' in n)
        (WEB / 'dist/dependencies.json').write_text(json.dumps(sbom, indent=2) + '\n')
        (WEB / 'dist/THIRD_PARTY_NOTICES.txt').write_text(licenses)
        # This generated directory belongs only to this build routine.
        if ASSETS.exists():
            shutil.rmtree(ASSETS)
        shutil.copytree(WEB / 'dist', ASSETS)
        manifest = {'format_id': 'aps-web-build-1.0', 'sources': source_hashes(),
            'toolchain': toolchain, 'assets': {str(path.relative_to(ASSETS)): checksum(path)
                for path in sorted(ASSETS.rglob('*')) if path.is_file()}}
        (ASSETS / 'build-manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
        verify_assets()
        print(json.dumps({'status': 'PASS', 'source_files': len(manifest['sources']), 'packages': len(sbom['packages']),
            'asset_bytes': sum(path.stat().st_size for path in ASSETS.rglob('*') if path.is_file())}))


if __name__ == '__main__':
    main()
