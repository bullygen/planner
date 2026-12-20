"""L1 is an outer controller of the accepted graph, never a worker waiting for its own queue."""

import asyncio
from copy import deepcopy

import pytest

from aps_app.jobs.worker import run_worker
from aps_app.projects.code.embedded import declaration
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
    return files


def test_l1_projection_round_trip_and_algorithm_preservation():
    files = study()
    parsed = parse(declaration(files['main.py'])[3], files)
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
    assert 'def next_population(rows):' in generated.text
    assert generated.entity == {**graph, 'provenance': {**graph['provenance'], 'python_return': ['check', 'execute']}}
    with pytest.raises(PlannerError):
        parse(declaration(files['main.py'])[3], {'main.py': files['main.py'].replace('execute/seed', 'execute/obj')})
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
    _, snapshot, code = load(scenario)
    from runpy import run_path
    from inspect import getsource
    from aps_app.projects.code.embedded import read_manifest
    from aps_app.workspaces.source.comparison import merge_file
    script = run_path(f'tutorials/scenarios/{scenario}/variants.py')
    spec = script['search_parameters']
    assert len(spec['initial']) == 2 and spec['generations'] == 2
    assert spec['execution_kind'] == ('worker' if scenario == 'S08' else 'trainer')
    assert set(code['files']) == {'main.py', 'world.py'}
    assert 'l1_search' not in code['entity']['provenance']
    graph = deepcopy(code['entity'])
    algorithm = getsource(script['propose_next']).strip().replace('def propose_next', 'def next_population')
    graph['provenance']['l1_search'] = dict(spec, algorithm=algorithm)
    original = parse(code['manifest'], code['files'])
    changed = patch_parsed(original, graph)
    assert changed.entity == graph and changed.text == original.text
    assert set(changed.files) == {'main.py', 'world.py', 'variants.py'}
    assert read_manifest(changed.files, changed.files.__getitem__) == changed.manifest
    script = changed.files['variants.py']
    assert 'def next_population(' in script
    local = "from __future__ import annotations\n# Personal analysis\nprint('ours')\n"
    merged = merge_file(None, 'variants.py', None, local, script)
    assert not merged['conflict'] and merged['text'].startswith(local)
    assert merge_file(None, 'variants.py', None, "def next_population(rows): pass", script)['conflict']
    assert merge_file(None, 'variants.py', None, local, "print('not a controller')")['conflict']
    files = {**code['files'], 'variants.py':merged['text']}
    parsed = parse(read_manifest(files, files.__getitem__), files)
    assert parsed.entity == graph
    graph['provenance']['l1_search']['generations'] = 3
    edited = patch_parsed(parsed, graph)
    assert edited.entity == graph and edited.text == original.text
    assert "'generations': 3" in edited.files['variants.py'] and local in edited.files['variants.py']
    generated = board_program(graph, original.bindings, read_input=snapshot['project']['items'].__getitem__)
    assert generated.entity == graph and generated.text.count('def ') == 1
    assert read_manifest(generated.files, generated.files.__getitem__) == generated.manifest


def test_private_study_merge_requires_a_plain_generated_controller():
    from aps_app.projects.code.population import join_study
    script = "L1_SEARCH = {}\n\ndef next_population(rows): return []\n"
    for other in (script.replace('{}', 'touch()'), script.replace('next_population', 'different'),
                  script.replace('def ', '@other\ndef '), script + "import something\n", script + '# edits\n'):
        assert join_study('print(1)', other) is None
