"""Measure the S03 antenna example on Linux from an installed APS checkout.

Run memory and plan in separate fresh processes with the same scan count.
"""
import argparse
import ctypes
import gc
import json
import os
from pathlib import Path
import resource
import runpy
import sys
import time
from tempfile import TemporaryDirectory
from unittest.mock import patch


class MallInfo(ctypes.Structure):
    _fields_ = [(name, ctypes.c_size_t) for name in (
        'arena', 'ordblks', 'smblks', 'hblks', 'hblkhd', 'usmblks',
        'fsmblks', 'uordblks', 'fordblks', 'keepcost')]


LIBC = ctypes.CDLL(None)
LIBC.mallinfo2.restype = MallInfo


def allocated():
    info = LIBC.mallinfo2()
    return info.uordblks + info.hblkhd


def measure_network(compiled):
    """Incremental native heap including mmap chunks, with compiled CSP held live."""
    # libstdc++ uses the process allocator on this Linux build. The native
    # network copies some state and references the already compiled problem.
    gc.collect()
    before = allocated()
    first = compiled.make_network(42)
    one = allocated() - before
    copies = 8
    more = [None] * copies
    before_more = allocated()
    for i in range(copies):
        more[i] = compiled.make_network(42)
    per_copy = (allocated() - before_more) / copies
    assert first is not None
    return {'native_bytes_first': one, 'native_bytes_per_copy': per_copy,
            'copies': copies, 'domain_sizes': compiled.domain_sizes}


def measure_problem(problem):
    gc.collect()
    before = allocated()
    compiled = problem.compile()
    compile_delta = allocated() - before
    return {'native_bytes_compile_delta': compile_delta, **measure_network(compiled)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=['memory', 'plan', 'memory-soap'])
    parser.add_argument('scans', type=int, nargs='?')
    args = parser.parse_args()
    cpu = min(os.sched_getaffinity(0))
    os.sched_setaffinity(0, {cpu})
    for key in ('OPENBLAS_NUM_THREADS', 'OMP_NUM_THREADS', 'MKL_NUM_THREADS', 'NUMEXPR_NUM_THREADS'):
        os.environ[key] = '1'
    from planner import MissionPlanner
    from planner.domain import MissionProject
    from planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler
    import gds

    root = Path(__file__).resolve().parents[4]
    if args.mode == 'memory-soap':
        if args.scans is not None:
            parser.error('memory-soap uses the standard S02 input')
        from planner.runtime.scheduling import planning_engine
        project = runpy.run_path(str(root / 'tutorials/scenarios/13_single_dish_program.py'))['make_project']()
        world = next(item for item in project.get_items() if getattr(item, 'format_id', '') == 'experiment-system-1.0')
        with TemporaryDirectory() as work, MissionPlanner(project, run_directory=work) as planner:
            bound = planner.run_task(world, task='bind_experiment_system')
            intent = planner.run_task(bound, task='compile_experiment_system')
            assert intent.initial_schedule is None and not any(g.windows for g in intent.goals.get_items())
            scheduler = planning_engine(planner, intent.scenario)
            problem, _ = scheduler.compile(intent)
            print(json.dumps({'scenario': 'S02', 'cpu': cpu, 'gds': gds.__version__,
                              'horizon_s': intent.scenario.horizon_s, **measure_problem(problem)}))
        return
    if args.scans is None or args.scans < 1:
        parser.error('the S03 modes require a positive scan count')
    build = runpy.run_path(str(root / 'tutorials/scenarios/14_ground_eop_session.py'))['make_intent']
    path = root / 'build/aps/projects/model-inputs/models/ariadna/linux_p1550p2650.440t'
    intent = build(ephemeris_path=path, scan_count=args.scans)
    assert intent.initial_schedule is None and not any(g.windows for g in intent.goals.get_items())
    report = {'mode': args.mode, 'cpu': cpu, 'gds': gds.__version__, 'scans': args.scans,
              'horizon_s': intent.scenario.horizon_s, 'quantum_s': intent.scenario.time_quantum_s,
              'seed': intent.seed}
    if args.mode == 'memory':
        from planner.plugins.twin.antenna.antennaarray import AntennaTwin
        problem, _ = GdsScheduler().with_twin(AntennaTwin()).compile(intent)
        report.update(measure_problem(problem))
    else:
        project = MissionProject(name='measure-s03')
        project.add_item(intent)
        from planner.plugins.twin.antenna.antennaarray import AntennaTwin
        transition = AntennaTwin.station_transition
        calls = {}

        def recorded(twin, *parameters, **options):
            caller = sys._getframe(1).f_code.co_name
            row = calls.setdefault(caller, {'attempts': 0, 'completed': 0, 'wall_s': 0.})
            row['attempts'] += 1
            start = time.perf_counter()
            try:
                movement = transition(twin, *parameters, **options)
            finally:
                row['wall_s'] += time.perf_counter() - start
            duration = movement['duration_s']
            row['completed'] += 1
            row['min_s'] = min(row.get('min_s', duration), duration)
            row['max_s'] = max(row.get('max_s', duration), duration)
            return movement

        with TemporaryDirectory() as work, MissionPlanner(project, run_directory=work) as planner, \
                patch.object(AntennaTwin, 'station_transition', recorded):
            wall, cpu_start = time.perf_counter(), time.process_time()
            plan = planner.schedule(intent)
            report.update(wall_s=time.perf_counter()-wall, cpu_s=time.process_time()-cpu_start,
                          peak_rss_mib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/1024,
                          status=plan.status, twin_turn_queries=calls, starts_s=[a.start_s for a in plan.actions],
                          counters=plan.diagnostics.get('gds_counters'),
                          domain_sizes=[r['size'] for r in plan.diagnostics['gds_search_view']['goals']])
    print(json.dumps(report, ensure_ascii=False))


if __name__ == '__main__':
    main()
