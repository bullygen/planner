"""Portable calendar data never authorizes a model, an action or a past edit."""
import json

import pytest

from planner.domain import Action, ScheduleCandidate
from planner.domain.plans import edit_schedule
from planner.errors import PlannerError
from tests.fixtures.antenna import demo_intent
from tests.fixtures.observing_system import observing_system


@pytest.fixture
def exchange():
    from planner.domain.plans import exchange
    return exchange


def schedule(count=2):
    task = demo_intent(scan_count=count)
    actions = [Action(name='slot-' + g.name, goal_id=g.name, kind=g.kind, target_id=g.target_id,
                      start_s=g.windows[0].start_s, duration_s=g.duration_s, resources=g.resources)
               for g in task.goals.get_items()]
    return ScheduleCandidate(name='baseline', snapshot=task.snapshot, goals=task.goals, actions=actions)


def test_exchange_all_pages_and_different_starts(exchange):
    original = schedule(105)
    original.diagnostics['solver'] = 'private-trace'
    original.state_trace = [{'state': 'private-trace'}]
    before = original.to_dict()
    changes = [dict(action_id=a.name, patch={'start_s': a.start_s + 5}) for a in original.actions]
    data = exchange.export_schedule(original, source={'job': 'remote', 'step': 'check'}, changes=changes)
    doc = json.loads(data)
    assert len(doc['actions']) == len(doc['goals']) == 105 and doc['source']['job'] == 'remote'
    assert doc['time_unit'] == 's' and doc['time_scale'] == 'UTC'
    assert b'private-trace' not in data and 'checked_hash' not in doc
    assert exchange.import_schedule(original, data) == {'changes': changes, 'movable': None}
    edited = edit_schedule(original, changes, name='elsewhere')
    edited.actions.reverse()
    assert exchange.import_schedule(original, exchange.export_schedule(edited))['changes'] == changes
    assert not exchange.import_schedule(edited, data)['changes']
    first = original.actions[0]
    pin = dict(action_id=first.name, patch={'locked':True})
    assert exchange.import_schedule(original, exchange.export_schedule(original, changes=[pin]))['changes'] == [pin]
    assert original.to_dict() == before


def test_block_file_requires_the_exact_local_block_snapshot(exchange):
    from planner import authoring
    from planner.domain import PlanNode
    plan = schedule()
    node = PlanNode(name='saved', level='block', actions=[plan.actions[0].clone()])
    blocks = {node.name:node}
    option, = [s for s in authoring.schedule_slots(plan, blocks=blocks) if s['kind']=='block']
    ref = {k:option[k] for k in ('block_name','block_hash')}
    slot = dict(action_id='copy', insert=ref, patch=dict(start_s=10.,duration_s=option['duration_s']))
    content = exchange.export_schedule(plan, blocks=blocks, changes=[slot])
    assert exchange.import_schedule(plan, content, blocks={node.name:node.to_dict()})['changes']==[slot]
    with pytest.raises(PlannerError):
        exchange.import_schedule(plan, content)
    for part in ('block_templates', 'insertions'):
        doc = json.loads(content)
        if part=='block_templates':
            doc[part][node.name]['actions'][0]['duration_s'] += 1
        else:
            doc[part][0]['insert']['block_hash'] = 'foreign'
        with pytest.raises(PlannerError):
            exchange.import_schedule(plan, json.dumps(doc).encode(), blocks=blocks)
    node.actions[0].resources.pop()
    with pytest.raises(PlannerError):
        exchange.import_schedule(plan, content, blocks=blocks)


