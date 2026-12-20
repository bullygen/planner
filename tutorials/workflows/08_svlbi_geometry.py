"""КРСДБ §21: geometry-only из сохранённого TwinRunResult через общие MSB операции.

Укажите папку проекта с одним результатом L3 и выберите источник.
Сетку карты можно заменить в блокноте. ARIADNA читает входы из проекта.
SOAP, GDS и сеть не вызываются.
Размер сохранённого исполнения и выбранной сетки определяет стоимость L4.
"""


def geometry_from_execution(planner, execution, *, geometry):
    """Новый снимок профиля L4 сохраняет исходные действия и телеметрию L3.

    geometry содержит source_id, sample_interval_s, max_samples,
    beam_weighting и beam_grid. Частоты берутся из science.bands сохранённого
    проекта. Начальные данные L3 сохраняются без изменений.
    """
    from copy import deepcopy

    selected = execution.clone()
    selected.schedule.snapshot.profile.observation = "uv_geometry"
    selected.schedule.snapshot.profile.science = "uv_beam"
    selected.schedule.snapshot.config["science"]["geometry"] = deepcopy(geometry)
    dataset = planner.synthesize(selected)
    return dataset, planner.infer(dataset)


if __name__ == '__main__':
    import argparse
    import json
    from pathlib import Path
    from planner.client.study import open_run
    from planner.domain import TwinRunResult

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project', type=Path, required=True, help='Каталог готового опыта в projects, например study/projects/svlbi-image')
    parser.add_argument('--source-id', required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    geometry = {
        'source_id': args.source_id,
        'sample_interval_s': 2.,  # Интервал выборки исполненной траектории, s.
        'max_samples': 1000,     # Вычислительный бюджет, не число требуемых измерений.
        'beam_weighting': 'equal_samples',
        # Шаг направляющих косинусов безразмерен; вблизи центра равен углу rad.
        'beam_grid': {'shape': [5, 5], 'pixel_direction_cosine': 1e-8, 'max_pixels': 25},
    }
    folder = args.project.resolve(strict=True)
    with open_run(folder.name, folder.parent.parent) as planner:
        items = [obj for obj in planner.project.get_items() if isinstance(obj, TwinRunResult)]
        if len(items) != 1:
            parser.error("2680_GEOMETRY_EXECUTION_COUNT: Укажите проект с одним исполнением L3")
        dataset, beam = geometry_from_execution(planner, planner.materialize(items[0]), geometry=geometry)
        assert dataset.records and beam.metrics
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps({'geometry': dataset.to_dict(), 'beam': beam.to_dict()}, ensure_ascii=False))
        print(beam.metrics)
