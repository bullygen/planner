"""Солнечный мониторинг"""

from planner import experiment


@experiment('solar-monitoring')
def run_experiment(planner, project):
    """Общий GDS и SOAP; у каждого солнечного прибора собственные измерения и результат обнаружения."""
    world = project.get_item('solar-world')
    program = planner.prepare(world)
    schedule = planner.schedule(program)
    check = planner.check(schedule)
    execute = planner.simulate(check, seed=42)
    measure = planner.run_task(
        execute,
        task='synthesize_instrument',
        instrument_id='receiver',
        input_ref='transmitting-spacecraft',
        seed=42,
    )
    estimate = planner.infer(measure)
    auxiliary = planner.run_task(
        execute,
        task='synthesize_instrument',
        instrument_id='receiver',
        input_ref='second-spacecraft',
        seed=43,
    )
    auxiliary_events = planner.infer(auxiliary)
    return check, execute, measure, estimate, auxiliary, auxiliary_events
