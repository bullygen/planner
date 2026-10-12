"""L4 КРСДБ: изображения, диаграмма и uv-покрытие из сохранённых visibility results."""

import numpy as np
from mission_planner.app.extensions import PlotView
from mission_planner.errors import PlannerError


def draw_visibility(figure, axis, entity, kind, field):
    """Показать сохранённые visibility-продукты без нового L4."""
    science = getattr(entity, "science", entity)
    inference = getattr(science, "inference", {})
    if kind == "uv":
        coordinates = np.asarray(inference.get("uv_lambda", getattr(entity, "arrays", {}).get("uvw_lambda", [])))
        if coordinates.size == 0:
            raise PlannerError("PLOT_EMPTY", "Нет исполненных uv измерений")
        label = 'Геометрические samples' if getattr(science, 'fidelity', None) == 'geometry_only' else 'Измеренные'
        axis.scatter(coordinates[:, 0], coordinates[:, 1], s=9, color="#157a87", label=label)
        axis.scatter(-coordinates[:, 0], -coordinates[:, 1], s=9, color="#d59b38", alpha=.5, label="Сопряжённые")
        axis.set(xlabel="u, длины волн", ylabel="v, длины волн", title="Покрытие пространственных частот", aspect="equal")
        axis.legend()
    else:
        key = "dirty_beam" if kind == "beam" else "reconstructed_image"
        if key not in inference:
            raise PlannerError("PLOT_EMPTY", "Результат не содержит изображения")
        axis.grid(False)
        artist = axis.imshow(inference[key], origin="lower", cmap="magma")
        figure.colorbar(artist, ax=axis, label="Относительный отклик" if kind == "beam" else "Поток, Jy/pixel")
        axis.set(title="Грязная диаграмма" if kind == "beam" else "Восстановленное изображение", xlabel="Пиксель l", ylabel="Пиксель m")


def provide_visibility_plot(entity, kind):
    """Выбрать владельца явно объявленного научного формата."""
    subject = getattr(entity, "science", None) or entity
    fidelity = getattr(subject, 'fidelity', None)
    if kind not in ("image", "beam", "uv") or fidelity not in ('visibility_and_image', 'geometry_only'):
        return None
    if fidelity == 'geometry_only' and kind == 'image':
        return None
    return PlotView(draw=draw_visibility, subject=lambda item, kind: getattr(item, "science", None) or item)
