"""Сохраняемый обмен геоцентрическими траекториями между физическими модулями."""

from mission_planner.domain import DataProduct
from mission_planner.errors import PlannerError
from mission_planner.physics.spacecraft.trajectory import SampledTrajectory

TRAJECTORY_FORMAT = "geometric-trajectory-1.0"


def trajectory_product(name, trajectory):
    """Сохранить числовые отсчёты; источник орбиты не навязывается её потребителю."""
    if not isinstance(trajectory, SampledTrajectory):
        raise PlannerError("TRAJECTORY_INVALID", "Нужна проверенная таблица траектории")
    return DataProduct(
        name=name,
        format_id=TRAJECTORY_FORMAT,
        data={**trajectory.to_dict(), "content_fields": ["offsets_s", "positions_m", "velocities_m_s"]},
        provenance={"trajectory_hash": trajectory.identity},
    )


def read_trajectory(product):
    """Проверить формат, единицы соглашения и неизменность сохранённой таблицы."""
    if not isinstance(product, DataProduct) or product.format_id != TRAJECTORY_FORMAT:
        raise PlannerError("TRAJECTORY_INVALID", "Нужны данные геометрической траектории")
    data = dict(product.data)
    data.pop("content_fields", None)
    try:
        value = SampledTrajectory(**data)
    except TypeError as error:
        raise PlannerError("TRAJECTORY_INVALID", "Неверные поля траектории") from error
    if product.provenance.get("trajectory_hash") != value.identity:
        raise PlannerError("TRAJECTORY_CHANGED", "Траектория изменена после сохранения")
    return value


def input_trajectory(value):
    """Числовой Python-объект либо материализованный DataProduct общего формата."""
    return value if isinstance(value, SampledTrajectory) else read_trajectory(value)
