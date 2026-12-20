"""Наземная РСДБ и ПВЗ"""

from planner import experiment


@experiment('network-delays')
def run_experiment(planner, project):
    """Один общий план; каждая базовая задержка формируется на исполненной паре."""
    world = project.get_item("network-world")
    program = planner.prepare(world)
    schedule = planner.schedule(program)
    check = planner.check(schedule)
    execute = planner.simulate(check, seed=42)
    measure = planner.synthesize(execute, seed=42)
    estimate = planner.infer(measure)
    return check, execute, measure, estimate
