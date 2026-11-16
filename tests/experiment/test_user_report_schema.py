"""The notebook owns a report's fields/schema; library operations only validate and store it."""
import runpy
from pathlib import Path
import pytest

from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import MissionProject, DataProduct
from fixtures.saved_evaluations import antenna_evaluation, svlbi_evaluation


@pytest.mark.parametrize('file,builder,source', [
    ('tutorials/antenna/13_antenna_report.py', 'report_from_evaluation', antenna_evaluation),
    ('tutorials/scenarios/11_svlbi_image_example.py', 'make_report', svlbi_evaluation),
])
def test_user_defined_report_is_a_validated_product_without_experiment_task(file, builder, source):
    example = runpy.run_path(file)
    project = MissionProject(name='notebook-reports')
    evaluation = source()
    before = evaluation.to_dict()
    project.add_item(evaluation)
    planner = MissionPlanner(project)
    product = example[builder](planner, evaluation)
    assert evaluation.to_dict() == before
    assert DataProduct.from_dict(product.to_dict()).data_schema == example.get('SCHEMA', example.get('REPORT_SCHEMA'))
    assert project.get_item(product.name).data == product.data
    assert not {'antenna_report', 'svlbi_report', 'spacecraft_report'} & planner.registry.describe_tasks().keys()
    assert not list(Path('src/mission_planner/plugins/experiment').rglob('*-plan-result-*.schema.json'))
