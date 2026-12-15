"""Feed the actual browser-generated constraint to the installed GDS-backed scheduler."""

import json
from pathlib import Path
import subprocess

import pytest

from planner.domain.preferences import action_suitability, bind_preference
from planner.plugins.experiment.experiment_system import system_product
from tests.fixtures.coordinated_cases import coordinated_system


def from_board(world, points):
    node = Path('build/tools/node-v26.13.1-linux-x64/bin/node')
    script = """
        import {readFileSync} from 'node:fs';
        import {saveCurve} from './src/app/web/src/world/catalogue/curve.ts';
        const [world,points]=JSON.parse(readFileSync(0,'utf8'));
        console.log(JSON.stringify(saveCurve(world,'target',points).data));
    """
    raw = subprocess.check_output([node if node.is_file() else 'node', '--input-type=module', '-e', script],
                                  text=True, input=json.dumps([world.to_dict(), points]))
    return json.loads(raw)


@pytest.mark.parametrize('left,right,expected',[(1.,.25,120.),(.25,1.,125.)])
def test_gds_receives_source_curve_scores(left,right,expected):
    planner, world = coordinated_system()
    world.data['observations'][0]['window_s'] = [120.,145.]
    definition = from_board(world, [[120.,left],[125.,right],[155.,.5]])
    rule, = definition['constraints']
    mapped = {row['id']:row['id'] for row in definition['observations']}
    pref = bind_preference(rule, mapped, reference=rule['name'])
    assert pref.goal_ids == ('joint-first','joint-second')
    for start, score in [(10.,left),(122.5,.625),(130.,right+(.5-right)/6),(185.,.5)]:
        assert action_suitability(pref,start_s=start,duration_s=20,parameters={}) == pytest.approx(score)
    result = planner.run_task(system_product('curve',definition),task='evaluate_experiment_system',repair_limit=0)
    assert result.feasible and result.twin.success
    assert next(a.start_s for a in result.schedule.actions if a.goal_id=='joint-first') == expected
    trace = result.schedule.diagnostics['gds_suitability']['series']
    actual = next(row for row in trace if row['constraint']==rule['name'] and row['goal']=='joint-first')
    assert dict(actual['points']) == pytest.approx({120.:left,125.:right})


def test_largest_source_curve_passes_the_expression_budget():
    _, world = coordinated_system()
    points = [[i,1.-i*.1] for i in range(10)]
    rule, = from_board(world,points)['constraints']
    pref=bind_preference(rule,{r['id']:r['id'] for r in world.data['observations']},reference=rule['name'])
    for start,score in points:
        assert action_suitability(pref,start_s=start,duration_s=20,parameters={})==pytest.approx(score)
