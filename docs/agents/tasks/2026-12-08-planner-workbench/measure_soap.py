"""Measure the S02 planner, native SOAP processes and resulting turn on one CPU."""
import json
import os
from pathlib import Path
import resource
import runpy
from tempfile import TemporaryDirectory
import time
from unittest.mock import patch


def main():
    core = min(os.sched_getaffinity(0))
    os.sched_setaffinity(0, {core})
    for key in ('OPENBLAS_NUM_THREADS', 'OMP_NUM_THREADS', 'MKL_NUM_THREADS', 'NUMEXPR_NUM_THREADS'):
        os.environ[key] = '1'

    from planner import MissionPlanner
    from planner.plugins.scheduler.spacecraft.spacecraft_callbacks import SpacecraftCallbacks
    from soap_adapter.runner import SoapRunner

    root = Path(__file__).resolve().parents[4]
    program = runpy.run_path(str(root / 'tutorials/scenarios/13_single_dish_program.py'))
    project = program['make_project']()
    world = next(item for item in project.get_items()
                 if getattr(item, 'format_id', None) == 'experiment-system-1.0')
    stage = 'l2'
    is_turn = False
    launches = []
    queries = []
    run = SoapRunner.run
    turn = SpacecraftCallbacks.transition

    def observed_run(*args, **kwargs):
        outcome = run(*args, **kwargs)
        launches.append({'stage': stage, 'in_transition': is_turn, 'wall_s': outcome.duration_seconds,
                         'reason': outcome.reason})
        return outcome

    def observed_turn(callbacks, request):
        nonlocal is_turn
        is_turn = True
        started = time.perf_counter()
        try:
            result = turn(callbacks, request)
            queries.append({'status': str(result.status), 'reserved_s': result.seconds,
                            'wall_s': time.perf_counter() - started})
            return result
        finally:
            is_turn = False

    report = {'cpu': core}
    with TemporaryDirectory() as work, MissionPlanner(project, run_directory=work) as planner, \
            patch.object(SoapRunner, 'run', observed_run), patch.object(SpacecraftCallbacks, 'transition', observed_turn):
        bound = planner.run_task(world, task='bind_experiment_system')
        intent = planner.run_task(bound, task='compile_experiment_system')
        assert intent.initial_schedule is None and all(not goal.windows for goal in intent.goals.get_items())
        started = time.perf_counter()
        plan = planner.schedule(intent)
        report.update(status=plan.status, planning_wall_s=time.perf_counter()-started,
                      planning_process_rss_mib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024,
                      gds_counters=plan.diagnostics.get('gds_counters'),
                      goals=len(intent.goals.get_items()), quantum_s=intent.scenario.time_quantum_s,
                      domain_sizes=[row['size'] for row in plan.diagnostics['gds_search_view']['goals']])
        assert plan.status == 'FEASIBLE', plan.violations
        stage = 'l3'
        started = time.perf_counter()
        checked = planner.check(plan)
        execution = planner.simulate(checked, seed=42)
        report.update(check_simulate_wall_s=time.perf_counter()-started, executed=execution.success,
                      native_turns=execution.provenance.get('native_action_durations', []))
        assert execution.success and report['native_turns']
    report.update(soap_processes=launches, transition_queries=queries)
    print(json.dumps(report, ensure_ascii=False))


if __name__ == '__main__':
    main()
