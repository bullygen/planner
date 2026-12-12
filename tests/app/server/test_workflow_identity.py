"""Check that hosted compute revisions keep a single workflow identity."""

import pytest

from aps_app.workspaces.service import Workspaces
from planner.errors import PlannerError
from .test_workflow_sources import graph, workspace


def test_hosted_write_cannot_add_a_second_workflow(workspace):
    service, project, revision = workspace
    first = service.configure(project, 'work', 'owner', base_revision=revision, entity=graph('observing'))
    result = service.configure(project, 'work', 'owner', base_revision=first['revision'],
                               entity=graph('another'), source_origin='observing')
    assert result['status'] == 'invalid', result
    assert result['code'].endswith('_SOURCE_NAME_MISMATCH')
    latest = service.read(project, 'work', 'owner')
    assert latest['revision'] == first['revision'] and latest['active_workflow'] == 'observing'
    assert set(latest['project']['items']) == {'metadata', 'observing'}


def test_review_cannot_merge_two_first_workflows_with_different_names(workspace):
    service, project, revision = workspace
    service.fork(project, revision, 'alternative', 'owner')
    proposals = []
    for branch in ('work', 'alternative'):
        first = service.configure(project, branch, 'owner', base_revision=revision, entity=graph(branch))
        proposals.append(service.propose(project, 'owner', branch=branch, revision=first['revision'],
                                         title=branch, request_key=branch))
    accepted = service.decide_review(project, 'owner', proposals[0]['id'], action='accept', expected_target=revision)
    target = accepted['result_revision']
    assert service.review_preview(project, 'owner', proposals[1]['id'])['conflicts'] == ['alternative']
    with pytest.raises(PlannerError, match='REVIEW_CONFLICT'):
        service.decide_review(project, 'owner', proposals[1]['id'], action='accept', expected_target=target)
    assert service.read(project, 'main', 'owner')['revision'] == target


def test_prepared_snapshots_can_introduce_only_the_first_workflow(workspace):
    service, project, revision = workspace
    preparation = Workspaces(service)
    def states(snapshot):
        changes, _ = preparation._prepared_changes(snapshot, [graph('first'), graph('extra')], lambda _: None)
        return [item['state'] for item in changes]

    with service.database.transaction() as connection:
        empty = service._snapshot(project, service._revision(connection, project, revision))
    assert states(empty) == ['new', 'conflict']
    accepted = service.configure(project, 'work', 'owner', base_revision=revision, entity=graph('first'))
    with service.database.transaction() as connection:
        existing = service._snapshot(project, service._revision(connection, project, accepted['revision']))
    assert states(existing) == ['unchanged', 'conflict']
