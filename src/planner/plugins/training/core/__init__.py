"""Общие train/propose, происхождение файлов и хранение внешних обучаемых моделей."""


def control_progress(planner, **progress):
    """Cooperative cancellation и обновление durable job progress между записями."""
    if planner.control:
        planner.control()
    if planner.progress:
        planner.progress(progress)
