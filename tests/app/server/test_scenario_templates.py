"""Saved scenarios are editable private revisions with the actual tutorial graph and inputs."""
from tests.app.server.test_project_http import clients


def test_template_catalogue_and_private_editable_project(clients):
    app, sessions = clients
    owner = sessions['owner']
    catalogue = owner.get('/api/v1/scenarios')
    catalogue.raise_for_status()
    assert [row['id'] for row in catalogue.json()] == [f'S{i:02}' for i in range(1, 10)]
    first = owner.post('/api/v1/projects', json={'scenario': 'S02'})
    first.raise_for_status()
    created = first.json()
    project = '/api/v1/projects/' + created['project_id']
    work = project + '/branches/' + created['branch_id']
    branch = owner.get(work).json()
    assert not branch['protected'] and 'edit' in branch['access']['capabilities']
    items = branch['project']['items']
    assert items[created['world']]['data']['components']
    graph = items[created['graph']]
    assert graph['type'] == 'PipelineDefinition' and len(graph['steps']) > 4
    source = owner.get(work + '/workflow', params={'object_name':created['graph']}).json()
    assert source['source_path'] == 'main.py' and 'def make_project(' in source['source_text']
    assert source['bindings']['world'] == created['world']
    assert all(value in items for value in source['bindings'].values())
    assert sessions['stranger'].get(work).status_code == 404
    assert owner.post('/api/v1/projects', json={'scenario':'S10'}).status_code == 400
    assert len(owner.get('/api/v1/projects').json()) == 1


def test_all_nine_inputs_match_the_accepted_python_graph():
    from aps_app.projects.scenarios import catalogue, load
    from planner.domain import DataProduct, ExperimentIntent, MissionProject
    from planner.domain.jobs import artifact_references

    for scenario in catalogue():
        _, snapshot, source = load(scenario['id'])
        items = MissionProject.from_dict(snapshot['project'])
        assert source['entity']['steps']
        assert all(items.get_item(name) is not None for name in source['bindings'].values())
        world = items.get_item(source['bindings']['world'])
        assert world.format_id == 'experiment-system-1.0' and world.data['components'] and world.data['model_bindings']
        assert all(items.get_item(entry['input_ref']) is not None for entry in world.data['model_bindings'])
        for item in items.get_items():
            if isinstance(item, ExperimentIntent):
                assert item.initial_schedule is None
                assert all(not goal.windows for goal in item.goals.get_items()), (scenario['id'], item.name)
            if isinstance(item, DataProduct) and item.format_id == 'experiment-system-1.0':
                for request in [*item.data['observations'], *item.data.get('transfers', [])]:
                    assert 'window_s' not in request and 'start_s' not in request, (scenario['id'], request['id'])
        assert {ref.sha256 for ref in artifact_references(snapshot['project'])} == {
            ref['sha256'] for ref in snapshot['files'].values()
        }


def test_training_and_transfer_templates_use_the_full_session_horizon():
    from aps_app.projects.scenarios import load
    from planner.client.project_inputs import version_data
    from planner.domain import ExperimentIntent

    _, training, _ = load('S06')
    families = training['project']['items']['session-families']['config']['generation']['families']
    _, transfer, _ = load('S07')
    inputs = transfer['project']['items']
    holdouts = inputs['transfer-holdouts']['data']
    base = ExperimentIntent.from_dict(holdouts['base_intent'])
    intents = [family['intent'] for family in families]
    for case in holdouts['cases']:
        intents.append(version_data({'base': base.name, 'changes': case['intent_changes']}, lambda _: base))
    for raw in intents:
        intent = ExperimentIntent.from_dict(raw)
        assert intent.initial_schedule is None
        assert all(not goal.windows for goal in intent.goals.get_items())

    corpus = inputs['training-trajectories']['data']
    assert corpus['dataset_id'] == holdouts['dataset_id']
    training_domains = {}
    for family in families:
        if family['split'] == 'train':
            intent = ExperimentIntent.from_dict(family['intent'])
            training_domains[family['family_id']] = [
                1 + int((intent.scenario.horizon_s - g.duration_s) // intent.scenario.time_quantum_s)
                for g in sorted(intent.goals.get_items(), key=lambda g: g.name)]
    assert {episode['family_id'] for episode in corpus['episodes']} == set(training_domains)
    for episode in corpus['episodes']:
        assert episode['slot_counts'] == training_domains[episode['family_id']]
