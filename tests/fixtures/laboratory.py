"""Проверка расписания и чтение показаний лабораторного прибора без встроенной физики."""


from planner.domain import DataProduct
from planner.domain.plans import schedule_hash
from planner.ports.tasks import project_task
from planner.runtime.extensions import ApplicationPlugin
from planner.runtime.registry import engine_spec


class LaboratoryTwin:
    DOMAINS = ('laboratory',)

    def __init__(self):
        self.spec = engine_spec(type(self), 'twin', 'laboratory')
        self.control = None

    def bind_run_control(self, control):
        self.control = control


class LaboratoryScheduler:
    DOMAINS = ('laboratory',)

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


@project_task('read_sensor_fixture', (DataProduct,), (DataProduct,),
    result_formats=('laboratory-readings-1.0',),
    input_format_variants={'DataProduct': ('laboratory-readings-1.0',)})
def ReadSensor(task, obj, attributes):
    twin = task.planner.registry.get('twin', 'laboratory')
    assert twin.control is not None
    twin.control.check()
    assert not twin.control.cancelled()
    twin.control.progress({'readings': 1})
    result = obj.clone()
    result.data = {'value': 1., 'fixture': True}
    return task.keep(result)


PLUGIN = ApplicationPlugin(name='laboratory-fixture', register_engines=register, tasks=(ReadSensor,))


@project_task('laboratory_copy', (DataProduct,), (DataProduct,))
def LabCopy(task, obj, attributes):
    result = obj.clone()
    result.data = {'copied': True}
    return task.keep(result)
