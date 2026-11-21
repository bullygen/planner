"""Stage verified code-server and the APS extension for the dedicated workspace image."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from scripts.app.build_ide import SOURCE, package_extension, sha


def stage(output, archive=None):
    runtime = json.loads((SOURCE/'runtime.json').read_text())
    version = json.loads((ROOT/'src/app/web/toolchain.json').read_text())['version']
    nodebin = ROOT/'build/tools'/f'node-{version}-linux-x64/bin'
    env = dict(os.environ, PATH=str(nodebin)+os.pathsep+os.environ['PATH'])
    output.mkdir(parents=True, exist_ok=True)
    if any(output.iterdir()):
        raise ValueError('Use an empty output directory for the workspace image payload')
    with tempfile.TemporaryDirectory(dir=output.parent) as scratch:
        work = Path(scratch)
        if archive is None:
            archive = work/'code-server.tar.gz'
            with urlopen(runtime['url'], timeout=30) as source, archive.open('xb') as target:
                while block := source.read(1024**2):
                    if target.tell()+len(block)>runtime['size_bytes']:
                        raise ValueError('code-server download exceeds the pinned size')
                    target.write(block)
        if archive.stat().st_size!=runtime['size_bytes'] or sha(archive)!=runtime['sha256']:
            raise ValueError('code-server archive differs from runtime.json')
        subprocess.run([nodebin/'npm','ci','--ignore-scripts','--no-audit','--no-fund','--fetch-retries=0'], cwd=SOURCE, env=env, check=True)
        package_extension(work/'vsix')
        receipt = json.loads((work/'vsix/extension.json').read_text())
        with tarfile.open(archive, 'r:gz') as tar:
            tar.extractall(work/'runtime', filter='data')
        distributions = list((work/'runtime').iterdir())
        if len(distributions)!=1 or not (distributions[0]/'bin/code-server').is_file():
            raise ValueError('Unexpected code-server archive layout')
        payload = work/'payload'
        payload.mkdir()
        distributions[0].rename(payload/'code-server')
        binary = payload/'code-server/bin/code-server'
        install_env = dict(env, XDG_CONFIG_HOME=str(work/'config'), XDG_DATA_HOME=str(work/'data'))
        subprocess.run([binary,'--user-data-dir',work/'user','--extensions-dir',payload/'extensions',
                        '--install-extension',receipt['artifact']],env=install_env,check=True)
        result = subprocess.check_output([binary,'--version'],env=install_env,text=True)
        if runtime['version'] not in result or not list((payload/'extensions').glob('*/scm.cjs')):
            raise ValueError('Installed IDE or SCM extension does not match the image payload')
        (payload/'receipt.json').write_text(json.dumps({'code_server':runtime,'version_output':result.strip(),
            'vsix_sha256':receipt['sha256'],'vsix_members':receipt['members']},indent=2)+'\n')
        for item in payload.iterdir():
            item.rename(output/item.name)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--archive', type=Path, help='Use the pinned code-server archive already on disk')
    args = parser.parse_args()
    if 'aps-local-check-' not in Path('/proc/self/cgroup').read_text() and not any(
            p.exists() for p in (Path('/run/.containerenv'), Path('/.dockerenv'))):
        raise SystemExit('Local builds run through scripts/local_check.py')
    stage(args.output.resolve(), args.archive.resolve() if args.archive else None)
