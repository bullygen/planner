"""Явный каталог учебных сценариев для Python, CLI и web adapters."""


def demo(scenario="antennaarray", *, seed=42, **options):
    """Одинаковые fixtures во всех интерфейсах; неизвестный сценарий не угадывается."""
    if scenario == "antennaarray":
        from mission_planner.scenarios.antenna.antennaarray import demo_intent
    elif scenario == "spacecraft":
        from mission_planner.scenarios.spacecraft.spacecraft import demo_intent
    elif scenario == "svlbi":
        from mission_planner.scenarios.svlbi import demo_intent
    elif scenario == "training":
        from mission_planner.scenarios.training import demo_intent
    else:
        from mission_planner.errors import PlannerError
        raise PlannerError("SCENARIO_UNAVAILABLE", "Для этого сценария требуется полная импортированная конфигурация")
    return demo_intent(seed=seed, **options)
