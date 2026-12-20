"""Spacecraft §§31–32: версия каталога в происхождении целей и экспорте плана.

Это сведения о входных данных, а не научная метрика. SHA256 не зависит от
имени MSB объекта и размещения payload. Проверка отчёта не читает каталоги
из сети или CAS: сверяются сохранённые проекции строк в снимке расписания.
"""

from copy import deepcopy

from planner.domain.content import content_identity
from planner.errors import PlannerError
from planner.storage.local_project_store import digest

KEY = 'science_catalogue'
SCHEMA = 'spacecraft-catalogue-binding-1.0'


def catalogue_identity(product):
    """Адрес содержимого проверенного DataProduct, одинаковый до и после CAS."""
    data = product.to_dict()
    data.pop('name', None)
    try:
        sha256 = digest(content_identity(data))
    except (TypeError, ValueError) as error:
        raise PlannerError('DATA_CONTENT_INVALID', 'Каталог должен иметь конечное JSON содержимое') from error
    return {'schema': SCHEMA, 'reference': 'sha256:' + sha256,
            'content_sha256': sha256, 'format_id': product.format_id,
            'object_name': product.name}


def row_identity(row):
    """Hash исходной строки, без добавленной ею же ссылки на полный каталог."""
    value = deepcopy(row)
    provenance = value.get('provenance')
    if isinstance(provenance, dict):
        provenance.pop(KEY, None)
    try:
        return digest(value)
    except (TypeError, ValueError) as error:
        raise PlannerError('DATA_CONTENT_INVALID', 'Строка каталога должна иметь конечное JSON содержимое') from error


def goal_catalogue_provenance(source):
    """Перенести принадлежность строки каталогу в общий provenance ObservationGoal."""
    binding = source.get('provenance', {}).get(KEY)
    return {KEY: deepcopy(binding)} if binding is not None else {}
