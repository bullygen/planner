"""Prepare/run/report only the planner test collection."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from scripts.checks.batches import main

if __name__ == '__main__':
    main('planner')
