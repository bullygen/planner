"""Training §48: сменить L1/L2 в копии задачи, не изменяя физические входы.

Файл определяет функцию; сам расчётов не запускает. У штатных сценариев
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
