"""L1 value/ranking для установленных учебных адаптеров поверх исходного pymoo.

Learned head выбирает offspring для дорогого L2–L4. Истинные Pareto objectives,
repair и archive остаются у OuterOptimizer; predictions туда не записываются.
Production требует отдельного L1 benchmark на тех же параметрах поиска.
"""

from planner.ports.schema import finite_number
from planner.runtime.engines.implementation import engine_spec
from planner.errors import PlannerError
from planner.plugins.outer.optimization.nsga import OuterOptimizer, validate_budgets
from planner.plugins.training.graph_transformer.environment.runtime import LEARNED_FILES, supported_scenarios


def outer_search_contract(configuration, variables, arguments):
    """Параметры алгоритма, для которых отдельно доказан production допуск."""
    return {"configuration": {key: value for key, value in configuration.items() if key != "model_entry"},
            "decision_kinds": sorted({item["kind"] for item in variables}),
            "mode": arguments.get("mode", "pareto"), "generations": arguments.get("generations", 10),
            "population": arguments.get("population", 24)}


def validate_learned_configuration(configuration, *, require_screening=False, error_code='0497_INFERENCE_CONFIG_INVALID'):
    """Training §29: бюджет pool и exploration проверяются до загрузки весов.

    Benchmark требует хотя бы часть learned отбора; runtime допускает
    единичный pool и полностью случайный отбор как явно выбранные режимы.
    """
    try:
        if not isinstance(configuration, dict):
            raise ValueError('configuration')
        multiplier = configuration['offspring_multiplier']
        fraction = configuration['exploration_fraction']
        tolerance = configuration.get('ood_range_tolerance', 0.)
        if (type(multiplier) is not int or not (2 if require_screening else 1) <= multiplier <= 32
                or not finite_number(fraction) or not 0 <= fraction <= 1
                or require_screening and fraction == 1
                or not finite_number(tolerance) or tolerance < 0
                or type(configuration.get('use_pareto_archive', False)) is not bool):
            raise ValueError('screening')
    except (KeyError, TypeError, ValueError, OverflowError) as error:
        raise PlannerError(error_code, 'Нужны целый offspring_multiplier, доля exploration в [0,1] '
                           'и конечный неотрицательный ood_range_tolerance; benchmark требует learned отбор') from error


def _decision_issue(variables):
    if any(item['kind'] not in ('preferred_start', 'duration') for item in variables):
        return '0259_DECISION_FEATURE_NOT_SUPPORTED'


def _approval(planner, entry, scenario, configuration, variables, arguments):
    if scenario.sandbox and entry.state != 'PRODUCTION':
        return None
    from planner.plugins.training.graph_transformer.evaluation.approval import objective_definitions, production_approval
    search = outer_search_contract(configuration, variables, arguments)
    return production_approval(planner, entry, 'l1', search, definitions=objective_definitions(scenario))


def _value_bundle(planner, entry, intent, *, bundle=None, external_limits=None, tolerance=0.):
    """Отбор L1. Для внешнего запроса сверяем источники, для локального — область графа."""
    if bundle is None:
        from planner.plugins.training.graph_transformer.inference.engine import _load_bundle
        quotas = {} if external_limits is None else {key: external_limits[key] for key in ('max_parameters', 'max_weight_bytes')}
        bundle, reason = _load_bundle(planner, entry, **quotas)
        if reason:
            return None, reason
    contract = bundle.contract
    if 'simulator_value_training' not in contract['trained_stages']:
        return None, '0567_L1_VALUE_HEAD_NOT_TRAINED'
    specs = intent.scenario.config.get('objectives', [])
    if external_limits is None:
        from planner.plugins.training.graph_transformer.model.graph import build_graph
        graph = build_graph(intent, plugins=planner.registry.application_plugins())
        if bundle.ood(graph, range_tolerance=tolerance)['detected']:
            return None, '0562_L1_INPUT_OOD'
        if any('objective:' + spec['name'] not in contract['regression_heads'] for spec in specs):
            return None, '0564_L1_OBJECTIVE_HEAD_MISSING'
    else:
        from planner.plugins.training.graph_transformer.evaluation.approval import objective_definitions
        definitions = objective_definitions(intent.scenario)
    heads = contract.get('head_label_sources', {})
    for spec in specs:
        head = heads.get('objective:' + spec['name'], {})
        if not head.get('trained'):
            return None, '0565_L1_OBJECTIVE_HEAD_NOT_TRAINED'
        if external_limits is not None and head.get('label_source', {}).get('definition') != definitions[spec['name']]:
            return None, '0566_L1_OBJECTIVE_SOURCE_MISMATCH'
    return bundle, None


