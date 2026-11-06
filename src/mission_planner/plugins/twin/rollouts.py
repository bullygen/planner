"""L3/L4: необязательная запись отдельного исполнения любого прибора.

Оценка задаёт контекст (выборка, reference, recovery), recorder отвечает только
за хранение. При отсутствии recorder сохраняется обычный вызов движков.
"""

from contextlib import contextmanager, nullcontext


class DirectRollout:
    """Обычный путь оценок вне сохраняемой учебной стадии."""

    reference = None

    def call(self, engine, method, *args, **kwargs):
        if method in {'generate', 'infer'}:
            from mission_planner.app.science import run_science
            return run_science(engine, method, *args, **kwargs)
        return getattr(engine, method)(*args, **kwargs)


@contextmanager
def rollout_scope(recorder, schedule, seed, context, *, evidence, key='rollout_ref'):
    """Ссылка доступна и при исключении, после сохранения незавершённого вызова."""
    scope = recorder.open(schedule, seed, context) if recorder is not None else nullcontext(DirectRollout())
    run = None
    try:
        with scope as run:
            yield run
    finally:
        if run is not None and run.reference is not None:
            evidence[key] = run.reference
