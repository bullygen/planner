"""The general constructor uses the same operation contracts as direct Python calls."""

import runpy
from pathlib import Path

from mission_planner.app.manipulator import MissionPlanner
from mission_planner.app.operation_catalogue import OperationBoundary, OperationCatalogue
from mission_planner.operations.contracts import planning_contracts
from mission_planner.plugins.experiment.system_tasks import TASKS as SYSTEM_TASKS
from mission_planner.plugins.science_channels import TASKS as SCIENCE_TASKS


def test_composed_workflow_uses_one_boundary_for_all_three_runs(tmp_path):
    """GDS → antenna model → nominal L4 → saved project; no experiment-specific validator."""
    class ValidatedPlanner(MissionPlanner):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            contracts = (*planning_contracts(), *(task.operation_descriptor('builtin', '1.0')
                          for task in (*SYSTEM_TASKS, *SCIENCE_TASKS)))
            self.add_interceptor(OperationBoundary(self, OperationCatalogue(contracts)))

    tutorial = Path(__file__).resolve().parents[2] / 'tutorials/scenarios/12_science_workflow.py'
    example = runpy.run_path(str(tutorial))['run_example']
    example.__globals__['MissionPlanner'] = ValidatedPlanner
    result = example(tmp_path)
    assert [row['seed'] for row in result] == [7, 8, 7]
    assert result[0]['result'] == result[2]['result']
    assert all(row['workflow_status'] == 'COMPLETE' and row['science_status'] == 'UNKNOWN'
               and row['processed_records'] == 1 for row in result)
