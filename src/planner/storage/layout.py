"""Local APS data root. An explicit deployment root always takes precedence."""
import os
from pathlib import Path


def default_root():
    configured = os.environ.get('MISSION_PLANNER_DATA')
    if configured:
        return Path(configured)
    root = Path('build/aps')
    # Existing installations must not appear empty after upgrading.
    legacy = Path('data')
    if not root.exists() and ((legacy/'projects').is_dir() or (legacy/'system/jobs.sqlite').is_file()
                              or (legacy/'aps.sqlite').is_file()):
        return legacy
    return root
