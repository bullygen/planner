"""Small inputs for examples that use data from earlier steps in the books."""

from contextlib import chdir
import hashlib
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from textwrap import indent
from unittest.mock import patch


def check_fixture(name, code):
    if name in {'generate', 'infer', 'spectrum_run', 'spectrum'}:
        return check_spectrum(name, code)
    if name in {'optimizer_parameters', 'optimizer_settings', 'direct_optimizer', 'decision_codec', 'front'}:
        return check_optimizer(name, code)
    if name == 'receiver_result':
        namespace = {}
        exec(code, namespace)
        assert namespace['results']['sent_bytes'] == 200 and namespace['results']['stored_bytes'] == 550
        namespace['planner'].close()
        return
    if name == 'observation':
        from planner.world_source import load_world_project
        namespace = {'intent': load_world_project('tutorials/scenarios/S02/main.py').get_item('spacecraft-demo')}
        exec(code, namespace)
        assert namespace['program'].name == 'observing-program'
        return
    with TemporaryDirectory() as root, chdir(root):
        if name == 'programme':
            exec(code, {})
            assert len(json.loads(Path('programme.json').read_text())['scan_intents']) == 8
        elif name == 'user_geometry':
            namespace = {'user_geometry_builder': lambda width: {'width': width}}
            exec(code, namespace)
            assert namespace['build_world']() == {'width': 1.5}
        elif name == 'project_snapshot':
            from planner.domain import MissionProject
            from planner.presets.antenna import build_antenna_input

            project = MissionProject(name='example')
            project.add_item(build_antenna_input(scan_count=1))
            Path('context.json').write_text(json.dumps({'outputs': {'project': 'snapshot.json'}}))
            with patch.dict(os.environ, APS_SCRIPT_CONTEXT='context.json'):
                exec(code, {'build_project': lambda: project})
            assert json.loads(Path('snapshot.json').read_text())['entities'] == [x.to_dict() for x in project.get_items()]
        elif name == 'request':
            exec(code, {'payload': {'duration_s': 10.0}})
        elif name == 'sequence':
            from planner.presets.antenna import build_antenna_input

            goals = build_antenna_input(scan_count=3).goals.get_items()
            namespace = dict(zip(('prepare', 'observe', 'calibrate'), goals, strict=True))
            exec(code, namespace)
            assert len(namespace['goals']) == 3 and namespace['rules']
        elif name in {'simulator', 'dynamics', 'scheduler'}:
            from mujoco_planner_example import MechanismPlanningAdapter, example_intent, mujoco_module
            from planner import MissionPlanner
            from planner.domain import MissionProject
            from planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler

            intent = example_intent()
            project = MissionProject(name='check')
            project.add_item(intent)
            with MissionPlanner(project) as planner:
                namespace = dict(locals(), adapter=MechanismPlanningAdapter())
                exec(code, namespace)
                if name == 'simulator':
                    assert namespace['execution'].success
        else:
            raise ValueError(f'2539_DOC_EXAMPLE_UNKNOWN: {name}')


def check_spectrum(name, code):
    from scipy_spectrum_example import (example_planner, fit_spectrum, observer_module, science_module)

    planner, intent = example_planner(science=True)
    with planner:
        if name == 'spectrum_run':
            namespace = dict(locals())
            exec(code, namespace)
            assert namespace['estimate'].metrics['observations'] == 3
            return
        schedule = planner.schedule(intent)
        execution = planner.simulate(schedule)
        observer, science = observer_module.engine(), science_module.engine()
        dataset = observer.generate(execution, seed=42)
        if name == 'spectrum':
            exec(code, locals().copy())
            return
        rows, arrays = dataset.records, dataset.arrays
        metrics, units = {'observations': len(rows)}, {'observations': '1'}
        namespace = locals().copy()
        exec(f'def {name}(context):\n' + indent(code, '    '), namespace)
        if name == 'generate':
            result = namespace[name](observer.context(execution, 'generate', seed=42))
            assert result.records == rows and result.arrays == arrays
        else:
            result = namespace[name](science.context(dataset, 'infer'))
            assert result.inference['rank'] == 2 and result.metrics == metrics


