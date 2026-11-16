"""Spacecraft §§2, 3, 31: воспроизводимый каталог как общий DataProduct.

Формат описывает синтетические источники, не планирует год и не назначает
физические параметры прибора. Экспозиции точек обзора задаются отдельным контрактом.
"""

import math
from copy import deepcopy
from typing import ClassVar

import numpy as np
from jsonschema import Draft202012Validator

from mission_planner.domain import DataProduct, ExperimentIntent
from mission_planner.errors import PlannerError
from mission_planner.ports.operation import object_schema
from mission_planner.ports.tasks import ScenarioTask

FORMAT = 'spacecraft-synthetic-catalogue-1.0'


def schema(*, stored=False):
    """Структура экспортируемого документа; физические проверки независимы от неё."""
    number = {'type': 'number'}
    source = {'type': 'object', 'required': ['id', 'ra_rad', 'dec_rad', 'frame', 'program',
        'required_exposure_s', 'priority', 'is_too', 'scientific_value', 'urgency', 'enabled', 'provenance', 'duration_range_s'],
        'properties': {'id': {'type': 'string', 'minLength': 1}, 'ra_rad': number, 'dec_rad': number,
            'frame': {'const': 'ICRF'}, 'program': {'type': 'string', 'minLength': 1},
            'required_exposure_s': {'type': ['number', 'null']}, 'priority': number, 'is_too': {'type': 'boolean'},
            'scientific_value': number, 'urgency': number, 'enabled': {'type': 'boolean'},
            'provenance': {'type': 'object'}, 'duration_range_s': {'type': ['array', 'null']}},
        'additionalProperties': False}
    result = {'type': 'object', 'required': ['schema_version', 'seed', 'configuration', 'sources', 'survey_blocks', 'calibration_catalogue_ref'],
        'properties': {'schema_version': {'const': FORMAT}, 'seed': {'type': 'integer'},
            'configuration': {'type': 'object', 'required': ['schema_version', 'seed', 'n_sources', 'ecliptic_pole_exclusion_deg', 'too_fraction', 'time_quantum_s'],
                'properties': {'schema_version': {'const': 'spacecraft-catalogue-1.0'}, 'seed': {'type': 'integer'},
                    'n_sources': {'type': 'integer', 'minimum': 1}, 'ecliptic_pole_exclusion_deg': number,
                    'too_fraction': number, 'time_quantum_s': number, 'modes': {'type': ['array', 'null']}, 'duration_ranges_s': {'type': ['object', 'null']}}, 'additionalProperties': False},
            'sources': {'type': 'array', 'items': source}, 'survey_blocks': {'type': 'array', 'items': {'type': 'object'}},
            'calibration_catalogue_ref': {'type': ['string', 'null']}}, 'additionalProperties': False}
    if stored:
        result['required'].append('content_fields')
        result['properties'].update(content_fields={'const': ['sources', 'survey_blocks']}, payload_refs={'type': 'object'})
    return result


def require_catalogue(product):
    """Проверять штатный формат заново, даже если пользователь изменил data_schema."""
    if not isinstance(product, DataProduct) or product.format_id != FORMAT:
        raise PlannerError('DATA_FORMAT_MISMATCH', 'Нужен синтетический каталог Single Dish', expected=FORMAT)
    data = product.data
    valid = Draft202012Validator(schema(stored=True)).is_valid(data)
    if valid:
        configuration, rows = data['configuration'], data['sources']
        quantum = configuration['time_quantum_s']
        valid = (math.isfinite(quantum) and quantum > 0 and data['seed'] == configuration['seed']
                 and configuration['n_sources'] == len(rows) and len({row['id'] for row in rows}) == len(rows)
                 and 0 <= configuration['ecliptic_pole_exclusion_deg'] < 90 and 0 <= configuration['too_fraction'] <= 1
                 and sum(row['is_too'] for row in rows) >= math.ceil(configuration['too_fraction'] * len(rows)))
        for row in rows:
            duration = row['required_exposure_s']
            valid = valid and (0 <= row['ra_rad'] < 2 * math.pi and -math.pi/2 <= row['dec_rad'] <= math.pi/2
                and all(0 <= row[key] < math.inf for key in ('priority', 'scientific_value', 'urgency')))
            if duration is not None:
                valid = valid and math.isfinite(duration) and duration > 0
                if valid:
                    valid = math.isclose(duration / quantum, round(duration / quantum), abs_tol=1e-8, rel_tol=0)
    if not valid:
        raise PlannerError('DATA_CONTENT_INVALID', 'Нарушен контракт каталога Single Dish', format_id=FORMAT)
    return product


