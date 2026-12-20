"""Установленные обработчики процедур: JSON проекта выбирает ID, не Python-код."""

from copy import deepcopy
import math

from jsonschema import Draft202012Validator, FormatChecker
from jsonschema.exceptions import SchemaError, ValidationError
from referencing import Registry
from referencing.exceptions import NoSuchResource

from planner.runtime.engines.implementation import implementation_manifest
from planner.domain import ConstraintSpec, ObservationGoal, RoutineDefinition, TimeWindow
from planner.domain.simulation.routines import routine_execution_context, routine_definitions_for, routine_host_profile_hash
from planner.errors import PlannerError
from planner.ports.schema import check_schema
from planner.storage.local_project_store import digest


def _no_resource(uri):
    """Валидация проекта не открывает URL/файлы, даже если схема содержит $ref."""
    raise NoSuchResource(ref=uri)


def validate_parameters(schema, parameters):
    """Draft 2020-12 стандартной библиотекой; внешние ресурсы не извлекаются."""
    if schema.get("$schema") != "https://json-schema.org/draft/2020-12/schema":
        raise PlannerError("ROUTINE_SCHEMA_UNSUPPORTED", "Укажите JSON Schema Draft 2020-12")
    def inspect(value):
        if isinstance(value, dict):
            for key, nested in value.items():
                if key in ("$ref", "$dynamicRef") and (not isinstance(nested, str) or not nested.startswith("#")):
                    raise PlannerError("ROUTINE_SCHEMA_EXTERNAL_REF", "Ссылки схемы должны быть локальными: #/$defs/...")
                if key == "format" and nested not in FormatChecker.checkers:
                    raise PlannerError("ROUTINE_SCHEMA_UNSUPPORTED", "Неизвестный format схемы", format=nested)
                inspect(nested)
        elif isinstance(value, list):
            for nested in value:
                inspect(nested)
    inspect(schema)
    def finite(value):
        if isinstance(value, dict):
            return all(isinstance(key, str) and finite(v) for key, v in value.items())
        if isinstance(value, list):
            return all(finite(v) for v in value)
        return (value is None or isinstance(value, (str, bool, int)) or
                isinstance(value, float) and math.isfinite(value))
    if not isinstance(parameters, dict) or not finite(parameters):
        raise PlannerError("ROUTINE_PARAMETERS_INVALID", "Параметры должны быть конечным JSON объектом")
    try:
        check_schema(schema)
        Draft202012Validator(schema, registry=Registry(retrieve=_no_resource), format_checker=FormatChecker()).validate(parameters)
    except (SchemaError, ValidationError) as error:
        raise PlannerError("ROUTINE_PARAMETERS_INVALID", "Параметры или схема процедуры недопустимы",
                           path=list(error.absolute_path), reason=error.message) from error
    except Exception as error:
        raise PlannerError("ROUTINE_SCHEMA_INVALID", "Не удалось разрешить локальную схему процедуры") from error


