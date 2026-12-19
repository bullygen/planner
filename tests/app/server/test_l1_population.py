"""L1 is an outer controller of the accepted graph, never a worker waiting for its own queue."""

import asyncio
from copy import deepcopy

import pytest

from aps_app.jobs.worker import run_worker
from aps_app.projects.code.physical_sources import board_program
from aps_app.projects.code.project_source import parse, patch_parsed
from planner.errors import PlannerError
from planner.presets.antenna import build_antenna_input

from .test_project_source_workspace import sources
from .test_remote_client import api, client

__all__ = ['api']

CODE = '''
L1_SEARCH = {
    'variables': {'seed': 'execute/seed'},  # independent random streams
    'metrics': {'duration': 'check/actions/0/duration_s'},
    'initial': [{'seed': 17}], 'generations': 2,
}

def next_population(rows):
    # Must not run on the server.
    return [{'seed': rows[0]['values']['seed'] + 1}]
'''


def study():
    files = sources()
    files['main.py'] = files['main.py'].replace("'input'", "'antenna'").replace(
        "values = planner.inspect(item, get='data')", "values = planner.schedule(item)").replace(
        "# aps:node label\n    label = planner.inspect(item, get='name')",
        "# aps:node check\n    checked = planner.check(values)\n    # aps:node execute\n"
        "    label = planner.simulate(checked, seed=42)") + CODE
    files['aps-project.json'] = files['aps-project.json'].replace('"input"', '"antenna"')
    return files


def test_l1_projection_round_trip_and_algorithm_preservation():
    files = study()
    parsed = parse(files['aps-project.json'], files)
    graph = deepcopy(parsed.entity)
    search = graph['provenance']['l1_search']
    assert search['variables'] == {'seed': 'execute/seed'}
    assert 'Must not run' in search['algorithm']
    search['initial'][0]['seed'] = 731
    search['algorithm'] = search['algorithm'].replace('+ 1', '+ 2')
    edited = patch_parsed(parsed, graph)
    assert "'seed': 731" in edited.text
    assert '+ 2' in edited.text and 'independent random streams' in edited.text
    assert 'expensive_builder_that_must_not_run' in edited.text
    assert edited.entity == graph
    generated = board_program(graph, parsed.bindings)
    assert 'def next_population(rows):' in generated.text and generated.entity == graph
    with pytest.raises(PlannerError):
        parse(files['aps-project.json'], {'main.py': files['main.py'].replace('execute/seed', 'execute/obj')})
    graph['provenance']['l1_search']['algorithm'] += '\nprint("extra")'
    with pytest.raises(PlannerError):
        patch_parsed(edited, graph)


def test_l1_two_generations_use_existing_queue_and_keep_base_revision(api):
    app, _, _, revision, _, _ = api
    with client(api) as remote:
        intent = build_antenna_input(scan_count=1)
        intent.name = 'antenna'
        revision = remote.configure('work', revision, intent.to_dict())['revision']
        ws = remote.open_workspace('work', revision)
        saved = ws.save_files(ws.state()['version'], study())
        accepted = ws.apply_workflow(saved['version'], revision, 'graph')
        revision = accepted['revision']
        source = remote.workflow('work', 'graph', revision=revision)
        spec = dict(source['entity']['provenance']['l1_search'])
        del spec['algorithm']
        search = remote.population('work', revision, 'graph', **spec)
        async def generations():
            async def submit():
                return [row async for row in search.run(lambda rows: [{'seed': rows[0]['values']['seed'] + 1}])]

            task = asyncio.create_task(submit())
            for index in range(2):
                while len(search.jobs) <= index and not task.done():
                    await asyncio.sleep(.01)
                if task.done():
                    break
                handle = search.jobs[index]
                run_worker(app.state.store.root, once=True, job_id=handle.job_id)
                assert handle.status()['status'] == 'COMPLETE', handle.status()
            return await task

        rows = asyncio.run(generations())
        assert [row['values']['seed'] for row in rows] == [17, 18]
        assert all(row['metrics']['duration'] > 0 for row in rows)
        assert len({row['job_id'] for row in rows}) == 2
        assert remote.revision('work')['revision'] == revision
        assert 'seed=18' in remote.workflow(search.branch, 'graph')['source_text']


@pytest.mark.parametrize('scenario', ['S06', 'S07', 'S08'])
def test_tutorial_algorithm_survives_physical_editor_and_generated_board(scenario):
    from aps_app.projects.inputs.scenarios import load
    from aps_app.projects.code.physical_sources import canonical_program
    from planner.domain import MissionProject
    _, snapshot, source = load(scenario)
    spec = source['entity']['provenance']['l1_search']
    assert len(spec['initial']) == 2 and spec['generations'] == 2
    assert spec['execution_kind'] == ('worker' if scenario == 'S08' else 'trainer')
    project = MissionProject.from_dict(snapshot['project'])
    code = canonical_program(source, lambda name: project.get_item(name).to_dict())
    assert code['entity'] == source['entity']
    assert code['files'] == source['files']
    if scenario in ('S06', 'S08'):
        assert 'variants.py' in code['files']
    graph = deepcopy(code['entity'])
    graph['provenance']['l1_search']['generations'] = 3
    parsed = parse(code['manifest'], code['files'])
    changed = patch_parsed(parsed, graph)
    assert changed.entity == graph
    assert "'generations': 3" in changed.text
    for name, original in code['files'].items():
        if name != 'main.py':
            assert changed.files[name] == original
    assert "def make_variant(" in changed.text
    assert board_program(graph, parsed.bindings, read_input=snapshot['project']['items'].__getitem__).entity == graph
