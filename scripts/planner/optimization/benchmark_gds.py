"""Замеры коротких задач с реальными L2/L3. Запускать через scripts/local_check.py.

Никаких моделей-заглушек, браузера или поиска по рабочему дереву. CPU и память
cgroup относятся к данной проверке; сумма RSS/PSS снимается с её процессов.
Пиковый счётчик cgroup включает также учтённые ядром файловые страницы.
"""
import argparse
import hashlib
import json
import threading
import time
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


class Measurement:
    def __init__(self, output):
        self.output = output
        self.root = Path('/sys/fs/cgroup') / Path('/proc/self/cgroup').read_text().strip().split('::', 1)[1].lstrip('/')
        if (self.root/'memory.max').read_text().strip() == 'max' or int((self.root/'memory.max').read_text()) > 1024**3:
            raise RuntimeError('2480_CHECK_GUARD_REQUIRED: Нужен действующий local_check, пределы не обходятся')
        if 'aps-local-check-' not in str(self.root):
            raise RuntimeError('2480_CHECK_GUARD_REQUIRED: Run through scripts/local_check.py')
        self.start = time.monotonic()
        self.phase = 'initialization'
        self.phases = {}
        self.stop = threading.Event()
        self.lock = threading.Lock()
        self.stream = output.with_suffix('.jsonl').open('w', buffering=1)
        self.thread = threading.Thread(target=self.watch, daemon=True)
        self.thread.start()

    def sample(self):
        with self.lock:
            rss = pss = 0
            for pid in (self.root/'cgroup.procs').read_text().split():
                try:
                    for line in Path('/proc',pid,'smaps_rollup').read_text().splitlines():
                        if line.startswith('Rss:'): rss += int(line.split()[1])*1024
                        elif line.startswith('Pss:'): pss += int(line.split()[1])*1024
                except OSError:
                    pass
            cpu = dict(line.split() for line in (self.root/'cpu.stat').read_text().splitlines())
            value = {'elapsed_s':time.monotonic()-self.start, 'phase':self.phase,
                     'rss_bytes':rss,'pss_bytes':pss,
                     'memory_current_bytes':int((self.root/'memory.current').read_text()),
                     'memory_peak_bytes':int((self.root/'memory.peak').read_text()),
                     'cpu_s':int(cpu['usage_usec'])/1e6}
            self.stream.write(json.dumps(value)+'\n')
            return value

    def watch(self):
        while not self.stop.wait(.1):
            self.sample()

    @contextmanager
    def stage(self, name):
        self.phase = name
        before = self.sample()
        try:
            yield
        finally:
            after = self.sample()
            wall = after['elapsed_s']-before['elapsed_s']
            cpu = after['cpu_s']-before['cpu_s']
            self.phases[name] = {'wall_s':wall,'cpu_s':cpu,'cpu_percent_one_core':100*cpu/wall if wall else None,
                                 'rss_before_bytes':before['rss_bytes'],'rss_after_bytes':after['rss_bytes'],
                                 'pss_before_bytes':before['pss_bytes'],'pss_after_bytes':after['pss_bytes'],
                                 'cgroup_peak_bytes':after['memory_peak_bytes']}

    def close(self):
        self.stop.set();self.thread.join(timeout=2)
        final = self.sample();self.stream.close()
        return final


def prepare(data_root, project_id, object_name):
    """Read an explicit saved input; no built-in experiment factories or app services."""
    from planner import MissionPlanner
    from planner.storage.local_project_store import ProjectStore
    store = ProjectStore(data_root)
    project = store.open(project_id)
    return MissionPlanner(project, artifact_store=store), project.get_item(object_name)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data-root', type=Path, required=True)
    parser.add_argument('--project', required=True)
    parser.add_argument('--object', required=True)
    parser.add_argument('--label',required=True)
    parser.add_argument('--output',type=Path,required=True)
    args = parser.parse_args()
    if args.output.exists():
        raise ValueError('2455_BUILD_OUTPUT_OCCUPIED: Use a fresh output; previous measurements are retained')
    args.output.parent.mkdir(parents=True, exist_ok=True)
    measurement = Measurement(args.output)
    report = {'case':args.project + ':' + args.object,'label':args.label,'status':'running','sample_interval_s':.1,
              'limits':{'ram_bytes':1024**3,'cpu_quota_percent':100,'wall_s':60}}
    args.output.write_text(json.dumps(report)+'\n')
    try:
        with measurement.stage('prepare'):
            import gds
            import gds._core
            planner,intent = prepare(args.data_root, args.project, args.object)
            from planner.storage.local_project_store import digest
            report.update(gds_version=gds.__version__,native_sha256=hashlib.sha256(Path(gds._core.__file__).read_bytes()).hexdigest(),
                input_identity=digest(intent.to_dict()),goals=len(intent.goals.get_items()),
                horizon_s=intent.snapshot.horizon_s,quantum_s=intent.snapshot.time_quantum_s,
                scheduler=intent.snapshot.profile.scheduler,twin=intent.snapshot.profile.twin,
                input= intent.to_dict())
        with measurement.stage('planning'):
            plan = planner.schedule(intent)
        report.update(plan_status=plan.status,planned_actions=len(plan.actions),
                      gds_counters=plan.diagnostics.get('gds_counters'),
                      violations=[item.code for item in plan.violations])
        if plan.status == 'FEASIBLE':
            with measurement.stage('execution'):
                execution = planner.materialize(planner.simulate(plan))
            report.update(execution_success=execution.success,executed_actions=len(execution.executed_actions))
        report['status'] = 'complete'
    except BaseException as error:
        report.update(status='failed',error_type=type(error).__name__,error=str(error))
        raise
    finally:
        final = measurement.close()
        report.update(phases=measurement.phases,final=final)
        args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
        print(json.dumps({key:report.get(key) for key in ('case','label','gds_version','status','plan_status',
              'planned_actions','execution_success','executed_actions','error')}
              | {'phases':measurement.phases,'peak_MiB':final['memory_peak_bytes']/1024**2},ensure_ascii=False))


if __name__=='__main__':
    main()
