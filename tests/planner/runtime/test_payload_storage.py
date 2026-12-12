"""Lazy blobs проходят через настоящий MSB pipeline и переживают закрытие проекта."""

import pytest

from tests.planner.astrometry.ariadna_cases import scientific_intent

from planner import MissionPlanner
from planner.storage import ProjectStore, read_item


def test_large_results_are_refs_and_rehydrate_after_reopen(tmp_path):
    """Даже принудительное externalize маленьких массивов сохраняет numerical output."""
    store = ProjectStore(tmp_path)
    project = store.create("lazy")
    # A portable project can omit empty directories.
    (store.project_path("lazy") / "tmp").rmdir()
    project = store.open("lazy")
    project.add_item(scientific_intent(scan_count=4))
    planner = MissionPlanner(project, artifact_store=store, payload_threshold_bytes=100)
    result = planner.evaluate(project.get_item("antenna-demo"))
    assert result.feasible and result.science.payload_refs
    assert result.science.inference == {}
    assert result.twin.telemetry == []
    assert result.twin.payload_refs
    materialized = planner.materialize(result)
    assert materialized.science.inference["covariance"]
    assert len(materialized.twin.telemetry) == 12
    store.save("lazy", project)
    reopened = store.open("lazy")
    rehydrated = MissionPlanner(reopened, artifact_store=store).materialize(reopened.get_item(result.name))
    assert rehydrated.to_dict() == materialized.to_dict()
    assert read_item(store, "lazy", result.name).to_dict() == result.to_dict()
    assert read_item(store, "lazy", result.name, materialize=True).to_dict() == materialized.to_dict()
    assert store.verify("lazy")["ok"]


def test_canonical_bytes_match_existing_content_addresses_without_opening_a_store():
    from hashlib import sha256
    from planner.domain.content import digest, iter_json_bytes, json_bytes
    value = {'ч': [False, 'x' * 70000], 'a': 1.0}
    expected = ('{"a":1.0,"ч":[false,"' + 'x' * 70000 + '"]}').encode()
    assert json_bytes(value) == b''.join(iter_json_bytes(value)) == expected
    assert digest(value) == digest(expected) == sha256(expected).hexdigest()
    with pytest.raises(ValueError):
        digest(float('nan'))
