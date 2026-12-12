"""L2 всех сценариев: hard предусловие относится к началу размещения, не ко всем слотам."""

import gds

from planner.domain.simulation.routines import routine_allowed


def duration_guard(provider, goals, scenario, *, origin_s=0.):
    """Проверить фактическую длительность provider без изменения модели динамики.

Нулевая suitability запрещает любой занятый слот в GDS, поэтому она не может
кодировать произвольный предикат начала. DurationProvider проверяет каждое
размещение целиком и сохраняет исходные end_state/certificate при успехе.
"""
    def guarded(request):
        result = provider(request)
        if result.status == gds.DurationStatus.FEASIBLE and not routine_allowed(
                goals[request.after], origin_s + request.start_seconds,
                duration_s=result.seconds, sandbox=scenario.sandbox):
            # Provider может переиспользовать собственный cached result. Не
            # портим его отказом конкретного размещения/предусловия.
            rejected = gds.DurationResult()
            rejected.status = gds.DurationStatus.INFEASIBLE
            rejected.diagnostic = "1087_ROUTINE_PRECONDITION"
            return rejected
        return result
    return guarded


def nominal_duration(request):
    """Только структурный teacher: запрошенная длительность без физического подтверждения."""
    result = gds.DurationResult()
    result.seconds, result.status = request.nominal_seconds, gds.DurationStatus.FEASIBLE
    return result
