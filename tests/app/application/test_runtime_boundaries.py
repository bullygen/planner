"""Новый условный прибор: общий check, управление и worker без встроенных моделей."""

import json
from typing import ClassVar

from planner.runtime.extensions import ApplicationPlugin
from planner import MissionPlanner
from planner.runtime.registry import engine_spec

from planner.domain import DataProduct
from planner.domain.plans import schedule_hash
from planner.ports.tasks import ScenarioTask


class LaboratoryTwin:
    SCENARIOS = ('laboratory',)

    def __init__(self):
        self.spec = engine_spec(type(self), 'twin', 'laboratory')
        self.control = None

    def bind_run_control(self, control):
        self.control = control


class LaboratoryScheduler:
    SCENARIOS = ('laboratory',)

    def __init__(self):
        self.spec = engine_spec(type(self), 'scheduler', 'laboratory')
        self.calls = []

    def plan(self, intent):
        raise NotImplementedError('Fixture только проверяет заданный план')

    def repair(self, plan, feedback):
        raise NotImplementedError('Fixture не выполняет поиск')

    def check(self, schedule, *, twin, revalidate_block_configuration=False, dynamics=True):
        self.calls.append((twin, revalidate_block_configuration))
        result = schedule.clone()
        result.status, result.checked_hash = 'FEASIBLE', schedule_hash(result)
        return result


def register(registry, **context):
    registry.register(LaboratoryTwin())
    registry.register(LaboratoryScheduler())


class ReadSensor(ScenarioTask):
    TASK = 'read_sensor_fixture'
    RESULT_TYPES = (DataProduct,)
    RESULT_FORMATS = ('laboratory-readings-1.0',)
    INPUT_FORMATS: ClassVar = {'dataproduct': ('laboratory-readings-1.0',)}

    def run_dataproduct(self, obj, attributes):
        twin = self.planner.registry.get('twin', 'laboratory')
        assert twin.control is not None
        twin.control.check()
        assert not twin.control.cancelled()
        twin.control.progress({'readings': 1})
        result = obj.clone()
        result.data = {'value': 1., 'fixture': True}
        return self.keep(result)


PLUGIN = ApplicationPlugin(name='laboratory-fixture', register_engines=register, tasks=(ReadSensor,))


def test_worker_completes_without_builtin_engines_or_simulator_installation(tmp_path, monkeypatch):
    from soap_adapter import provenance as soap_provenance

    from aps_app.jobs import invocation, run_controller
    from aps_app.jobs.job_manager import JobManager
    from planner.plugins import runtime_provenance
    from planner.storage.local_project_store import ProjectStore

    def forbidden(*args, **kwargs):
        raise AssertionError('Unrelated simulator installation must not be inspected')

    monkeypatch.setattr(soap_provenance, 'soap_manifest', forbidden)
    # Patch the imported alias too, restoring both names after the test. Otherwise
    # a first import during this test can retain forbidden in later worker tests.
    monkeypatch.setattr(runtime_provenance, 'soap_manifest', forbidden)
    monkeypatch.setattr(invocation, 'MissionPlanner', lambda *args, plugins=None, **kwargs: MissionPlanner(*args, plugins=(PLUGIN,), **kwargs))
    store = ProjectStore(tmp_path)
    project = store.create('laboratory')
    product = DataProduct(name='input', format_id='laboratory-readings-1.0')
    project.add_item(product)
    store.save(project.name, project)
    jobs = JobManager(store, plugins=(PLUGIN,))
    job = jobs.enqueue(project.name, 'run_task', product.name, {'task': ReadSensor.TASK}, 'test', project.fingerprint())
    claim = jobs.claim(job_id=job['id'])
    run_controller.execute_job(store.root, job['id'], claim['token'])
    final = jobs.get(job['id'])
    assert final['status'] == 'COMPLETE', final
    assert store.open(project.name).get_item(final['result_name']).data == {'value': 1., 'fixture': True}
    manifest = json.loads((store.project_path(project.name) / 'runs' / job['id'] / 'manifest.json').read_text())
    assert manifest['versions']['plugin_inputs'] == {}
    assert {row['spec']['plugin_id'] for row in manifest['versions']['engines']} == {'laboratory'}
