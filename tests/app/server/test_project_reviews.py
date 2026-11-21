import pytest

from planner.errors import PlannerError
from .test_projects import entity, service

__all__ = ['service']


def test_owner_integrates_two_contributors_preserves_their_branches_and_rejects_stale_decision(service):
    project = service.create('owner')['project_id']
    base = service.read(project, 'main', 'owner')['revision']
    proposals = []
    for actor in ('alice', 'bob'):
        service.set_member(project, 'owner', actor, role='editor', read_paths=['/items/' + actor], write_paths=['/items/' + actor])
        service.fork(project, base, actor, actor)
        revision = service.configure(project, actor, actor, base_revision=base, entity=entity(actor))['revision']
        options = dict(branch=actor, revision=revision, title='Observe ' + actor, request_key='propose')
        row = service.propose(project, actor, **options)
        assert service.propose(project, actor, **options) == row
        proposals.append(row)
    a, b = proposals
    assert [row['id'] for row in service.list_reviews(project, 'alice')['reviews']] == [a['id']]
    with pytest.raises(PlannerError, match='REVIEW_NOT_FOUND'):
        service.review_preview(project, 'alice', b['id'])
    with pytest.raises(PlannerError, match='PROJECT_FORBIDDEN'):
        service.decide_review(project, 'alice', a['id'], action='accept', expected_target=base)
    merged = service.decide_review(project, 'owner', a['id'], action='accept', expected_target=base)
    assert merged['result_revision'] == a['source_revision'] and merged['reviewer'] == 'owner'
    assert service.decide_review(project, 'owner', a['id'], action='accept', expected_target=base) == merged
    with pytest.raises(PlannerError, match='REVISION_CONFLICT'):
        service.decide_review(project, 'owner', b['id'], action='accept', expected_target=base)
    preview = service.review_preview(project, 'owner', b['id'])
    assert preview['additions'] == ['bob'] and preview['conflicts'] == [] and preview['target'] == a['source_revision']
    merge = service.decide_review(project, 'owner', b['id'], action='accept', expected_target=preview['target'])
    assert merge['author'] == 'bob' and merge['reviewer'] == 'owner'
    current = service.read(project, 'main', 'owner')
    assert {r['id'] for r in service.history(project, 'owner', revision=current['revision'])['revisions']} == {
        merge['result_revision'], a['source_revision'], base}
    assert {'alice', 'bob'} <= current['project']['items'].keys()
    assert service.read(project, 'bob', 'bob')['revision'] == b['source_revision']


def test_reviewed_name_conflict_preserves_versions_and_author_resubmits_against_main(service):
    created = service.create('owner')
    project, base = created['project_id'], created['revision']
    service.set_member(project, 'owner', 'editor', role='editor')
    proposals = []
    for actor, value in [('owner', 1), ('editor', 2)]:
        service.fork(project, base, actor, actor)
        head = service.configure(project, actor, actor, base_revision=base, entity=entity('shared', value))['revision']
        proposals.append(service.propose(project, actor, branch=actor, revision=head, title='Change', request_key='p'))
    first, second = proposals
    main = service.decide_review(project, 'owner', first['id'], action='accept', expected_target=base)['result_revision']
    assert service.review_preview(project, 'owner', second['id'])['conflicts'] == ['shared']
    with pytest.raises(PlannerError, match='REVIEW_CONFLICT'):
        service.decide_review(project, 'owner', second['id'], action='accept', expected_target=main)
    refusal = service.decide_review(project, 'owner', second['id'], action='return', expected_target=main, note='Keep both as separate versions')
    assert refusal['status'] == 'RETURNED' and refusal['decision_note'] == 'Keep both as separate versions'
    assert service.read(project, 'editor', 'editor')['project']['items']['shared']['data']['value'] == 2
    service.fork(project, main, 'revised', 'editor')
    revised = service.configure(project, 'revised', 'editor', base_revision=main, entity=entity('alternative', 2))['revision']
    row = service.propose(project, 'editor', branch='revised', revision=revised, title='Both variants', request_key='again')
    service.decide_review(project, 'owner', row['id'], action='accept', expected_target=main)
    items = service.read(project, 'main', 'owner')['project']['items']
    assert [items[name]['data']['value'] for name in ('shared', 'alternative')] == [1, 2]


def test_review_rechecks_authors_grant_before_advancing_shared_branch(service):
    created = service.create('owner')
    project, base = created['project_id'], created['revision']
    service.set_member(project, 'owner', 'editor', role='editor')
    service.fork(project, base, 'proposal', 'editor')
    head = service.configure(project, 'proposal', 'editor', base_revision=base, entity=entity('sense'))['revision']
    row = service.propose(project, 'editor', branch='proposal', revision=head, title='Settings', request_key='start')
    service.remove_member(project, 'owner', 'editor')
    with pytest.raises(PlannerError, match='PROJECT_NOT_FOUND'):
        service.decide_review(project, 'owner', row['id'], action='accept', expected_target=base)
    assert service.read(project, 'main', 'owner')['revision'] == base


def test_merge_uses_reviewed_native_inputs_and_checks_conflicting_sets(service):
    from planner.plugins.twin.spacecraft.soap_storage import pin_inputs
    project = service.create('owner')['project_id']
    base = service.read(project, 'main', 'owner')['revision']
    tables = service.store.project_path(project)/'models/soap/Files'
    tables.mkdir(parents=True)
    table = tables/'eop.txt'
    table.write_bytes(b'first')
    for who in ('alice', 'bob', 'carol'):
        service.set_member(project,'owner',who,role='editor')
        service.fork(project,base,who,who)
    def propose(actor, raw):
        revision = service.configure(project,actor,actor,base_revision=base,entity=raw)['revision']
        return service.propose(project,actor,branch=actor,revision=revision,title=actor,request_key='propose')['id']
    plain = propose('alice',entity('notes'))
    first = propose('bob',entity('first') | {'data': {'soap_payload': {}}})
    (tables.parent/'inputs.json').unlink()
    table.write_bytes(b'second inputs')
    pin_inputs(service.store,project)
    second = propose('carol',entity('other') | {'data': {'soap_payload': {}}})
    main = service.decide_review(project,'owner',plain,action='accept',expected_target=base)['result_revision']
    merged = service.decide_review(project,'owner',first,action='accept',expected_target=main)['result_revision']
    assert service.read(project,'main','owner')['soap_tables'] == [{'name':'eop.txt','size_bytes':5}]
    assert service.review_preview(project,'owner',second)['conflicts'] == ['Таблицы SOAP']
    with pytest.raises(PlannerError, match='REVIEW_CONFLICT'):
        service.decide_review(project,'owner',second,action='accept',expected_target=merged)
