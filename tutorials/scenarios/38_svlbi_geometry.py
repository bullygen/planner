"""КРСДБ §21: geometry-only из сохранённого TwinRunResult через общие MSB операции.

Файл определяет функцию и сам вычислений не запускает. Передайте исполнение
и явную сетку из docs/L4_science/spacecraft/interferometry.md. Используется полная ARIADNA
с явно настроенными входами; SOAP, GDS и сеть не вызываются.
Размер сохранённого исполнения и выбранной сетки определяет стоимость L4.
"""


def geometry_from_execution(planner, execution, *, geometry):
    """Новый снимок профиля L4 сохраняет исходные действия и телеметрию L3.

    geometry содержит source_id, sample_interval_s, max_samples,
    beam_weighting и beam_grid. Частоты берутся из science.bands сохранённого
    сценария. Исходное исполнение остаётся прежним; оба результата сохраняет MSB.
    """
    from copy import deepcopy

    selected = execution.clone()
    selected.schedule.scenario.profile.observation = 'uv_geometry'
    selected.schedule.scenario.profile.science = 'uv_beam'
    selected.schedule.scenario.config['science']['geometry'] = deepcopy(geometry)
    dataset = planner.synthesize(selected)
    return dataset, planner.infer(dataset)
