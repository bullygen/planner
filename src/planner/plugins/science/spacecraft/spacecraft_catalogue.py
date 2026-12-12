"""Spacecraft §§2, 3, 31: воспроизводимый каталог как общий DataProduct.

Формат описывает синтетические источники, не планирует год и не назначает
физические параметры прибора. Экспозиции точек обзора задаются отдельным контрактом.
"""

from copy import deepcopy
from typing import ClassVar

from planner.domain import DataProduct, ExperimentIntent
from planner.errors import PlannerError
from planner.ports.operation import object_schema
from planner.ports.tasks import ScenarioTask
from planner.plugins.science.spacecraft.catalogue_inputs import (
    FORMAT, catalogue_rows as catalogue_rows, generate_science_catalogue, goals_from_catalogue,
    project_catalogue, require_catalogue, schema as schema,
)


class GenerateScienceCatalogue(ScenarioTask):
    """Создать воспроизводимый синтетический каталог Single Dish."""

    TASK = 'generate_science_catalogue'
    PARAMETERS_SCHEMA = object_schema({'name': {'type': 'string'}, 'count': {'type': 'integer'}, 'seed': {'type': 'integer'},
        'exclusion_radius_deg': {'type': 'number'}, 'too_fraction': {'type': 'number'}, 'time_quantum_s': {'type': 'number'},
        'calibration_catalogue_ref': {'type': ['string', 'null']}, 'modes': {'type': 'array'},
        'duration_ranges_s': {'type': 'object'}}, required=('count',), error_code='0197_CATALOGUE_CONFIG')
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
    PARAMETERS_SCHEMA = object_schema(error_code='0197_CATALOGUE_CONFIG')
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
        'optional': {'type': 'boolean'}}, required=('template_name', 'contracts', 'orientation'), error_code='0197_CATALOGUE_CONFIG')
    RESULT_TYPES = (ExperimentIntent,)
    INPUT_FORMATS: ClassVar = {'dataproduct': (FORMAT,)}

    def run_dataproduct(self, obj, attributes):
        """Копируются настройки сценария шаблона; его цели/блоки/решения не переносятся.

        contracts и orientation задаются инженером. Выбор source_ids не меняет
        каталог и его экспозиции; для обзоров применяется отдельная фабрика.
        Сохранение использует общий run_task, вычислительные движки не вызываются.
        """
        allowed = {'template_name', 'source_ids', 'contracts', 'orientation', 'optional'}
        if (set(attributes) - allowed or not isinstance(attributes.get('template_name'), str)
                or not attributes['template_name'] or not isinstance(attributes.get('contracts'), dict)
                or not isinstance(attributes.get('orientation'), dict)
                or type(attributes.get('optional', True)) is not bool):
            raise PlannerError('CATALOGUE_CONFIG', 'Нужны template_name, contracts, orientation; optional — boolean')
        template = self.planner.project.get_item(attributes['template_name'])
        if not isinstance(template, ExperimentIntent) or template.scenario.scenario != 'spacecraft':
            raise PlannerError('CATALOGUE_CONFIG', 'Шаблон должен быть задачей spacecraft')
        rows, reference = project_catalogue(self.planner.materialize(obj))
        scene = template.scenario.clone()
        scene.config.update(sources=rows, catalogue_ref=reference)
        goals = goals_from_catalogue(rows, scene.horizon_s, contracts=attributes['contracts'],
            orientation=attributes['orientation'], time_quantum_s=scene.time_quantum_s, seed=template.seed,
            optional=attributes.get('optional', True), source_ids=attributes.get('source_ids'))
        return self.keep(ExperimentIntent(name='catalogue-intent', scenario=scene, goals=goals, seed=template.seed))