def generate_science_catalogue(*, count, name='science-catalogue', seed=42,
                               exclusion_radius_deg=0., too_fraction=0., time_quantum_s=1., modes=None, duration_ranges_s=None,
                               calibration_catalogue_ref=None):
    """Собрать документ §31; параметры §2 и длительности сохраняются вместе с ним."""
    from mission_planner.plugins.science.spacecraft.catalogue_inputs import generate_catalogue
    if (type(seed) is not int or seed < 0 or isinstance(time_quantum_s, bool)
            or not isinstance(time_quantum_s, (int, float)) or not 0 < time_quantum_s < math.inf):
        raise PlannerError('CATALOGUE_CONFIG', 'Нужны целый неотрицательный seed и положительный шаг времени')
    if calibration_catalogue_ref is not None and (not isinstance(calibration_catalogue_ref, str) or not calibration_catalogue_ref):
        raise PlannerError('CATALOGUE_CONFIG', 'Ссылка каталога — непустое имя объекта либо null')
    rows = generate_catalogue(count=count, seed=seed, exclusion_radius_deg=exclusion_radius_deg, too_fraction=too_fraction, modes=modes, duration_ranges_s=duration_ranges_s)
    # Отдельный воспроизводимый поток для длительностей, без связи с порядком целей L2.
    rng = np.random.default_rng(np.random.SeedSequence(seed).spawn(1)[0])
    sources = []
    for row in rows:
        row = deepcopy(row)
        duration_range = row['duration_range_s']
        duration = None
        if duration_range is not None:
            low, high = math.ceil(duration_range[0]/time_quantum_s), math.floor(duration_range[1]/time_quantum_s)
            if low > high:
                raise PlannerError('CATALOGUE_CONFIG', 'Диапазон экспозиции не содержит точек заданной сетки')
            duration = float(rng.integers(low, high+1) * time_quantum_s)
        row.update(id=row.pop('source_id'), program=row.pop('mode'), is_too=row.pop('low_priority_too'), required_exposure_s=duration)
        sources.append(row)
    configuration = {'schema_version': 'spacecraft-catalogue-1.0', 'seed': seed, 'n_sources': count,
        'ecliptic_pole_exclusion_deg': exclusion_radius_deg, 'too_fraction': too_fraction, 'time_quantum_s': time_quantum_s, 'modes': modes, 'duration_ranges_s': duration_ranges_s}
    data = {'schema_version': FORMAT, 'seed': seed, 'configuration': configuration,
        'sources': sources, 'survey_blocks': [], 'calibration_catalogue_ref': calibration_catalogue_ref,
        'content_fields': ['sources', 'survey_blocks']}
    return require_catalogue(DataProduct(name=name, format_id=FORMAT, data=data, data_schema=schema(stored=True),
        provenance={'synthetic': True, 'generator': 'spacecraft-single-dish', 'seed': seed}))


def catalogue_rows(product):
    """Перевести сохранённые записи в существующий контракт фабрики ObservationGoal."""
    from mission_planner.plugins.science.spacecraft.spacecraft_catalogue_identity import KEY, catalogue_identity, row_identity
    rows = deepcopy(require_catalogue(product).data['sources'])
    identity = catalogue_identity(product)
    for row in rows:
        row.update(source_id=row.pop('id'), mode=row.pop('program'), low_priority_too=row.pop('is_too'))
        row['provenance'][KEY] = dict(identity, source_id=row['source_id'], source_sha256=row_identity(row))
    return rows


