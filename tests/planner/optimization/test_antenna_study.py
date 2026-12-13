"""Серия по сети R08. Выполняем тот же файл, который пользователь открывает в IDE."""
import json
from pathlib import Path
import runpy
import sys

import pytest


@pytest.fixture
def study():
    return runpy.run_path('tutorials/optimization/09_antenna_study.py')


def test_network_study(study, tmp_path):
    build = study['experiment']
    requested = [dict(settle_s=t) for t in (0.5, 2)] + [dict(settle_s=2, sefd_jy=2000)]
    trial = build(**requested[0])
    assert [g.target_id for g in trial.goals.get_items()] == ['A', 'B']
    assert [c['expression']['goal_ids'] for c in trial.scenario.config['constraints']] == [['scan-0'], ['scan-1']]
    result = study['run'](tmp_path, requested)
    first, second, noisy = result['trials']
    assert len(first['measurements']) == 6 and first['scans'] == second['scans']
    assert first['margin_s'] - second['margin_s'] == pytest.approx(1.5)
    assert [row['noise_jy'] for row in result['trials']] == pytest.approx([.2, .2, .4])
    assert result['best'] == 1 and noisy['reason'] == 'Шум выше предела'
    assert first['boundary_s'] == pytest.approx(.5 + first['margin_s'])
    assert study['transition']([first, second]) is None
    assert study['transition']([second, noisy]) == (0, 1)
    study['plot'](result, tmp_path / 'case.png', case=2)
    assert (tmp_path / 'case.png').read_bytes().startswith(b'\x89PNG')

    # L1 must propose a second bandwidth only when L4 measures excess noise.
    cases = [requested[0], requested[2]]
    search = study['run'](tmp_path, cases, limit=.2, algorithm='bandwidth')
    assert len(cases) == 2 and 'bandwidth_hz' not in cases[1]
    assert search['best'] == 2
    assert [r['noise_jy'] for r in search['trials']] == pytest.approx([.2, .4, .2])
    assert search['trials'][2]['requested'] == dict(cases[1], bandwidth_hz=4e6)
    assert search['objectives'] == {'settle': 2}


def test_fixed_boundary(study, tmp_path):
    with study['open_study'](tmp_path) as planner:
        result = planner.evaluate(study['experiment'](0.5))
        limit = study['describe'](result, {})['boundary_s']
        assert study['verify_boundary'](planner, result, limit)
        assert not study['verify_boundary'](planner, result, limit - 0.1)

        # Rerun the measurements on the chosen times, even when GDS prefers other starts.
        plan = result.schedule
        first = plan.actions[0]
        draft = planner.edit(plan, changes=[dict(action_id=first.name, patch={'start_s':first.start_s+5.})])
        recalculated = planner.evaluate(draft)
        assert recalculated.feasible and recalculated.twin.success
        assert recalculated.science.metrics['noise'] == pytest.approx(.2)
        assert recalculated.schedule.actions[0].start_s == first.start_s + 5.
        assert recalculated.twin.executed_actions[0].start_s == first.start_s + 5.
        assert planner.measurements.latest['intent_ref'] == draft.name
        assert planner.measurements.latest['random_seed'] == draft.scenario.seed
        rejected = planner.evaluate(draft, repair_limit=1, raise_on_error=False)
        assert 'REPAIR_LIMIT_INVALID' in str(rejected.error)


def test_resume_and_search(study, tmp_path, monkeypatch):
    cases = [dict(settle_s=.5), dict(settle_s=2, sefd_jy=2000)]
    calls = []
    cache = study['EvaluationCache']
    original = cache.evaluate

    def track(self, intent, evaluator):
        def compute(candidate):
            calls.append(candidate.scenario.config['stations'][0]['settle_s'])
            return evaluator(candidate)
        return original(self, intent, compute)

    monkeypatch.setattr(cache, 'evaluate', track)
    run = study['run']
    def interrupted():
        yield cases[0]
        raise InterruptedError
    with pytest.raises(InterruptedError):
        run(tmp_path, interrupted())
    series = run(tmp_path, cases)
    assert calls == [.5, 2]
    search = run(tmp_path, cases, algorithm='descending')
    assert search['trials'] == series['trials'][::-1]
    assert search['best'] == 1
    assert [a['start_s'] for a in search['selected']] == [a['start_s'] for a in series['trials'][0]['scans']]
    assert search['objectives'] == {'settle': .5} and search['units'] == {'settle': 's'}
    relaxed = run(tmp_path, cases, limit=.45, algorithm='descending')
    assert len(relaxed['trials']) == 1 and relaxed['objectives'] == {'settle': 2}
    full = run(tmp_path, cases, limit=.45, algorithm='all', metric='margin')
    assert full['best'] == 0 and full['objectives']['margin'] == series['trials'][0]['margin_s']
    assert run(tmp_path, cases, limit=.1, algorithm='all')['best'] is None
    assert calls == [.5, 2]

    # A physicist changes only the script. Its metric favours settling near 0.6 s.
    source = Path(study['__file__']).read_text()
    custom = tmp_path / 'study.py'
    custom.write_text(source.replace("row[metric + '_s']", "-abs(row['settle_s'] - .6)"))
    experiment = runpy.run_path(str(custom))['run']
    selected = experiment(tmp_path, cases, limit=.45, algorithm='all')
    assert selected['objectives']['settle'] == pytest.approx(-.1)
    assert selected['best'] == 0
    assert selected['trials'][selected['best']]['requested'] == cases[0]
    saved = tmp_path / 'selected.json'
    saved.write_text(json.dumps(selected))
    monkeypatch.setattr(sys, 'argv', [str(custom), '--plot-only', str(saved), '--output', str(tmp_path)])
    runpy.run_path(str(custom), run_name='__main__')
    assert json.loads((tmp_path / 'report.json').read_text()) == json.loads(saved.read_text())
