"""Общие операции реестра ограничений всех сценариев; только метаданные."""

from msb_arch import Super

from mission_planner.domain.constraint_coverage import coverage_report


class ConstraintCoverage(Super):
    """Отчёт о полноте без изменения проекта и без численных расчётов."""

    OPERATION = "constraint_coverage"

    def _constraint_coverage_missionproject(self, obj, attributes):
        """Контекст и страница задаются явно; старые results не пересчитываются."""
        return coverage_report(obj, object_name=attributes.get("object_name"),
                               offset=attributes.get("offset", 0), page_size=attributes.get("page_size", 100))
