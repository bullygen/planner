"""Client L1 operates outside the worker on immutable project revisions."""

import asyncio
from copy import deepcopy
from unittest.mock import Mock

import pytest

from planner.client import RemotePlanner, RemoteError


SEARCH = dict(variables={'rate': 'train/configuration/rate'}, metrics={'score': 'result/metrics/quality'},
              initial=[{'rate': .2}, {'rate': .4}], generations=2, execution_kind='trainer')


def service():
    remote = Mock(spec=RemotePlanner)
    remote.population = RemotePlanner.population.__get__(remote)
    remote.workflow.return_value = dict(entity={'name': 'experiment', 'steps': {
        'train': {'operation': 'train', 'attributes': {'configuration': {'rate': .1}}},
        'result': {'operation': 'benchmark'}}}, bindings={'world': 'sky'})
    remote.configure.side_effect = [{'revision': f'r{i}'} for i in range(3)]
    jobs = []
    for i, score in enumerate([20., 50., 70.]):
        job = Mock(job_id=f'j{i}', revision=f'r{i}')
        job.status.side_effect = ([{'status': 'RUNNING'}] if i == 0 else []) + [{'status': 'COMPLETE'}]
        job.read_value.return_value = {'value': score}
        jobs.append(job)
    remote.submit_pipeline.side_effect = jobs
    return remote, jobs


def test_completion_order_and_feedback_on_a_separate_branch():
    remote, jobs = service()
    original = deepcopy(remote.workflow.return_value)
    study = remote.population('work', 'base', 'experiment', **SEARCH)

    def advance(rows):
        best = max(rows, key=lambda row: row['metrics']['score'])
        return [{'rate': best['values']['rate'] / 2 + .1}]

    async def run():
        return [row async for row in study.run(advance, poll_interval=.001)]

    rows = asyncio.run(run())
    assert [r['job_id'] for r in rows] == ['j1', 'j0', 'j2']
    assert [r['generation'] for r in rows] == [1, 1, 2]
    assert rows[-1]['metrics'] == {'score': 70}
    assert rows[-1]['values']['rate'] == pytest.approx(.3)
    assert remote.workflow.return_value == original
    remote.fork.assert_called_once()
    branch = remote.fork.call_args.args[1]
    assert branch != 'work'
    assert [c.args[1] for c in remote.configure.call_args_list] == ['base', 'r0', 'r1']
    assert remote.configure.call_args.args[2]['steps']['train']['attributes']['configuration']['rate'] == pytest.approx(.3)
    for i, call in enumerate(remote.submit_pipeline.call_args_list):
        assert call.args == (branch, 'r'+str(i), 'experiment')
        assert call.kwargs['bindings'] == {'world': 'sky'} and call.kwargs['execution_kind'] == 'trainer'
        jobs[i].read_value.assert_called_once_with('/metrics/quality', step='result')


@pytest.mark.parametrize('bad', [
    {'variables': {'rate': 'train/operation'}}, {'variables': {'rate': 'unknown/seed'}},
    {'metrics': {'score': 'unknown/seed'}}, {'initial': [{'rate': .1}, {'rate': float('nan')}]},
    {'initial': [{'other': .1}]}, {'generations': 0}])
def test_bad_study_never_submits(bad):
    remote, _ = service()

    async def run():
        study = remote.population('work', 'base', 'experiment', **(SEARCH | bad))
        return [row async for row in study.run(lambda rows: [])]

    with pytest.raises(RemoteError, match='REMOTE_INPUT_INVALID'):
        asyncio.run(run())
    remote.fork.assert_not_called()
    remote.submit_pipeline.assert_not_called()


def test_no_nested_jobs_and_no_fake_metrics(monkeypatch):
    remote, jobs = service()
    with monkeypatch.context() as patch:
        patch.setenv('APS_JOB_ID', 'current')
        with pytest.raises(RemoteError, match='REMOTE_NESTED_JOB'):
            remote.population('work', 'base', 'experiment', **SEARCH)
    remote.workflow.assert_not_called()
    study = remote.population('work', 'base', 'experiment', **SEARCH)
    jobs[0].status.side_effect = [{'status': 'FAILED'}]

    async def run():
        return [row async for row in study.evaluate(SEARCH['initial'])]

    rows = asyncio.run(run())
    assert rows[0]['status'] == 'FAILED' and rows[0]['metrics'] == {}
    jobs[0].read_value.assert_not_called()