class GenerateScienceCatalogue(ScenarioTask):
    """Создать воспроизводимый синтетический каталог Single Dish."""

    TASK = 'generate_science_catalogue'
    PARAMETERS_SCHEMA = object_schema({'name': {'type': 'string'}, 'count': {'type': 'integer'}, 'seed': {'type': 'integer'},
        'exclusion_radius_deg': {'type': 'number'}, 'too_fraction': {'type': 'number'}, 'time_quantum_s': {'type': 'number'},
        'calibration_catalogue_ref': {'type': ['string', 'null']}, 'modes': {'type': 'array'},
        'duration_ranges_s': {'type': 'object'}}, required=('count',), error_code='CATALOGUE_CONFIG')
    RESULT_TYPES = (DataProduct,)
    RESULT_FORMATS = (FORMAT,)

    def run_experimentintent(self, obj, attributes):
        """Используется seed задачи; ресурсные модели и планировщик не запускаются."""
        if obj.scenario.scenario != 'spacecraft':
            raise PlannerError('SCENARIO_UNSUPPORTED', 'Каталог относится к программе spacecraft')
        return self.keep(generate_science_catalogue(**({'seed': obj.seed} | attributes)))


class ExportScienceCatalogue(ScenarioTask):
    """Скачать сохранённый документ каталога Single Dish."""

    TASK = 'export_science_catalogue'
    PARAMETERS_SCHEMA = object_schema(error_code='CATALOGUE_CONFIG')
    RESULT_TYPES = (dict,)
    READ_ONLY = True
    INPUT_FORMATS: ClassVar = {'dataproduct': (FORMAT,)}

    def run_dataproduct(self, obj, attributes):
        """Экспорт §31 не создаёт новые источники и не рассчитывает миссию."""
        if attributes:
            raise PlannerError('CATALOGUE_CONFIG', 'Экспорт не принимает параметры генерации')
        document = deepcopy(require_catalogue(self.planner.materialize(obj)).data)
        document.pop('content_fields')
        document.pop('payload_refs', None)
        return document


class CreateCatalogueIntent(ScenarioTask):
    """Создать новую задачу Single Dish по сохранённому каталогу и конфигурации КА."""

    TASK = 'create_catalogue_intent'
    PARAMETERS_SCHEMA = object_schema({'template_name': {'type': 'string', 'minLength': 1},
        'source_ids': {'type': ['array', 'null']}, 'contracts': {'type': 'object'}, 'orientation': {'type': 'object'},
        'optional': {'type': 'boolean'}}, required=('template_name', 'contracts', 'orientation'), error_code='CATALOGUE_CONFIG')
    RESULT_TYPES = (ExperimentIntent,)
    INPUT_FORMATS: ClassVar = {'dataproduct': (FORMAT,)}

    def run_dataproduct(self, obj, attributes):
        """Копируются настройки сценария шаблона; его цели/блоки/решения не переносятся.

        contracts и orientation задаются инженером. Выбор source_ids не меняет
        каталог и его экспозиции; для обзоров применяется отдельная фабрика.
        Сохранение использует общий run_task, вычислительные движки не вызываются.
        """
        from mission_planner.domain import ExperimentIntent
        from mission_planner.plugins.science.spacecraft.catalogue_inputs import goals_from_catalogue
        from mission_planner.plugins.science.spacecraft.spacecraft_catalogue_identity import catalogue_identity
        allowed = {'template_name', 'source_ids', 'contracts', 'orientation', 'optional'}
        if (set(attributes) - allowed or not isinstance(attributes.get('template_name'), str)
                or not attributes['template_name'] or not isinstance(attributes.get('contracts'), dict)
                or not isinstance(attributes.get('orientation'), dict)
                or type(attributes.get('optional', True)) is not bool):
            raise PlannerError('CATALOGUE_CONFIG', 'Нужны template_name, contracts, orientation; optional — boolean')
        template = self.planner.project.get_item(attributes['template_name'])
        if not isinstance(template, ExperimentIntent) or template.scenario.scenario != 'spacecraft':
            raise PlannerError('CATALOGUE_CONFIG', 'Шаблон должен быть задачей spacecraft')
        product = require_catalogue(self.planner.materialize(obj))
        scene = template.scenario.clone()
        scene.config['sources'] = catalogue_rows(product)
        scene.config['catalogue_ref'] = catalogue_identity(product)['reference']
        goals = goals_from_catalogue(product, scene.horizon_s, contracts=attributes['contracts'],
            orientation=attributes['orientation'], time_quantum_s=scene.time_quantum_s, seed=template.seed,
            optional=attributes.get('optional', True), source_ids=attributes.get('source_ids'))
        return self.keep(ExperimentIntent(name='catalogue-intent', scenario=scene, goals=goals, seed=template.seed))
