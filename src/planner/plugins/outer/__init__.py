"""Преобразование переменных L1 в параметры опыта."""


def decision_handlers():
    """Предметные переменные L1; новый прибор передаёт собственный набор codec."""
    from planner.plugins.outer.antenna.antenna_decisions import AntennaChoice
    from planner.plugins.outer.optimization.goal_parameters import GoalParameter
    from planner.plugins.outer.optimization.system_decisions import SystemParameter
    from planner.plugins.outer.spacecraft.spacecraft_decisions import SpacecraftRoll
    return {'source_choice': AntennaChoice(), 'station_subset_choice': AntennaChoice(), 'roll': SpacecraftRoll(),
            'goal_parameter': GoalParameter(), 'goal_choice': GoalParameter(),
            'system_parameter': SystemParameter()}
