"""Build/test the planner distribution without building or installing the application."""

import argparse
import json
import re
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from scripts.checks.build import default_dependencies, environment, receipt, run

PROVIDERS = (
    ('L1_optimizer', 'scipy_plan_optimizer', 'optimization/07_external_optimizer.py'),
    ('L2_scheduler', 'scipy_scheduler_example', 'optimization/08_external_scheduler.py'),
    ('L3_simulator', 'mujoco_planner_example', 'mechanics/01_mujoco_example.py'),
    ('L4_science', 'scipy_spectrum_example', 'antenna/16_external_spectrum.py'),
    ('L5_training', 'external_ppo_example', 'antenna/15_external_ppo.py'),
)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('step', choices=('wheel', 'environment', 'providers'))
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--minimal', action='store_true', help='Fresh base dependencies, without scientific/app packages')
    args = parser.parse_args()
    work = args.output.resolve()
    wheels = work / 'wheels'
    wheels.mkdir(parents=True, exist_ok=True)
    if args.step == 'wheel':
        if list(wheels.glob('asc_mission_planner-*.whl')):
            raise SystemExit('2455_BUILD_OUTPUT_OCCUPIED: Use a fresh output for a new planner build')
        with tempfile.TemporaryDirectory(prefix='planner-build-', dir=work) as staging:
            run(sys.executable, 'setup.py', '--quiet', 'build', '--build-base', Path(staging) / 'build',
                'bdist_wheel', '--bdist-dir', Path(staging) / 'stage', '--dist-dir', wheels)
        wheel, = wheels.glob('asc_mission_planner-*.whl')
        (work / 'planner-wheel.json').write_text(json.dumps(receipt(wheel), indent=2) + '\n')
    elif args.step == 'environment':
        wheel, = wheels.glob('asc_mission_planner-*.whl')
        environment(work, [wheel], dependency_site=None if args.minimal else default_dependencies())
    else:
        python = work / 'venv/bin/python'
        assert python.is_file(), 'Create the planner consumer first'
        assert not (work / 'providers.json').exists(), 'Use a fresh provider build output'
        records = []
        for level, name, filename in PROVIDERS:
            guide = (ROOT / 'docs/planner' / level / 'external.md').read_text()
            manifests = re.findall(r'```toml\n(\[build-system\].*?)\n```', guide, re.DOTALL)
            assert len(manifests) == 1 and 'planner.plugins' in manifests[0]
            directory = work / 'providers' / name
            source = directory / 'src' / name
            source.mkdir(parents=True)
            shutil.copy2(ROOT / 'tutorials' / filename, source / '__init__.py')
            (directory / 'pyproject.toml').write_text(manifests[0])
            run(sys.executable, '-m', 'pip', 'wheel', '--no-deps', '--no-build-isolation', '--wheel-dir', directory / 'wheels', directory)
            wheel, = (directory / 'wheels').glob('*.whl')
            run(python, '-I', '-m', 'pip', 'install', '--ignore-installed', '--no-deps', '--no-index', '--no-compile', wheel)
            records.append({'level': level, 'package': name, 'source': filename, **receipt(wheel)})
        (work / 'providers.json').write_text(json.dumps(records, indent=2) + '\n')
    print(json.dumps({'owner': 'planner', 'step': args.step, 'output': str(work), 'status': 'PASS'}))


if __name__ == '__main__':
    main()
