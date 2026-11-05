"""Антенная L4: операционная оценка памяти до создания плотной covariance.

Оценка не является физической моделью и не меняет Fisher/шумы. Она учитывает
число элементов, float64 и Python float/list representations. Kernel cgroup
ограничивает фактическую память, включая сторонние библиотеки и сериализацию.
"""

import struct
import sys

from mission_planner.errors import PlannerError
from mission_planner.ports.runtime_budget import memory_budget_bytes


def require_eop_memory(baseline_count, station_counts, parameter_count, settings):
    """Отказать до геометрии/массивов; большие задачи требуют явного бюджета сервера."""
    job_limit = memory_budget_bytes()
    limit = settings.get("memory_budget_bytes", job_limit or 512 * 1024**2)
    retain = settings.get("retain_noise_components", False)
    if type(limit) is not int or limit <= 0 or type(retain) is not bool:
        raise PlannerError("SCIENCE_MEMORY_CONFIG", "memory_budget_bytes — положительное целое; retain_noise_components — bool")
    if job_limit is not None:
        limit = min(limit, job_limit)
    count, largest = baseline_count, max(station_counts, default=0)
    # Резерв на C/валидацию/factor/eigenvectors и временные station blocks.
    # Это планировочная оценка, не обещание точного пика LAPACK/allocator.
    dense = 8 * (12 * count**2 + 8 * largest**2 + 6 * count * parameter_count + 4 * parameter_count**2)
    elements = count**2 + (2 * sum(n**2 for n in station_counts) if retain else 2 * sum(station_counts))
    payload = (sys.getsizeof(0.) + struct.calcsize('P')) * elements
    estimate = dense + 2 * payload  # исходный payload + сериализуемая копия
    if estimate > limit:
        raise PlannerError("SCIENCE_MEMORY_BUDGET", "Оценка памяти L4 превышает бюджет; расчёт не начат",
            baseline_count=count, estimated_bytes=estimate, memory_budget_bytes=limit,
            retain_noise_components=retain)
    return {"estimated_bytes": estimate, "memory_budget_bytes": limit,
            "baseline_count": count, "retain_noise_components": retain,
            "accounting": "dense-workspace-reserve-and-python-payload-estimate; not-measured-peak"}
