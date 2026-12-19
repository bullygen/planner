"""Publish an ordinary board with a shared instrument and two distinct world inputs."""

from tests.fixtures.sunshade import two_screens


def paired_project(projects, owner):
    project = projects.create(owner)
    identifier, revision = project['project_id'], project['revision']
    projects.fork(identifier, revision, 'work', owner)
    physical = two_screens()
    for name in ('telescope-trial', 'telescope-reference', 'screen-trial', 'screen-reference'):
        accepted = projects.configure(identifier, 'work', owner, base_revision=revision,
                                      entity=physical.get_item(name).to_dict())
        assert accepted['status'] == 'accepted', accepted
        revision = accepted['revision']
    graph = {'type': 'PipelineDefinition', 'name': 'two-worlds',
             'profile': {'type': 'EngineProfile', 'name': 'comparison'},
             'steps': {'program': {'operation': 'prepare', 'obj': '@world', 'attributes': {}, 'after': []},
                       'baseline': {'operation': 'prepare', 'obj': '@reference', 'attributes': {}, 'after': ['program']}}}
    accepted = projects.configure(identifier, 'work', owner, base_revision=revision, entity=graph,
                                  bindings={'world': 'screen-trial', 'reference': 'screen-reference'})
    assert accepted['status'] == 'accepted', accepted
    return dict(project, branch_id='work', graph=graph['name'], revision=accepted['revision'])
