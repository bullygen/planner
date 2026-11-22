"""Measurements from an explicitly named instrument over saved L3 execution.

The installed observation engine owns the measurement physics and data schema.
This task selects its immutable inputs and records their provenance through MSB.
It neither simulates the carrier again nor invents an instrument's sensitivity.
"""

from copy import deepcopy

from planner.domain import SyntheticDataset
from planner.domain.plans import schedule_hash
from planner.errors import PlannerError
from planner.plugins.science_channels import execution_view
from planner.ports.operation import object_schema
from planner.ports.tasks import ScenarioTask
from planner.runtime.science import run_science, science_contract
from planner.storage.local_project_store import digest, json_bytes


def validate_measurement_model(value):
    if (not isinstance(value, dict) or not {'observation', 'parameters'} <= set(value)
            or set(value) - {'observation', 'parameters', 'science', 'science_config'}
            or not isinstance(value['observation'], str) or not value['observation'].strip()
            or not isinstance(value['parameters'], dict)
            or 'science' in value and (not isinstance(value['science'], str) or not value['science'].strip())
            or 'science_config' in value and not isinstance(value['science_config'], dict)):
        raise PlannerError('INSTRUMENT_MODEL_INVALID', 'Задайте установленный observation и явные параметры модели прибора')
    try:
        json_bytes(value)
    except (TypeError, ValueError, OverflowError) as error:
        raise PlannerError('INSTRUMENT_MODEL_INVALID', 'Параметры модели должны быть конечным JSON') from error
    return deepcopy(value)


def measurement_definition(scenario, instrument_id):
    definitions = scenario.config.get('system_instruments', {})
    if not isinstance(definitions, dict) or instrument_id not in definitions:
        raise PlannerError('INSTRUMENT_NOT_FOUND', 'Прибор не объявлен в физическом входе')
    definition = definitions[instrument_id]
    if not isinstance(definition, dict) or definition.get('measurement_model') is None:
        raise PlannerError('INSTRUMENT_MODEL_REQUIRED', 'Для прибора не задана модель измерения')
    return deepcopy(definition), validate_measurement_model(definition['measurement_model'])


def measurement_scene(scene, model):
    result = scene.clone()
    result.profile.observation = model['observation']
    result.profile.science = model.get('science', '')
    result.config.setdefault('module_parameters', {})[model['observation']] = deepcopy(model['parameters'])
    if 'science_config' in model:
        result.config['science'] = deepcopy(model['science_config'])
    return result


def instrument_execution(execution, instrument_id, model):
    for goal in execution.schedule.goals.get_items():
        identities = goal.parameters.get('instrument_ids', [])
        if (not isinstance(identities, list) or any(not isinstance(value, str) or not value for value in identities)
                or len(set(identities)) != len(identities)):
            raise PlannerError('INSTRUMENT_EXECUTION_SCOPE', 'Нужны явные различные идентификаторы приборов в целях')
    ids = [goal.name for goal in execution.schedule.goals.get_items()
           if instrument_id in goal.parameters.get('instrument_ids', [])]
    if not ids:
        raise PlannerError('INSTRUMENT_EXECUTION_SCOPE', 'В программе нет наблюдений выбранного прибора')
    known = {action.name: action for action in execution.schedule.actions}
    seen = set()
    for action in execution.executed_actions:
        original = known.get(action.name)
        if (original is None or action.name in seen
                or any(getattr(action, key) != getattr(original, key)
                       for key in ('goal_id', 'kind', 'target_id', 'resources', 'parameters'))
                or action.start_s < original.start_s or action.get_end_s() > original.get_end_s()):
            raise PlannerError('INSTRUMENT_EXECUTION_MISMATCH', 'Исполнение не соответствует заявленной программе приборов')
        seen.add(action.name)
    result = execution_view(execution, {'channel_id': 'instrument:' + instrument_id,
        'observation': model['observation'], 'science': model.get('science', ''), 'goal_ids': ids})
    result.schedule.scenario = measurement_scene(result.schedule.scenario, model)
    return result


