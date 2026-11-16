"""Ссылки параметров целей КА/КРСДБ; остальные модели объявляют свои поля."""

GOAL_REFERENCE_PARAMETERS = {
    # КА содержит и Single Dish, и явно импортированные КРСДБ-сеансы.
    "spacecraft": ("calibration_goal_id", "calibrates_goal_id", "transition_to", "hold_for",
                   "batch_anchor_goal_id", "service_goal_id", "services_goal_id", "stabilization_goal_id", "dump_goal_id"),
    "svlbi": ("transition_to", "hold_for", "batch_anchor_goal_id", "service_goal_id",
              "services_goal_id", "calibration_goal_id", "stabilization_goal_id", "dump_goal_id"),
}
GOAL_REFERENCE_LIST_PARAMETERS = {"spacecraft": ("calibrates_goal_ids",), "svlbi": ("calibrates_goal_ids",)}



def goal_reference_fields(scenario):
    """Явная декларация при создании snapshot, без сценарных ветвлений в domain."""
    return {**{key: "one" for key in GOAL_REFERENCE_PARAMETERS.get(scenario, ())},
            **{key: "many" for key in GOAL_REFERENCE_LIST_PARAMETERS.get(scenario, ())}}
