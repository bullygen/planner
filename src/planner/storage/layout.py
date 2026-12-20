"""Local APS data root. An explicit deployment root always takes precedence."""
import os
from pathlib import Path


def default_root():
    return Path(os.environ.get('MISSION_PLANNER_DATA') or 'build/aps')
