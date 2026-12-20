"""Форма солнечного экрана"""

from planner import experiment


@experiment('sunshade-study')
def run_experiment(planner, project):
    """GDS выбирает начала, SOAP рассчитывает силы и моменты, радиометр оценивает сигнал."""
    world = project.get_item("screen-trial")
    program = planner.prepare(world)
    schedule = planner.schedule(program)
    check = planner.check(schedule)
    execute = planner.simulate(check, seed=42)
    measure = planner.synthesize(execute, seed=42)
    estimate = planner.infer(measure)
    return check, execute, measure, estimate
