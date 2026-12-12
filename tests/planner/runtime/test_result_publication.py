"""Publication contracts concern storage identity, not the scientific validity of these literal arrays."""

import pytest

from planner import MissionPlanner
from planner.domain import DataProduct, ScienceEvaluation
from planner.errors import PlannerError
from planner.integration import ApplicationPlugin, ScenarioTask
from planner.storage.local_project_store import ProjectStore


class LiteralArray(ScenarioTask):
    TASK = 'literal_array'
    RESULT_TYPES = (ScienceEvaluation,)
    RESULT_SCHEMA = {'type': 'object', 'properties': {'inference': {'type': 'object',
        'required': ['literal_values'], 'properties': {'literal_values': {'type': 'array', 'minItems': 1}}}}}

    def run_dataproduct(self, obj, attributes):
        return self.keep(ScienceEvaluation(name='literal', inference={'literal_values': [1., 2., 3.]},
                                           fidelity='literal-storage-test'))


def setup(tmp_path, *, threshold=1):
    store = ProjectStore(tmp_path)
    project = store.create('publication')
    project.add_item(DataProduct(name='input', format_id='literal-input-1.0'))
    planner = MissionPlanner(project, plugins=(ApplicationPlugin(name='literal', tasks=(LiteralArray,)),),
                             artifact_store=store, payload_threshold_bytes=threshold)
    return store, planner


def test_validated_result_schema_survives_externalization_and_reopen(tmp_path):
    store, planner = setup(tmp_path)
    result = planner.run_task(planner.project.get_item('input'), task=LiteralArray.TASK)
    assert result.inference == {} and result.payload_refs['inference'].sha256
    assert planner.materialize(result).inference == {'literal_values': [1., 2., 3.]}
    store.save(planner.project.name, planner.project)
    reopened = store.open(planner.project.name)
    assert reopened.get_item(result.name).to_dict() == result.to_dict()


def test_published_version_cannot_be_changed_by_nested_mutation(tmp_path):
    store, planner = setup(tmp_path, threshold=10_000)
    result = planner.run_task(planner.project.get_item('input'), task=LiteralArray.TASK)
    store.save(planner.project.name, planner.project)
    original = store.open(planner.project.name).to_dict()
    result.inference['literal_values'][0] = 99.
    with pytest.raises(PlannerError, match='PUBLISHED_RESULT_CHANGED'):
        store.save(planner.project.name, planner.project)
    assert store.open(planner.project.name).to_dict() == original


def test_legacy_content_named_result_is_readable_but_not_silently_rewritten(tmp_path):
    from planner.domain.jobs.publications import KEY
    from planner.storage.local_project_store import atomic_json, digest
    store = ProjectStore(tmp_path)
    project = store.create('legacy')
    result = ScienceEvaluation(name='before-name', inference={'literal_values': [1., 2.]}, fidelity='literal')
    content = result.to_dict()
    content.pop('name')
    result.name = 'legacy-' + digest(content)[:20]
    project.add_item(result)
    # Exact pre-migration project layout, without the publication index.
    original = project.to_dict()
    atomic_json(store.project_path(project.name) / 'project.json', original)
    reopened = store.open(project.name)
    assert reopened.to_dict() == original
    assert KEY not in reopened.get_item('metadata').provenance
    planner = MissionPlanner(reopened, plugins=())
    reopened.get_item(result.name).inference['literal_values'][0] = 8.
    with pytest.raises(PlannerError, match='PUBLISHED_RESULT_CHANGED'):
        store.save(project.name, reopened)
    response = planner.inspect(reopened.get_item(result.name), get='inference', raise_on_error=False)
    assert not response.ok and '0957_PUBLISHED_RESULT_CHANGED' in response.error
    assert store.open(project.name).to_dict() == original


def test_publication_index_cannot_be_removed_to_allow_overwrite(tmp_path):
    from planner.domain.jobs.publications import KEY
    store, planner = setup(tmp_path, threshold=10_000)
    result = planner.run_task(planner.project.get_item('input'), task=LiteralArray.TASK)
    store.save(planner.project.name, planner.project)
    original = store.open(planner.project.name).to_dict()
    planner.project.get_item('metadata').provenance.pop(KEY)
    result.inference['literal_values'][0] = 9.
    with pytest.raises(PlannerError, match='PUBLISHED_RESULT_CHANGED'):
        store.save(planner.project.name, planner.project)
    assert store.open(planner.project.name).to_dict() == original


def test_configure_publishes_named_versions_and_rejects_overwriting_them(tmp_path):
    store, planner = setup(tmp_path)
    first = planner.configure(planner.project, entity=DataProduct(name='version-one',
        format_id='literal-input-1.0', data={'value': 1}).to_dict())
    second = first.clone()
    second.name, second.data = 'version-two', {'value': 2}
    planner.configure(planner.project, entity=second.to_dict())
    store.save(planner.project.name, planner.project)
    first.data['value'] = 3
    with pytest.raises(PlannerError, match='PUBLISHED_RESULT_CHANGED'):
        store.save(planner.project.name, planner.project)
    saved = store.open(planner.project.name)
    assert saved.get_item('version-one').data == {'value': 1}
    assert saved.get_item('version-two').data == {'value': 2}


def test_failed_schema_does_not_publish_staged_blobs(tmp_path):
    class WrongArray(LiteralArray):
        TASK = 'wrong_array'

        def run_dataproduct(self, obj, attributes):
            return self.keep(ScienceEvaluation(name='invalid', inference={'wrong': [1., 2.]}))

    store, planner = setup(tmp_path)
    project = planner.project
    planner = MissionPlanner(project, plugins=(ApplicationPlugin(name='literal', tasks=(WrongArray,)),),
                             artifact_store=store, payload_threshold_bytes=1)
    before = project.to_dict()
    response = planner.run_task(project.get_item('input'), task=WrongArray.TASK, raise_on_error=False)
    assert not response.ok and '0801_OPERATION_RESULT_INVALID' in response.error
    assert project.to_dict() == before
    root = store.project_path(project.name)
    assert not list((root / 'objects/sha256').rglob('*'))
    assert not list((root / 'tmp').glob('payload-*'))


def test_named_publication_never_writes_to_another_project_implicitly(tmp_path):
    from planner.domain import MissionProject
    _store, planner = setup(tmp_path)
    other = MissionProject(name='other')
    before = planner.project.to_dict(), other.to_dict()
    response = planner.configure(other, entity=DataProduct(name='new', format_id='literal').to_dict(), raise_on_error=False)
    assert not response.ok and '0940_PROJECT_CONTEXT_MISMATCH' in response.error
    assert (planner.project.to_dict(), other.to_dict()) == before


def test_late_worker_conflict_leaves_no_partial_publication():
    from planner.domain import MissionProject
    from planner.domain.jobs.publications import merge_publications, record_publication

    source = MissionProject(name='worker')
    target = MissionProject(name='current')
    for name in ('first', 'second'):
        item = DataProduct(name=name, format_id='literal', data={'value': 1})
        source.add_item(item)
        record_publication(source, item)
        target.add_item(item.clone())
    target.get_item('second').data['value'] = 2
    before = target.to_dict()
    with pytest.raises(PlannerError, match='PUBLISHED_RESULT_CHANGED'):
        merge_publications(target, source)
    assert target.to_dict() == before
