"""РСДБ космос–космос"""

from planner import experiment


@experiment('space-space-flux')
def run_experiment(planner, project):
    """Назначить общие времена, исполнить оба борта, совместно коррелировать и оценить поток."""
    world = project.get_item("space-space-array")
    program = planner.prepare(world)
    schedule = planner.schedule(program)
    check = planner.check(schedule)
    execute = planner.simulate(check, seed=42)
    measure = planner.synthesize(execute, seed=42)
    estimate = planner.infer(measure)
    return check, execute, measure, estimate