def test_program_and_draft_travel_together(exchange):
    planner, _, program = observing_system()
    plan = planner.run_task(program, task='evaluate_experiment_system', repair_limit=0).schedule
    slot = dict(action_id='repeat', insert={'goal_id':plan.actions[0].goal_id}, patch={'start_s': 65.})
    free = [plan.actions[-1].name]
    data = exchange.export_schedule(plan, program=program, changes=[slot], movable=free)
    assert exchange.import_schedule(plan, data, program=program.to_dict()) == {'changes':[slot], 'movable':free}
    repeated = [slot, slot | dict(action_id='repeat-again', patch={'start_s':70.})]
    saved = exchange.export_schedule(plan, program=program, changes=repeated)
    assert exchange.import_schedule(plan, saved, program=program)['changes'] == repeated
    with pytest.raises(PlannerError):
        exchange.export_schedule(plan, program=program, changes=[slot, slot])
    doc = json.loads(data)
    doc['insertions'][0]['insert']['resources'] = ['unregistered']
    with pytest.raises(PlannerError):
        exchange.import_schedule(plan, json.dumps(doc).encode(), program=program)
    for fields in [dict(action_id=plan.actions[0].name), dict(insert={'goal_id':'unknown'})]:
        doc['insertions'] = [slot | fields]
        with pytest.raises(PlannerError):
            exchange.import_schedule(plan, json.dumps(doc).encode(), program=program)
    with pytest.raises(PlannerError, match='CALENDAR_PROGRAM_SOURCE_MISSING'):
        exchange.export_schedule(plan)
    with pytest.raises(PlannerError, match='CALENDAR_PROGRAM_SOURCE_MISSING'):
        exchange.import_schedule(plan, data)
    other = program.clone()
    other.data['observations'][0]['instrument_ids'].pop()
    with pytest.raises(PlannerError):
        exchange.import_schedule(plan, data, program=other)
    with pytest.raises(PlannerError):
        exchange.export_schedule(plan, program=other)


def test_foreign_context_locks_and_tampered_files(exchange):
    plan = schedule(3)
    plan.snapshot.config['past_until_s'] = 100.
    plan.actions[1].locked = True
    content = exchange.export_schedule(plan)
    other = plan.clone()
    other.snapshot.config['stations'][0]['settle_s'] += 1
    with pytest.raises(PlannerError, match='0174_CALENDAR_SOURCE_INVALID'):
        exchange.import_schedule(other, content)
    for path, value in [
        (['actions', 0, 'start_s'], 120.), (['actions', 1, 'locked'], False),
        (['actions', 2, 'start_s'], 10.), (['actions', 2, 'resources'], ['unknown']),
        (['actions', 2, 'duration_s'], True), (['actions', 2, 'start_s'], float('inf')),
        (['actions', 2, 'name'], plan.actions[0].name), (['actions'], []),
        (['format'], 'unknown'), (['time_scale'], 'TAI'), (['status'], 'FEASIBLE'),
        (['source'], {'job':{'path':'file:///not-an-input'}}),
        (['constraints'], [{'kind':'soft'}]), (['movable'], [plan.actions[1].name]),
    ]:
        doc = target = json.loads(content)
        for key in path[:-1]:
            target = target[key]
        target[path[-1]] = value
        code = '0646_LOCKED_PLAN|2554_CALENDAR_ACTION_FIELDS|0174_CALENDAR_SOURCE_INVALID|2604_SCHEDULE_DOCUMENT_INVALID'
        with pytest.raises(PlannerError, match=code):
            exchange.import_schedule(plan, json.dumps(doc).encode())
    for bad in [b'[]', b'\xff', b'['*2000, b'{"source":null,' + content[1:],
                content + b' ' * (4 * 1024**2), content.replace(b'300.0', b'1e9999')]:
        with pytest.raises(PlannerError, match='2604_SCHEDULE_DOCUMENT_INVALID|0559_JSON_INVALID|2605_SCHEDULE_DOCUMENT_LIMIT'):
            exchange.import_schedule(plan, bad)


def test_remote_file_belongs_to_the_requested_job():
    import httpx
    from planner.client.remote import JobHandle, RemotePlanner, RemoteError

    def serve(request):
        body = json.loads(request.read())
        if request.url.path.endswith('/calendar/file'):
            assert body['branch']=='work' and body['changes']==[]
            return httpx.Response(200,json={'content':'{}','source':dict(job='run',revision='rev',step='check')})
        assert body == dict(base_revision='rev', job='run', step='check', variant=None, name='new', content='{}')
        return httpx.Response(200,json={'status':'accepted'})

    with RemotePlanner('https://aps.invalid', project_id='test', token='test', transport=httpx.MockTransport(serve)) as remote:
        handle = JobHandle(remote,'run','rev')
        content = handle.export_schedule('work',step='check')
        assert content == b'{}'
        assert handle.import_schedule('work','rev','new',content,step='check')['status']=='accepted'
        with pytest.raises(RemoteError,match='REMOTE_REVISION_MISMATCH'):
            handle.export_schedule('work',step='other')
