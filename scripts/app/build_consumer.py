"""Build aps-app; consume an explicitly supplied planner wheel as a dependency."""

import argparse
import json
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from scripts.checks.build import default_dependencies, environment, receipt, run


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('step', choices=('wheel', 'environment'))
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--planner-wheel', type=Path, help='Required dependency artifact for environment; never built implicitly')
    parser.add_argument('--provider-wheel', type=Path, action='append', default=[])
    args = parser.parse_args()
    work = args.output.resolve()
    wheels = work / 'wheels'
    wheels.mkdir(parents=True, exist_ok=True)
    if args.step == 'wheel':
        from scripts.app.build_reference import build as build_reference
        build_reference()
        if (ROOT / 'src/app/web/package.json').is_file():
            from scripts.app.check_web import verify_assets
            verify_assets()
        if list(wheels.glob('aps_app-*.whl')):
            raise SystemExit('2455_BUILD_OUTPUT_OCCUPIED: Use a fresh output for a new app build')
        with tempfile.TemporaryDirectory(prefix='app-build-', dir=work) as staging:
            staging = Path(staging)
            for name in ('pyproject.toml', 'setup.py', 'LICENSE'):
                shutil.copy2(ROOT / 'src/app' / name, staging / name)
            shutil.copytree(ROOT / 'src/app/backend', staging / 'backend',
                ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
            run(sys.executable, '-m', 'pip', 'wheel', '--no-deps', '--no-build-isolation', '--wheel-dir', wheels, staging)
        wheel, = wheels.glob('aps_app-*.whl')
        (work / 'app-wheel.json').write_text(json.dumps(receipt(wheel), indent=2) + '\n')
    else:
        if args.planner_wheel is None or not args.planner_wheel.is_file():
            parser.error('2456_BUILD_PLANNER_WHEEL_REQUIRED: environment requires --planner-wheel from the independent planner build/release')
        application, = wheels.glob('aps_app-*.whl')
        selected = [args.planner_wheel.resolve(), application, *[path.resolve() for path in args.provider_wheel]]
        environment(work, selected, dependency_site=default_dependencies())
        (work / 'planner-dependency.json').write_text(json.dumps(receipt(args.planner_wheel), indent=2) + '\n')
    print(json.dumps({'owner': 'app', 'step': args.step, 'output': str(work), 'status': 'PASS'}))


if __name__ == '__main__':
    main()