class LearnedOuterOptimizer:
    """Sparse graph L1 vector predictions направляют NSGA offspring preselection."""

    IMPLEMENTATION_FILES = {
        **OuterOptimizer.IMPLEMENTATION_FILES, **LEARNED_FILES,
        'search': 'nsga.py', 'selection': 'learned_selection.py',
        'request': '../../training/graph_transformer/inference/outer_request.py',
        'observations': '../../training/graph_transformer/inference/outer_observations.py',
        'request_schema': '../../training/graph_transformer/inference/schemas/outer-planner-inference-1.0.json',
        'response_schema': '../../training/graph_transformer/inference/schemas/outer-planner-inference-response-1.0.json',
    }

    def __init__(self, context):
        from planner.ports.execution.context import engine_context
        self.context = engine_context(context)
        from planner.plugins.outer.optimization.nsga import search_parameters_schema
        self.spec = engine_spec(type(self), "outer", "learned", value_ranking=True, true_pareto_external=True,
                                scenarios=supported_scenarios(self.context), production_benchmark_role="l1", continuous_refinement="baseline",
                                optimizer_modes={'pareto': search_parameters_schema(), 'extrema': search_parameters_schema()})

    def optimize(self, intent, variables, evaluator, directory, *, benchmark=False, bundle=None, **arguments):
        """При неподдерживаемом режиме/контракте полностью вернуться к обычному L1."""
        from planner.domain import ModelRegistryEntry
        validate_budgets(arguments.get('generations', 10), arguments.get('population', 24))
        configuration = intent.scenario.config.get("learned_outer", {})
        baseline = OuterOptimizer(context=self.context)

        def fallback(reason):
            nonlocal bundle
            bundle = None  # Не удерживать собственную ссылку на веса во время baseline.
            result = baseline.optimize(intent, variables, evaluator, directory, **arguments)
            result["learned_fallback"] = reason
            return result

        if arguments.get("mode", "pareto") != "pareto":
            return fallback("0563_L1_MODE_NOT_TRAINED")
        if reason := _decision_issue(variables):
            return fallback(reason)
        if not isinstance(configuration, dict):
            validate_learned_configuration(configuration)
        entry = self.context.project.get_item(configuration.get("model_entry"))
        if not isinstance(entry, ModelRegistryEntry) or entry.state in ("RETIRED", "REJECTED"):
            raise PlannerError("MODEL_ENTRY_REQUIRED", "Нужна активная model registry entry")
        if not benchmark:
            reason = _approval(self.context, entry, intent.scenario, configuration, variables, arguments)
            if reason:
                return fallback(reason)
        validate_learned_configuration(configuration)
        from planner.plugins.outer.optimization.learned_selection import preference_vector
        specs = intent.scenario.config.get("objectives", [])
        preferences = preference_vector(configuration.get('objective_preferences'), specs)
        bundle, reason = _value_bundle(self.context, entry, intent, bundle=bundle,
                                       tolerance=configuration.get('ood_range_tolerance', 0.))
        if reason:
            return fallback(reason)
        selector_contract = {"model_hash": bundle.contract["weights_sha256"], "configuration": configuration,
                             "role": "l1_values", "selection": "predicted_pareto_fronts_and_pymoo_crowding",
                             "predictions_are_physical_labels": False}

        def select(candidates, count, generation, archive=()):
            nonlocal bundle
            from planner.plugins.outer.optimization.learned_selection import screen_candidates
            selected, details = screen_candidates(self.context, bundle, candidates, count,
                total=len(candidates), seed=intent.seed, generation=generation, configuration=configuration,
                objective_specs=specs, archive=archive, preferences=preferences)
            if selected is None:
                bundle = None
            return selected, details

        result = baseline.optimize(intent, variables, evaluator, directory, candidate_selector=select,
                                 selector_contract=selector_contract,
                                 candidate_selector_archive=configuration.get('use_pareto_archive', False),
                                 offspring_multiplier=configuration["offspring_multiplier"], **arguments)
        result["learned_fallback"] = result.get("selector_fallback")
        return result

    def sensitivity(self, intent, configurations, evaluator, directory):
        """Sensitivity требует настоящих физических оценок всех заданных точек."""
        return OuterOptimizer(context=self.context).sensitivity(intent, configurations, evaluator, directory)
