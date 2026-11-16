"""КРСДБ §21: geometry-only из сохранённого TwinRunResult через общие MSB операции.

Передайте сохранённый TwinRunResult и явно выберите источник. Сетка карты
задана ниже в коде; её можно заменить в блокноте. Используется полная ARIADNA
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
    selected.schedule.scenario.profile.observation = "uv_geometry"
    selected.schedule.scenario.profile.science = "uv_beam"
    selected.schedule.scenario.config["science"]["geometry"] = deepcopy(geometry)
    dataset = planner.synthesize(selected)
    return dataset, planner.infer(dataset)


if __name__ == '__main__':
    import argparse
    import json
    from pathlib import Path
    from mission_planner.app.manipulator import MissionPlanner
    from mission_planner.domain import MissionProject, TwinRunResult

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--execution', type=Path, required=True, help='Полный сохранённый TwinRunResult в JSON')
    parser.add_argument('--source-id', required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    execution = TwinRunResult.from_dict(json.loads(args.execution.read_text()))
    project = MissionProject(name='geometry')
    project.add_item(execution)
    geometry = {
        'source_id': args.source_id,
        'sample_interval_s': 2.,  # Интервал выборки исполненной траектории, s.
        'max_samples': 1000,     # Вычислительный бюджет, не число требуемых измерений.
        'beam_weighting': 'equal_samples',
        # Шаг направляющих косинусов безразмерен; вблизи центра равен углу rad.
        'beam_grid': {'shape': [5, 5], 'pixel_direction_cosine': 1e-8, 'max_pixels': 25},
    }
    dataset, beam = geometry_from_execution(MissionPlanner(project), execution, geometry=geometry)
    assert dataset.records and beam.metrics
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(project.to_dict(), ensure_ascii=False, indent=2))
    print(beam.metrics)
