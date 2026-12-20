"""L3/L4: необязательная запись отдельного исполнения любого прибора.

Оценка задаёт контекст (выборка, reference, recovery), recorder отвечает только
за хранение. При отсутствии recorder сохраняется обычный вызов движков.
"""

from contextlib import contextmanager, nullcontext


# An interrupted job or an invalid input record gives no evidence about the instrument.
ROLLOUT_ERRORS = frozenset({
    '0196_CANCELLED', '0210_COMPUTE_BUDGET', '0212_COMPUTE_BUDGET_EXHAUSTED', '0255_DEADLINE_EXCEEDED',
    '0953_PROVENANCE_INPUT_CHANGED', '0373_ENGINE_PROVENANCE_INVALID', '1067_ROLLOUT_CONTRACT_INVALID',
    '0084_ARTIFACT_CHANGED', '0085_ARTIFACT_CORRUPTED',
})


class DirectRollout:
    """Обычный путь оценок вне сохраняемой учебной стадии."""

    reference = None

    def call(self, engine, method, *args, **kwargs):
        if method in {'generate', 'infer'}:
            from planner.runtime.engines.science import run_science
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


def infer_sample(run, engine, data):
    """Keep the curve only when the selected science engine requires it."""
    options = {'retain_curve': False} if getattr(engine.spec, 'capabilities', {}).get('compact_ensemble_inference') else {}
    return run.call(engine, 'infer', data, **options)


@contextmanager
def recovery_observation(schedule, registry, seed, control, recorder, evidence, case):
    """Record simulation and measurement together, including errors in the summary."""
    if control:
        control()
    context = {'phase': 'recovery_nominal', 'changes': []}
    if case is not None:
        context.update(phase='recovery', case=case)
    scene = schedule.snapshot
    with rollout_scope(recorder, schedule, seed, context, evidence=evidence) as run:
        execution = run.call(registry.resolve('twin', scene), 'simulate_nominal', schedule, seed=seed)
        if not execution.success:
            yield execution, None, None
            return
        if control:
            control()
        data = run.call(registry.resolve('observation', scene), 'generate', execution, seed=seed)
        if control:
            control()
        yield execution, data, infer_sample(run, registry.resolve('science', scene), data)
