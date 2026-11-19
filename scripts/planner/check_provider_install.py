"""Validate installed L1-L5 providers through the independent local planner API."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from scripts.checks.provider_cases import main

if __name__ == '__main__':
    main()
