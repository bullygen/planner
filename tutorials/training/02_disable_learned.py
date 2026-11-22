"""Training §48: сменить L1/L2 в копии задачи, не изменяя физические входы.

Функция сохраняет версию без запуска физических расчётов. У встроенных доменов
классические движки — gds/nsga. Другой прибор передаёт ID своих движков.
None оставляет выбранный уровень без изменений. Уже запущенное задание
продолжает использовать старый snapshot; новый профиль применяется к новым.
"""


def use_classical_engines(planner, intent, *, name, scheduler='gds', outer='nsga'):
    """Сохранить новую версию ExperimentIntent через общий configure MSB.

    Параметры learned и записи реестра остаются доступны для воспроизведения
    прежних расчётов. Эта функция не меняет статус модели и не запускает L1–L4.
    """
    entity = intent.to_dict()
    entity['name'] = name
    for level, engine_id in (('scheduler', scheduler), ('outer', outer)):
        if engine_id is not None:
            entity['scenario']['profile'][level] = engine_id
    return planner.configure(planner.project, entity=entity)


def main():
    """Проверить смену профиля на отдельной версии постановки."""
    from planner import MissionPlanner
    from planner.domain import EngineProfile, ExperimentIntent, Goals, MissionProject, ScenarioSnapshot

    # Смена алгоритма не требует готовой программы наблюдений. Пустую задачу
    # можно заполнить после выбора движка; обучение и расчёт здесь не запускаются.
    project = MissionProject(name='engine-selection')
    intent = ExperimentIntent(name='input', goals=Goals(name='user-goals'), scenario=ScenarioSnapshot(
        name='world', scenario='antennaarray', epoch_utc='2026-10-09T00:00:00Z',
        horizon_s=60., time_quantum_s=1., profile=EngineProfile(name='selection', scheduler='learned', outer='learned'),
    ))
    project.add_item(intent)
    with MissionPlanner(project) as planner:
        selected = use_classical_engines(planner, intent, name='classical')
    assert selected.scenario.profile.scheduler == 'gds'
    assert intent.scenario.profile.scheduler == 'learned'
    print(selected.name, selected.scenario.profile.to_dict())


if __name__ == '__main__':
    main()
