"""Преобразование переменных L1 в параметры опыта."""


def decision_handlers():
    """Предметные переменные L1; новый прибор передаёт собственный набор codec."""
    from planner.plugins.outer.antenna.antenna_decisions import AntennaChoice
    from planner.plugins.outer.optimization.goal_parameters import GoalParameter
    from planner.plugins.outer.optimization.system_decisions import SystemParameter
    from planner.plugins.outer.spacecraft.spacecraft_decisions import SpacecraftRoll
    antenna, goal = AntennaChoice(), GoalParameter()
    return {'source_choice': antenna, 'station_subset_choice': antenna, 'roll': SpacecraftRoll(),
            'goal_parameter': goal, 'goal_choice': goal,
            'system_parameter': SystemParameter()}
