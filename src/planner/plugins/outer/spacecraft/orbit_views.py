"""КРСДБ: декларация таблицы геометрических кандидатов для общего интерфейса."""

CANDIDATE_VIEW = {
    "title": "Орбитальные окна",
    "instruction": "Выберите окно, затем создайте для него задачу.",
    "columns": [{"label": "Индекс", "path": "candidate_index"},
                {"label": "Начало UTC", "path": "epoch_utc"},
                {"label": "Средняя проекция, м", "path": "mean_projected_baseline_m"}],
    "selection": {"task": "materialize_orbit_window", "attributes": {
        "candidate_index": {"row": "candidate_index"},
        "soap_step_s": {"object": "intent.scenario.config.soap_payload.simulation.step"}}},
}