def check_optimizer(name, code):
    from planner import MissionPlanner
    from planner.domain import MissionProject
    from scipy_plan_optimizer import DecisionCodec, ScipyPlanOptimizer, example_intent, optimizer_module

    intent, variables = example_intent()
    # Two distinct physical evaluations suffice to check the calling convention.
    variables[0].update(type="int", bounds=[20, 21])
    project = MissionProject(name='search')
    project.add_item(intent)
    with TemporaryDirectory() as root, MissionPlanner(project, run_directory=Path(root)) as planner:
        evaluator, directory = planner.evaluate, Path(root) / 'cache'
        namespace = locals().copy()
        if name in {'decision_codec', 'front'}:
            context = ScipyPlanOptimizer().context(intent, 'optimize', variables=variables, evaluator=evaluator,
                                                  directory=directory, mode='pareto')
            namespace.update(context=context, vector=[20])
            if name == 'front':
                namespace['best'] = context.evaluate(intent)
        exec(code, namespace)
        if name == 'decision_codec':
            assert namespace['evaluation'].feasible
        elif name == 'front':
            assert namespace['summary']['front']
        elif name == 'direct_optimizer':
            assert namespace['front']['front']
        else:
            assert namespace['result'].results['front']


def check_script(name, compiled):
    """Run the actual IDE examples with local project files and pinned results."""
    if name == 'mesh':
        with TemporaryDirectory() as root, chdir(root), patch.dict(os.environ):
            os.environ.pop('APS_SCRIPT_CONTEXT', None)
            mesh = Path('inputs/geometry/mesh.vtk')
            mesh.parent.mkdir(parents=True)
            mesh.write_bytes(b'# vtk DataFile Version 2.0\nMesh\nASCII\nDATASET POLYDATA\nPOINTS 0 float\n')
            exec(compiled, {})  # noqa: S102
            assert json.loads(Path('outputs/report').read_bytes()) == {'Размер сетки в байтах': mesh.stat().st_size}
    elif name == 'delay_residuals':
        plan = {'actions': [{'duration_s': 5}]}
        rows = [dict(usable=False), dict(usable=True, observed_delay_s=3e-12, expected_delay_s=0.)]
        for sample, rms in [(rows, 3.), (rows[:1], None)]:
            check_report(compiled, {'план': plan, 'измерения': {'records': sample}},
                         {'Действий': 1, 'Сумма длительностей, с': 5, 'Пригодных измерений': len(sample)-1,
                          'СКО задержки, пс': rms}, declared_output=True)
    elif name == 'observation_progress':
        inputs = {'наблюдения': {'sources': [
            dict(id='A', requests=2, completed=1, executed_s=30.),
            dict(id='B', requests=0, completed=0, executed_s=0.)]}}
        check_report(compiled, inputs, [['A', 2, 1, 30.], ['B', 0, 0, 0.]], declared_output=True)
    elif name == 'durations':
        inputs = {'опыт1': {'actions': [{'duration_s': 3}, {'duration_s': 5}]},
                  'опыт2': {'schedule': {'actions': [{'duration_s': 20}]}}}
        check_report(compiled, inputs, {'Разность суммарных длительностей, с': 12})
    elif name == 'changes':
        change = {'action_id': 'scan', 'patch': {'start_s': 7}}
        draft = {'provenance': {'calendar_overlay': {'changes': [change]}}}
        inputs = {'исходное': {'actions': [{'name': 'scan', 'start_s': 5}]},
                  'правка': {'manual_schedule': draft},
                  'ремонт': {'schedule': {'actions': [{'name': 'scan', 'start_s': 9}]}}}
        for start, items in [(9, {'actions': [{'name': 'scan', 'start_s': 7}]}),
                             (None, {'data': {'observations': [{'id': 'scan'}]}})]:
            inputs['правка']['manual_schedule'] = draft | items
            check_report(compiled, inputs, {'Начало, с': {'исходное': 5, 'правка': 7, 'ремонт': start}})
            inputs['ремонт']['schedule']['actions'] = []
    else:
        raise ValueError(f'2539_DOC_EXAMPLE_UNKNOWN: {name}')


def check_report(compiled, inputs, expected, *, declared_output=False):
    with TemporaryDirectory() as root, chdir(root), patch.dict(os.environ, APS_SCRIPT_CONTEXT='context.json'):
        context = {'inputs': {}, 'input_refs': {}, 'results': {}, 'outputs': {}}
        report = Path('report.json')
        if declared_output:
            report = Path('outputs') / report
            context['outputs']['report'] = str(report)
        for name, value in inputs.items():
            raw = json.dumps(value).encode()
            Path(name).write_bytes(raw)
            context['inputs'][name] = str(Path(name).resolve())
            context['input_refs'][name] = {'role': 'result', 'size_bytes': len(raw),
                                           'sha256': hashlib.sha256(raw).hexdigest()}
            context['results'][name] = {'payloads': {}}
        Path('context.json').write_text(json.dumps(context))
        exec(compiled, {})  # noqa: S102
        assert json.loads(report.read_bytes()) == expected
