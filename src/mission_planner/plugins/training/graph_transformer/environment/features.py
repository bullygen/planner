"""Сценарные признаки; общий graph encoder не требует ресурсной модели КА."""


def initial_state(scenario, *, plugins=None):
    """Выбор установленного адаптера; список приборов не зашит в decoder."""
    from mission_planner.plugins.training.graph_transformer.environment.registry import training_domain
    return training_domain(scenario.scenario, plugins=plugins).initial_features(scenario)


def measured_state(scenario, row, *, plugins=None):
    """Только преобразование реально полученной телеметрии соответствующего twin."""
    from mission_planner.plugins.training.graph_transformer.environment.registry import training_domain
    return training_domain(scenario.scenario, plugins=plugins).measured_features(scenario, row)