class SynthesizeInstrument(ScenarioTask):
    """Получить измерения выбранного прибора из сохранённого исполнения его носителя."""

    TASK = 'synthesize_instrument'
    PARAMETERS_SCHEMA = object_schema({
        'instrument_id': {'type': 'string', 'minLength': 1, 'title': 'ID прибора в физическом входе'},
        'input_ref': {'type': 'string', 'minLength': 1, 'title': 'Вход модели в общем исполнении',
                      'description': 'Для прямого результата одной модели поле не задаётся.'},
        'seed': {'type': 'integer', 'minimum': 0, 'title': 'Seed реализации измерений'},
    }, required=('instrument_id', 'seed'))
    RESULT_TYPES = (SyntheticDataset,)

    @classmethod
    def validate_for_scenario(cls, registry, scenario, attributes):
        if not {'instrument_id', 'seed'} <= set(attributes) or set(attributes) - {'instrument_id', 'seed', 'input_ref'}:
            raise PlannerError('INSTRUMENT_INPUT_INVALID', 'Нужны instrument_id, seed и необязательный input_ref')
        if (not isinstance(attributes['instrument_id'], str) or not attributes['instrument_id'].strip()
                or type(attributes['seed']) is not int or attributes['seed'] < 0):
            raise PlannerError('INSTRUMENT_INPUT_INVALID', 'Нужны ID прибора и неотрицательный seed')
        if 'input_ref' in attributes:
            if not isinstance(attributes['input_ref'], str) or not attributes['input_ref']:
                raise PlannerError('SYSTEM_SCIENCE_INPUTS', 'Нужен ID подготовленного входа')
            from planner.plugins.experiment.system_runtime import model_programs
            programs = model_programs(scenario)
            if attributes['input_ref'] not in programs:
                raise PlannerError('SYSTEM_SCIENCE_INPUTS', 'Выбранный вход не входит в общее исполнение')
            scenario = programs[attributes['input_ref']][0].scenario
        _, model = measurement_definition(scenario, attributes['instrument_id'])
        selected = measurement_scene(scenario, model)
        observer = registry.resolve('observation', selected)
        if observer.spec.capabilities.get('instrument_selection') is not True:
            raise PlannerError('INSTRUMENT_MODEL_UNSUPPORTED', 'Генератор не объявил поддержку выбора отдельного прибора')
        science_contract(observer)
        if model.get('science'):
            registry.resolve('science', selected)

    @classmethod
    def validate_parameters(cls, obj, attributes, context):
        cls.validate_for_scenario(context.registry, obj.schedule.scenario, attributes)

    def run_twinrunresult(self, obj, attributes):
        original = self.planner.materialize(obj)
        self.validate_for_scenario(self.planner.registry, original.schedule.scenario, attributes)
        execution = original
        if 'input_ref' in attributes:
            from planner.runtime.system_science import iter_system_executions
            _, execution, _ = next(iter_system_executions(self.planner, original, input_refs=[attributes['input_ref']]))
        identity = attributes['instrument_id']
        definition, model = measurement_definition(execution.schedule.scenario, identity)
        view = instrument_execution(execution, identity, model)
        view.provenance['instrument_selection'] = {'instrument_id': identity,
            'carrier_id': definition.get('carrier_id'), 'definition_hash': digest(definition),
            'source_execution_name': original.name, 'input_ref': attributes.get('input_ref')}
        observer = self.planner.registry.resolve('observation', view.schedule.scenario)
        dataset = run_science(observer, 'generate', view, seed=attributes['seed'])
        # A dataset is one instrument's stream. Preserve the provider's records
        # and schema instead of adding undeclared fields to arbitrary records.
        dataset.provenance['instrument_measurement'] = {
            'instrument_id': identity, 'carrier_id': definition.get('carrier_id'),
            'definition': definition, 'definition_hash': digest(definition),
            'input_ref': attributes.get('input_ref'), 'source_execution_name': original.name,
            'source_execution_hash': original.fingerprint(), 'native_execution_hash': execution.fingerprint(),
            'source_schedule_hash': schedule_hash(execution.schedule), 'common_schedule_hash': schedule_hash(original.schedule),
            'analysis_schedule_hash': schedule_hash(view.schedule),
            'observation_implementation': observer.spec.implementation_digest,
            'executed_action_ids': [action.name for action in view.executed_actions],
            'seed': attributes['seed'], 'physical_reexecution': False,
        }
        return self.keep(dataset)
