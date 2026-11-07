"""Выбор версии записи не зависит от порядка вставки или времени сохранения."""
from types import SimpleNamespace

import pytest

from mission_planner.domain import MissionProject, ModelRegistryEntry
from mission_planner.errors import PlannerError
from mission_planner.plugins.training.graph_transformer.inference.inference_request import model_entry


def record(name, state, parent=None, *, weights='same-weights'):
    return ModelRegistryEntry(name=name, state=state,
        contract={'model_id': 'one-trained-model', 'weights_sha256': weights},
        provenance={'parent_entry': parent} if parent else {})


def planner_with(*entries):
    project = MissionProject(name='model-versions')
    for entry in entries:
        project.add_item(entry)
    return SimpleNamespace(project=project)


def test_promotion_chain_selects_its_unique_last_version():
    experimental = record('original', 'EXPERIMENTAL')
    validated = record('validated', 'VALIDATED', 'original')
    production = record('production', 'PRODUCTION', 'validated')
    planner = planner_with(production, experimental, validated)
    assert model_entry(planner, 'one-trained-model').name == production.name


def test_retired_record_is_not_replaced_by_earlier_production():
    production = record('production', 'PRODUCTION')
    retired = record('retired', 'RETIRED', 'production')
    assert model_entry(planner_with(retired, production), 'one-trained-model').state == 'RETIRED'


@pytest.mark.parametrize('entries', [
    [record('original', 'EXPERIMENTAL'), record('branch-a', 'VALIDATED', 'original'),
     record('branch-b', 'REJECTED', 'original')],
    [record('first', 'EXPERIMENTAL'), record('second', 'EXPERIMENTAL')],
    [record('first', 'VALIDATED', 'second'), record('second', 'PRODUCTION', 'first')],
    [record('first', 'VALIDATED'), record('second', 'PRODUCTION', 'first', weights='different-weights')],
])
def test_branches_cycles_and_changed_weights_are_not_silently_selected(entries):
    with pytest.raises(PlannerError, match='MODEL_ENTRY_REQUIRED'):
        model_entry(planner_with(*entries), 'one-trained-model')