class RoutineRegistry:
    """Конфигурируемые фабрики целей L2; исполнение остаётся выбранным L3/L4."""

    def __init__(self):
        self.compilers = {}

    def register(self, compiler):
        """Только установленный объект с ID, версией и областью сценариев."""
        if not compiler.ID or not compiler.VERSION or not compiler.SCENARIOS:
            raise PlannerError("ROUTINE_COMPILER_INVALID", "Обработчику нужны ID, VERSION и SCENARIOS")
        if compiler.ID in self.compilers:
            raise PlannerError("ROUTINE_COMPILER_DUPLICATE", "Обработчик процедуры уже установлен", compiler=compiler.ID)
        self.compilers[compiler.ID] = compiler

    def provenance(self):
        """Исходник, helpers и пакеты обработчика входят в паспорт расчёта."""
        return [{"id": key, "version": value.VERSION, "scenarios": list(value.SCENARIOS),
                 "implementation": implementation_manifest(type(value))}
                for key, value in sorted(self.compilers.items())]

    def rebind(self, goal, definition, *, source_scenario, target_scenario, execution_scenario,
               engines, clock_offset_s=0.):
        """Повторная компиляция неизменной процедуры в составном эксперименте.

        Доверенный сценарный код задаёт фактический дочерний контекст L4.
        Установленный compiler обязан поддерживать recompile_bound; JSON
        проекта не может разрешить перенос сам. Исходная привязка сохраняется.
        """
        if not isinstance(goal, ObservationGoal) or not isinstance(definition, RoutineDefinition) or not goal.provenance.get('routine'):
            raise PlannerError('ROUTINE_DEFINITION_INVALID', 'Нужны связанная цель и её RoutineDefinition')
        routine_definitions_for([goal], {definition.name: definition})
        binding = goal.provenance['routine']
        if (binding.get('execution_context') != routine_execution_context(source_scenario)
                or binding.get('host_profile_hash', routine_host_profile_hash(source_scenario)) != routine_host_profile_hash(source_scenario)
                or 'clock_origin_s' in binding and binding['clock_origin_s'] != goal.parameters.get('routine_clock_origin_s', 0.)):
            raise PlannerError('ROUTINE_RECOMPILE_REQUIRED', 'Исходный исполнитель процедуры изменён')
        compiler = self.compilers.get(definition.compiler_id)
        if compiler is None or not callable(getattr(compiler, 'recompile_bound', None)):
            raise PlannerError('ROUTINE_TRANSFER_UNSUPPORTED', 'Установленный компилятор не поддерживает перенос связанной процедуры')
        if (execution_scenario.scenario not in definition.scenarios or execution_scenario.scenario not in compiler.SCENARIOS
                or execution_scenario.profile.twin != target_scenario.profile.twin):
            raise PlannerError('ROUTINE_SCENARIO_MISMATCH', 'Дочерний контекст должен поддерживать определение и фактический twin')
        if type(clock_offset_s) not in (int, float) or not math.isfinite(clock_offset_s):
            raise PlannerError('ROUTINE_CLOCK_INVALID', 'Сдвиг начала отсчёта должен быть конечным числом секунд')
        compiled = compiler.recompile_bound(definition, goal.clone(), execution_scenario, engines=engines)
        fields = ('name', 'target_id', 'kind', 'duration_s', 'resources', 'parameters', 'windows', 'priority', 'optional')
        before = goal.to_dict()
        if not isinstance(compiled, ObservationGoal) or any(compiled.to_dict()[field] != before[field] for field in fields):
            raise PlannerError('ROUTINE_TRANSFER_CHANGED', 'Перекомпиляция изменила исполняемый контракт процедуры')
        result = goal.clone()
        origin = result.parameters.get('routine_clock_origin_s', 0.)
        if type(origin) not in (int, float) or not math.isfinite(origin) or not math.isfinite(origin + clock_offset_s):
            raise PlannerError('ROUTINE_CLOCK_INVALID', 'Некорректное начало отсчёта процедуры')
        if clock_offset_s or 'routine_clock_origin_s' in result.parameters:
            result.parameters['routine_clock_origin_s'] = origin + clock_offset_s
        result.provenance['routine'] = {**deepcopy(binding),
            'compiler_version': compiler.VERSION, 'implementation': implementation_manifest(type(compiler)),
            'execution_context': routine_execution_context(target_scenario),
            'compiled_execution_context': routine_execution_context(execution_scenario),
            'host_profile_hash': routine_host_profile_hash(target_scenario),
            'clock_origin_s': origin + clock_offset_s, 'source_binding': deepcopy(binding)}
        return result

    def instantiate(self, definition, intent, *, name, target_id, parameters, windows, priority, optional,
                    constraints, engines):
        """Одна семантическая процедура создаёт обычную ObservationGoal без запуска модели."""
        if not isinstance(definition, RoutineDefinition):
            raise PlannerError("ROUTINE_DEFINITION_INVALID", "Нужна сохранённая RoutineDefinition")
        compiler = self.compilers.get(definition.compiler_id)
        if compiler is None:
            raise PlannerError("ROUTINE_COMPILER_UNAVAILABLE", "Обработчик процедуры не установлен", compiler=definition.compiler_id)
        scenario = intent.scenario
        if scenario.scenario not in definition.scenarios or scenario.scenario not in compiler.SCENARIOS:
            raise PlannerError("ROUTINE_SCENARIO_MISMATCH", "Процедура не поддерживает выбранный сценарий")
        if not definition.version or not name or name in {g.name for g in intent.goals.get_items()}:
            raise PlannerError("ROUTINE_ID_INVALID", "Нужны версия процедуры и новое непустое имя цели")
        validate_parameters(definition.parameters_schema, parameters)
        validate_parameters({"$schema": "https://json-schema.org/draft/2020-12/schema", "type": "object"}, definition.effects)
        selected = {}
        for reference in [*definition.preconditions, *definition.abort_conditions]:
            rule = constraints.get(reference)
            if not isinstance(rule, ConstraintSpec):
                raise PlannerError("ROUTINE_CONSTRAINT_MISSING", "Нет условия процедуры", reference=reference)
            if not scenario.sandbox and rule.approval_state != "released":
                raise PlannerError("CONSTRAINT_UNRELEASED", "Production требует утверждённые условия процедуры")
            selected[reference] = rule.clone()
        goal = compiler.compile(definition, deepcopy(parameters), scenario, engines=engines,
            name=name, target_id=target_id, windows=[TimeWindow.from_dict(w) for w in windows],
            priority=priority, optional=optional, constraints=selected)
        if not isinstance(goal, ObservationGoal) or goal.name != name or goal.target_id != target_id:
            raise PlannerError("ROUTINE_COMPILER_RESULT_INVALID", "Обработчик должен вернуть запрошенную ObservationGoal")
        definition_hash = digest(definition.to_dict())
        record = {"definition": definition.name, "definition_hash": definition_hash,
                  "compiler_id": compiler.ID, "compiler_version": compiler.VERSION,
                  "execution_context": routine_execution_context(scenario),
                  "preconditions_hash": digest(goal.parameters.get("routine_preconditions", [])),
                  "abort_conditions_hash": digest(goal.parameters.get("routine_abort_conditions", [])),
                  "implementation": implementation_manifest(type(compiler))}
        goal.provenance = {**goal.provenance, "routine": record}
        result = intent.clone()
        result.name = name + "-intent"
        result.goals.add(goal)
        definitions = deepcopy(result.scenario.config.get("routine_definitions", {}))
        previous = definitions.get(definition.name)
        if previous is not None and digest(previous) != definition_hash:
            raise PlannerError("ROUTINE_VERSION_CONFLICT", "Другая версия процедуры требует нового имени определения")
        definitions[definition.name] = definition.to_dict()
        result.scenario.config = {**result.scenario.config, "routine_definitions": definitions}
        result.scenario.name = "routine-scenario-" + digest(result.scenario.to_dict())[:20]
        result.provenance = {**result.provenance, "parent_intent": intent.name, "routine_instantiation": record}
        return result


def default_routine_registry(plugins=None):
    """Установленные фабрики процедур объявляются расширениями, без знания их физики."""
    from planner.runtime.extensions import installed_plugins
    registry = RoutineRegistry()
    for plugin in installed_plugins() if plugins is None else plugins:
        for compiler in plugin.routine_compilers:
            registry.register(compiler())
    return registry
