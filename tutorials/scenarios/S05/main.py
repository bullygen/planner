"""Группировка аппаратов"""

from planner import experiment


@experiment('shared-receiver-program')
def run_experiment(planner, project):
    """Общий GDS размещает контакты. Два SOAP и привод станции исполняют один план."""
    world = project.get_item("two-spacecraft")
    program = planner.prepare(world)
    schedule = planner.schedule(program)
    check = planner.check(schedule)
    execute = planner.simulate(check, seed=42)
    delivery = planner.inspect(execute, get="final_state")
    return check, execute, delivery
