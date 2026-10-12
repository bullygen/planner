"""Spacecraft §§31–32: версия каталога в происхождении целей и экспорте плана.

Это сведения о входных данных, а не научная метрика. SHA256 не зависит от
имени MSB объекта и размещения payload. Проверка отчёта не читает каталоги
из сети или CAS: сверяются сохранённые проекции строк в снимке расписания.
"""

from copy import deepcopy
import re

from mission_planner.domain.content import content_identity
from mission_planner.errors import PlannerError
from mission_planner.storage.local_project_store import digest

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


def catalogue_report(schedule):
    """Ссылка и проверенное происхождение; старые декларации остаются явными.

    Два разных содержимых с одинаковым именем не объединяются. Непривязанные
    цели и несколько каталогов показываются отдельно, без выбора одного из
    них по эвристике. Проверка выполняется над малыми входными строками плана.
    """
    config = schedule.scenario.config
    declared = config.get('catalogue_ref')
    if declared is not None and (not isinstance(declared, str) or not declared.strip()):
        raise PlannerError('REPORT_VALUE_INVALID', 'catalogue_ref должен быть непустой строкой или null')
    metadata = {'source': 'schedule.scenario.config.catalogue_ref',
                'status': 'declared' if declared is not None else 'reference_not_recorded',
                'inline_sources_path': ['scenario', 'config', 'sources'] if 'sources' in config else None}
    goals = schedule.goals.get_items()
    bound = [goal for goal in goals if KEY in goal.provenance]
    if not bound:
        return declared, metadata
    rows = config.get('sources', [])
    if not isinstance(rows, list) or any(not isinstance(row, dict) or not isinstance(row.get('source_id'), str)
                                         for row in rows):
        raise PlannerError('REPORT_SOURCE_MISMATCH', 'Нет сохранённых строк привязанного каталога')
    by_id = {}
    for row in rows:
        by_id.setdefault(row.get('source_id'), []).append(row)
    versions = {}
    for goal in bound:
        binding = goal.provenance[KEY]
        valid = (isinstance(binding, dict) and binding.get('schema') == SCHEMA
                 and isinstance(binding.get('content_sha256'), str)
                 and re.fullmatch(r'[0-9a-f]{64}', binding['content_sha256'])
                 and binding.get('reference') == 'sha256:' + binding['content_sha256']
                 and isinstance(binding.get('object_name'), str) and binding['object_name']
                 and isinstance(binding.get('format_id'), str) and binding['format_id']
                 and binding.get('source_id') == goal.target_id)
        sources = by_id.get(goal.target_id, [])
        if not valid or len(sources) != 1 or row_identity(sources[0]) != binding.get('source_sha256'):
            raise PlannerError('REPORT_SOURCE_MISMATCH', 'Источник цели не соответствует привязанной версии каталога',
                               goal_id=goal.name, source_id=goal.target_id)
        reference = binding['reference']
        version = versions.setdefault(reference, {'reference': reference,
            'content_sha256': binding['content_sha256'], 'format_id': binding['format_id'],
            'object_names': [], 'source_ids': []})
        if version['format_id'] != binding['format_id']:
            raise PlannerError('REPORT_SOURCE_MISMATCH', 'У одного содержимого указаны разные форматы каталога')
        for key, value in (('object_names', binding['object_name']), ('source_ids', goal.target_id)):
            if value not in version[key]:
                version[key].append(value)
    if declared is not None and declared not in versions and not any(
            declared in version['object_names'] for version in versions.values()):
        raise PlannerError('REPORT_SOURCE_MISMATCH', 'Объявленная ссылка не совпадает с происхождением целей')
    unbound = sorted(goal.name for goal in goals
                     if goal.parameters.get('produces_observations') and KEY not in goal.provenance)
    for version in versions.values():
        version['object_names'].sort()
        version['source_ids'].sort()
    metadata.update(source='schedule.goals[].provenance.science_catalogue',
        status='multiple_catalogues' if len(versions) > 1 else 'partial_binding' if unbound else 'bound',
        versions=[versions[key] for key in sorted(versions)], unbound_goal_ids=unbound,
        declared_reference=declared, source_projection_verified=True)
    return next(iter(versions)) if len(versions) == 1 else None, metadata
