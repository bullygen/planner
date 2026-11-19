"""Planner checks; source mode is explicit and never adds application sources."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from scripts.checks.tests import main

if __name__ == '__main__':
    main('planner')
