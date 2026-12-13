"""Минимальные входы GDS для проверок предпочтений APS."""

import gds


def problem(count=1):
    """Каждое искусственное действие имеет собственный ресурс и два размещения."""
    value = gds.Problem(2)
    for index in range(count):
        resource = gds.Resource()
        resource.name = f'fixture-{index}'
        value.add_resource(resource)
        action, mode = gds.Action(), gds.Mode()
        action.name, mode.resource, mode.duration = f'action-{index}', index, 1.
        action.modes = [mode]
        value.add_action(action)
    return value


def weights(biases=(), pairs=()):
    """Явно заданные безразмерные поправки; никакой модели прибора."""
    value = gds.NetworkWeights()
    value.biases, value.pairs = list(biases), list(pairs)
    return value
