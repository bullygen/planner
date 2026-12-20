"""Космическая РСДБ космос–Земля"""

from planner import experiment


@experiment('svlbi-image')
def run_experiment(planner, project):
    """План GDS, проверка, фактическая орбита SOAP, видности и восстановление яркости."""
    world = project.get_item("space-ground-array")
    program = planner.prepare(world)
    schedule = planner.schedule(program)
    check = planner.check(schedule)
    execute = planner.simulate(check, seed=42)
    measure = planner.synthesize(execute, seed=42)
    estimate = planner.infer(measure)
    return check, execute, measure, estimate
