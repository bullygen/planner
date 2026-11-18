"""Общие данные и результаты предварительного поиска, сохраняемые через MSB."""

from typing import Annotated

from jsonschema import Draft202012Validator
from msb_arch import NonEmpty, NotNone, invariant
from referencing import Registry

from mission_planner.domain.models import ArtifactRef, Entity, ExperimentIntent


class DataProduct(Entity):
    """Версия входных или производных данных с явной схемой и происхождением.

    Предметный смысл format_id и дополнительные физические проверки принадлежат
    производителю и потребителю данных. Схема не загружает код или ссылки из сети.
    """

    format_id: Annotated[str, NotNone(), NonEmpty()]
    """Версионированный идентификатор формата, объявленный модулем модели."""
    data: dict = {}
    """Данные в формате производителя; единицы и обязательные поля задаёт data_schema."""
    data_schema: dict = {}
    """JSON Schema Draft 2020-12; внешние ссылки не разрешаются."""
    artifacts: dict[str, ArtifactRef] = {}
    """Именованные исходные файлы с проверяемыми размером и SHA256."""

    @invariant("Данные должны соответствовать схеме")
    def _data_contract(self):
        """MSB проверяет структуру при создании, восстановлении и изменении."""
        try:
            Draft202012Validator.check_schema(self.data_schema)
            validator = Draft202012Validator(self.data_schema, registry=Registry())
            return validator.is_valid(self.data)
        except Exception:
            # Ошибка схемы/неразрешённая ссылка означает отказ инварианта MSB.
            return False


class CandidateSearchResult(Entity):
    """Кандидаты предварительного поиска; не сертификат выполнения плана."""

    intent: Annotated[ExperimentIntent, NotNone()]
    """Исходная задача, к которой относятся кандидаты."""
    format_id: Annotated[str, NotNone(), NonEmpty()]
    """Формат кандидатов и контекста, объявленный поисковой моделью."""
    artifacts: dict[str, ArtifactRef] = {}
    """Неизменяемые входные файлы поиска."""
    parameters: dict = {}
    """Параметры и границы поиска с явно указанными единицами."""
    context: dict = {}
    """Дополнительные входы модели, необходимые для воспроизведения поиска."""
    candidates: list[dict] = []
    """Варианты, которые потребитель может преобразовать в задачи планирования."""
