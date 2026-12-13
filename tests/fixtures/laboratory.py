"""Проверка расписания и чтение показаний лабораторного прибора без встроенной физики."""

from typing import ClassVar

from planner.domain import DataProduct
from planner.domain.plans import schedule_hash
from planner.ports.tasks import ScenarioTask
from planner.runtime.extensions import ApplicationPlugin
from planner.runtime.registry import engine_spec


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


class LabCopy(ScenarioTask):
    TASK = 'laboratory_copy'
    RESULT_TYPES = (DataProduct,)

    def run_dataproduct(self, obj, attributes):
        result = obj.clone()
        result.data = {'copied': True}
        return self.keep(result)
