"""Собрать Workbench и книги для встроенного читателя документации."""

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from scripts.app.build_reference import build
from scripts.app.check_web import run_action


def main():
    if ('aps-local-check-' not in Path('/proc/self/cgroup').read_text()
            and not any(p.exists() for p in (Path('/run/.containerenv'), Path('/.dockerenv')))):
        raise SystemExit('2480_CHECK_GUARD_REQUIRED: Local builds run through scripts/local_check.py')
    for action in ('bootstrap', 'install', 'schemas', 'build'):
        run_action(action, planner_python=Path(sys.executable))
    build()


if __name__ == '__main__':
    main()
