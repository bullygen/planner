"""Build separate APS wheels and install documented providers into a wheel consumer.

Run one step at a time through local_check. The minimal-library venv is tested
separately. This full scientific consumer reuses already installed dependencies
from .venv through a recorded .pth, but installs planner, aps_app and provider
wheels into its own site-packages. It never adds the checkout's src to sys.path.
"""

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROVIDERS = (
    ('L1_optimizer', 'scipy_plan_optimizer', 'optimization/07_external_optimizer.py'),
    ('L2_scheduler', 'scipy_scheduler_example', 'optimization/08_external_scheduler.py'),
    ('L3_simulator', 'mujoco_planner_example', 'mechanics/01_mujoco_example.py'),
    ('L4_science', 'scipy_spectrum_example', 'antenna/16_external_spectrum.py'),
    ('L5_training', 'external_ppo_example', 'antenna/15_external_ppo.py'),
)


def run(*arguments):
    subprocess.run([str(arg) for arg in arguments], cwd=ROOT, check=True)


def checksum(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def receipt(path):
    return {'file': str(path), 'sha256': checksum(path), 'size_bytes': path.stat().st_size}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('step', choices=('core', 'app', 'environment', 'providers'))
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    work = args.output.resolve()
    work.mkdir(parents=True, exist_ok=True)
    wheels = work / 'wheels'
    wheels.mkdir(exist_ok=True)
    if args.step == 'core':
        if list(wheels.glob('asc_mission_planner-*.whl')):
            raise SystemExit('Use a new output directory for a new core build')
        with tempfile.TemporaryDirectory(prefix='core-build-', dir=work) as staging:
            run(sys.executable, 'setup.py', '--quiet', 'build', '--build-base', Path(staging) / 'build',
                'bdist_wheel', '--bdist-dir', Path(staging) / 'stage', '--dist-dir', wheels)
        wheel, = wheels.glob('asc_mission_planner-*.whl')
        (work / 'core-wheel.json').write_text(json.dumps(receipt(wheel), indent=2) + '\n')
    elif args.step == 'app':
        if list(wheels.glob('aps_app-*.whl')):
            raise SystemExit('Use a new output directory for a new app build')
        # Copy only packaging and package sources into private staging, excluding
        # existing egg-info/build outputs that could retain removed modules.
        with tempfile.TemporaryDirectory(prefix='app-build-', dir=work) as staging:
            staging = Path(staging)
            shutil.copy2(ROOT / 'src/app/pyproject.toml', staging / 'pyproject.toml')
            shutil.copytree(ROOT / 'src/app/backend/aps_app', staging / 'backend/aps_app',
                            ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
            run(sys.executable, '-m', 'pip', 'wheel', '--no-deps', '--no-build-isolation',
                '--wheel-dir', wheels, staging)
        wheel, = wheels.glob('aps_app-*.whl')
        (work / 'app-wheel.json').write_text(json.dumps(receipt(wheel), indent=2) + '\n')
    elif args.step == 'environment':
        environment = work / 'venv'
        if environment.exists():
            raise SystemExit('Refusing to overwrite a consumer environment')
        run(sys.executable, '-m', 'venv', environment)
        site, = (environment / 'lib').glob('python*/site-packages')
        dependencies, = (ROOT / '.venv/lib').glob('python*/site-packages')
        (site / 'scientific-dependencies.pth').write_text(str(dependencies.resolve()) + '\n')
        core, = wheels.glob('asc_mission_planner-*.whl')
        application, = wheels.glob('aps_app-*.whl')
        run(environment / 'bin/python', '-I', '-m', 'pip', 'install', '--ignore-installed',
            '--no-deps', '--no-index', '--no-compile', core, application)
        (work / 'environment.json').write_text(json.dumps({
            'python': str(environment / 'bin/python'), 'scientific_dependencies': str(dependencies.resolve()),
            'dependency_mode': 'existing installed packages via pth; not a clean dependency installation',
            'checkout_src_on_path': False, 'wheels': [receipt(core), receipt(application)],
        }, indent=2) + '\n')
    else:
        python = work / 'venv/bin/python'
        assert python.is_file(), 'Create the consumer environment first'
        if (work / 'providers.json').exists():
            raise SystemExit('Refusing to overwrite a provider build receipt')
        records = []
        for level, name, filename in PROVIDERS:
            guide = (ROOT / 'docs/planner' / level / 'external.md').read_text()
            manifests = re.findall(r'```toml\n(\[build-system\].*?)\n```', guide, re.DOTALL)
            assert len(manifests) == 1, level
            assert 'planner.plugins' in manifests[0] and 'mission_planner.plugins' not in manifests[0]
            directory = work / 'providers' / name
            source = directory / 'src' / name
            source.mkdir(parents=True)
            shutil.copy2(ROOT / 'tutorials' / filename, source / '__init__.py')
            (directory / 'pyproject.toml').write_text(manifests[0])
            output = directory / 'wheels'
            run(sys.executable, '-m', 'pip', 'wheel', '--no-deps', '--no-build-isolation',
                '--wheel-dir', output, directory)
            wheel, = output.glob('*.whl')
            run(python, '-I', '-m', 'pip', 'install', '--ignore-installed', '--no-deps',
                '--no-index', '--no-compile', wheel)
            records.append({'level': level, 'package': name, 'source': filename, **receipt(wheel)})
        (work / 'providers.json').write_text(json.dumps(records, indent=2) + '\n')
    print(json.dumps({'step': args.step, 'output': str(work), 'status': 'PASS'}))


if __name__ == '__main__':
    main()
