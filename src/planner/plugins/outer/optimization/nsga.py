"""L1 на pymoo: NSGA-II/III, extrema и воспроизводимый JSON checkpoint.

Сценарии: antennaarray, spacecraft, svlbi. Общий внешний поиск работает с
заявленными objective metrics; собственной модели антенн, АКБ или изображения
здесь нет. Физику выбирают L2–L4 через EngineProfile конкретного сценария.

Checkpoint хранит фактически оценённые поколения ask/tell. Восстановление
воспроизводит только дешёвые генетические шаги; L2–L4 берутся из content cache.
Python pickle никогда не загружается из проекта.
"""

import json
import random
from copy import deepcopy
from collections.abc import Sequence
from pathlib import Path

import numpy as np
from pymoo.algorithms.moo.nsga2 import NSGA2
from pymoo.algorithms.moo.nsga3 import NSGA3
from pymoo.algorithms.soo.nonconvex.ga import GA
from pymoo.core.problem import Problem
from pymoo.util.nds.non_dominated_sorting import NonDominatedSorting
from pymoo.util.ref_dirs import get_reference_directions

from planner.runtime.provenance import software_manifest, evaluation_input_manifest
from planner.runtime.registry import engine_spec
from planner.domain import PlanEvaluation
from planner.domain.objectives import checked_evaluation, objective_units
from planner.errors import PlannerError
from planner.storage.local_project_store import atomic_json, digest


def validate_budgets(generations, population):
    """Целые размеры поиска до выделения population, cache и загрузки модели."""
    if type(generations) is not int or type(population) is not int or generations < 1 or population < 4:
        raise PlannerError('OPTIMIZER_CONFIG', 'Нужны целые generations ≥ 1 и population ≥ 4')


def search_parameters_schema():
    """Публичные JSON-параметры этой реализации; внутренние callbacks не открываются."""
    return {'type': 'object', 'properties': {
        'generations': {'type': 'integer', 'minimum': 1, 'default': 10, 'title': 'Число поколений'},
        'population': {'type': 'integer', 'minimum': 4, 'default': 24, 'title': 'Вариантов в поколении'}},
        'additionalProperties': False}


def assign_path(container, path, value):
    """Изменить существующее поле JSON по списку ключей, без eval и создания ключей."""
    if not path:
        raise PlannerError("DECISION_INVALID", "Пустой путь decision variable")
    target = container
    for part in path[:-1]:
        target = target[part]
    if isinstance(target, dict) and path[-1] not in target:
        raise PlannerError("DECISION_INVALID", "Параметр отсутствует в схеме")
    target[path[-1]] = value


def set_start_preference(intent, goal_id, value):
    """Apply one declared L1 timing preference, preserving the original world constraints."""
    intent.goals.get(goal_id)
    intent.decisions.setdefault('preferred_starts_s', {})[goal_id] = value
    config = intent.scenario.config
    step = intent.scenario.time_quantum_s
    scale = max(step, float(config.get('suitability_time_scale_s', step)))
    rules = config.setdefault('constraints', [])
    variable = {'kind': 'preferred_start', 'goal_id': goal_id}
    origin = intent.provenance.get('system_program', {})
    frozen = origin.get('constraint_identities', {})
    for rule in rules:
        if rule.get('name') not in frozen and rule.get('provenance', {}).get('decision_variable') == variable:
            break
    else:
        title = f'Предпочтительное начало {goal_id}'
        names = {r.get('name') for r in rules}
        name, index = title, 1
        while name in names:
            index += 1
            name = f'{title} ({index})'
        rule = {'name': name, 'kind': 'soft', 'approval_state': 'released',
                'units': {'start': 's', 'suitability': '1'}, 'provenance': {'decision_variable': variable}}
        rules.append(rule)
    rule['expression'] = {'kind': 'suitability', 'goal_ids': [goal_id],
        'source': f'exp(-min(500, max(0, abs(start - {value!r}) - {step / 2!r}) / {scale!r}))'}
    if origin:
        intent.provenance.setdefault('system_generated_constraints', {})[rule['name']] = digest(rule)


class DecisionCodec:
    """Явные диапазоны decisions; repaired phenotype возвращается генетическому поиску."""

    def __init__(self, intent, variables, *, handlers=None):
        self.intent, self.variables = intent, deepcopy(variables)
        if not variables:
            raise PlannerError("DECISION_INVALID", "Нужна хотя бы одна переменная")
        if handlers is None:
            from planner.plugins.builtin import decision_handlers
            handlers = decision_handlers()
        self.handlers = dict(handlers)
        if (set(self.handlers) & {'block_start', 'preferred_start', 'duration', 'config', 'decision'}
                or any(not isinstance(name, str) or not name or not callable(getattr(handler, 'apply', None))
                       or not callable(getattr(handler, 'repaired', None))
                       or type(getattr(handler, 'finalize_priority', 0)) is not int
                       or any(getattr(handler, method, None) is not None and not callable(getattr(handler, method))
                              for method in ('finalize', 'activity')) for name, handler in self.handlers.items())):
            raise PlannerError('DECISION_INVALID', 'Обработчики требуют собственные имена и методы apply/repaired')
        for handler in self.handlers.values():
            if hasattr(handler, 'validate'):
                handler.validate(intent, self.variables)
        self.lower = np.array([v["bounds"][0] for v in variables], dtype=float)
        self.upper = np.array([v["bounds"][1] for v in variables], dtype=float)
        if not np.isfinite([self.lower, self.upper]).all() or np.any(self.lower >= self.upper):
            raise PlannerError("DECISION_INVALID", "Некорректные bounds")
        from planner.domain.block_decisions import block_start_domains
        self.block_domains = block_start_domains(intent, self.variables)

    def decode(self, vector):
        """Скопировать intent; не мутировать рабочую конфигурацию пользователя."""
        vector = np.asarray(vector, dtype=float)
        if vector.shape != self.lower.shape or not np.isfinite(vector).all():
            raise PlannerError('DECISION_INVALID', 'Нужен конечный вектор размерности списка variables')
        from planner.domain.plans import clone_search_intent
        result = clone_search_intent(self.intent)
        result.name = f"intent-{digest(np.asarray(vector).tolist())[:16]}"
        for index, (value, spec) in enumerate(zip(vector, self.variables, strict=True)):
            value = float(value)
            if spec.get("type", "float") == "int":
                value = int(round(value))
            kind = spec["kind"]
            if kind == "block_start":
                from planner.domain.block_decisions import quantized_start
                result.decisions.setdefault('block_starts_s', {})[spec['placement_id']] = quantized_start(
                    value, self.block_domains[index], result.scenario.time_quantum_s)
            elif kind == "preferred_start":
                set_start_preference(result, spec['goal_id'], value)
            elif kind == "duration":
                result.goals.get(spec["goal_id"]).duration_s = value
            elif kind == "config":
                assign_path(result.scenario.config, spec["path"], value)
            elif kind == "decision":
                # Сценарий L2 интерпретирует значение, например индекс ранней
                # разгрузки. Общий codec не содержит модели маховиков.
                assign_path(result.decisions, spec["path"], value)
            elif kind in self.handlers:
                self.handlers[kind].apply(result, spec, value)
            else:
                raise PlannerError("DECISION_INVALID", "Неподдерживаемый тип decision")
        # Coupled structural changes run once after ordinary value assignments.
        for handler in sorted({id(value): value for value in self.handlers.values()}.values(),
                              key=lambda item: getattr(item, 'finalize_priority', 0)):
            finalize = getattr(handler, 'finalize', None)
            if finalize is not None:
                finalize(result, self.variables)
        activity = []
        for index, spec in enumerate(self.variables):
            describe = getattr(self.handlers.get(spec['kind']), 'activity', None)
            if describe is None:
                continue
            state = describe(result, spec)
            if (not isinstance(state, dict) or state.get('status') not in {'ACTIVE', 'INACTIVE'} or
                    state['status'] == 'INACTIVE' and (not isinstance(state.get('reason'), str) or not state['reason'].strip())):
                raise PlannerError('DECISION_INVALID', 'Обработчик должен явно объяснить неактивную переменную')
            activity.append({'variable_index': index, 'kind': spec['kind'],
                             **({'goal_id': spec['goal_id']} if 'goal_id' in spec else {}), **deepcopy(state)})
        result.decisions.pop('l1_variable_activity', None)
        if activity:
            result.decisions['l1_variable_activity'] = activity
        # Декларация путей сохраняется без каталогов choices и вычислительных массивов.
        result.provenance['decision_variables'] = [
            {key: deepcopy(spec[key]) for key in ('kind', 'path', 'goal_id', 'goal_ids', 'placement_id') if key in spec}
            for spec in self.variables]
        # Integer/quantized and inactive proposals may describe the same physical input.
        # Their names must not force separate expensive evaluations of that input.
        identity = result.to_dict()
        identity.pop('name', None)
        result.name = f'intent-{digest(identity)[:16]}'
        return result

    def repaired(self, vector, evaluation):
        """Сохранить найденные L2 старты/длительности, если они лежат в bounds L1."""
        values = np.array(vector, dtype=float)
        if not evaluation.feasible:
            return values
        actions = {a.goal_id: a for a in evaluation.schedule.actions}
        for index, spec in enumerate(self.variables):
            if spec['kind'] in self.handlers:
                values[index] = self.handlers[spec['kind']].repaired(spec, evaluation, values[index])
            if spec['kind'] == 'block_start':
                matches = [p for p in evaluation.schedule.blocks if p.name == spec['placement_id']]
                if len(matches) != 1:
                    raise PlannerError('REPAIRED_DECISION_MISSING', 'L2 не сохранил размещение перемещаемого блока')
                values[index] = matches[0].start_s
            if spec["kind"] == "decision":
                value = evaluation.schedule.repaired_decisions
                try:
                    for key in spec["path"]:
                        value = value[key]
                    values[index] = value
                except (KeyError, IndexError, TypeError, ValueError) as error:
                    raise PlannerError("REPAIRED_DECISION_MISSING", "L2 не сохранил фактическую decision variable") from error
            action = actions.get(spec.get("goal_id"))
            if action is not None:
                if spec["kind"] == "preferred_start":
                    values[index] = action.start_s
                elif spec["kind"] == "duration":
                    values[index] = action.duration_s
        # Нельзя обрезать реальный repaired genome и притвориться, что это его phenotype.
        if np.any(values < self.lower) or np.any(values > self.upper):
            raise PlannerError("REPAIRED_DECISION_OUTSIDE_BOUNDS", "Фенотип L2 вышел за decision contract L1")
        return values


class EvaluationCache:
    """Каждая полная оценка хранится отдельно; ключ учитывает seeds, sources, engines."""

    def __init__(self, root, *, versions=None, input_provider=None):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.versions = software_manifest() if versions is None else deepcopy(versions)
        self.input_provider = input_provider or evaluation_input_manifest

    def evaluate(self, intent, evaluator):
        """Повторный кандидат не запускает SOAP или синтез, если версии идентичны."""
        objective_units(intent.scenario)
        provider = getattr(evaluator, 'evaluation_inputs', self.input_provider)
        inputs = provider(intent)
        if 'evaluation_inputs' in self.versions and self.versions['evaluation_inputs'] != inputs:
            raise PlannerError('EVALUATION_INPUT_CHANGED', 'Внешние входы изменились во время оптимизации')
        key = digest({"intent": intent.to_dict(), "versions": self.versions, "inputs": inputs})
        path = self.root / f"{key}.json"
        if path.exists():
            payload = json.loads(path.read_text())
            if digest(payload["evaluation"]) != payload["sha256"]:
                raise PlannerError("CACHE_CORRUPTED", "Повреждена сохранённая оценка")
            return checked_evaluation(PlanEvaluation.from_dict(payload["evaluation"]), intent.scenario), key
        # pymoo 0.6.1.5 использует global RNG. Domain evaluator не должен менять
        # генетическую траекторию, даже если сторонний simulator использует numpy.
        numpy_state, python_state = np.random.get_state(), random.getstate()
        try:
            result = evaluator(intent)
        finally:
            np.random.set_state(numpy_state)
            random.setstate(python_state)
        result = checked_evaluation(result, intent.scenario)
        if provider(intent) != inputs:
            raise PlannerError('EVALUATION_INPUT_CHANGED', 'Внешние входы изменились во время оценки')
        value = result.to_dict()
        atomic_json(path, {"evaluation": value, "sha256": digest(value)})
        return result, key


class CandidateIntents(Sequence):
    """Ленивые views заданного offspring pool без pool копий физического snapshot."""

    def __init__(self, codec, vectors):
        self.codec, self.vectors = codec, vectors

    def __len__(self):
        return len(self.vectors)

    def __getitem__(self, index):
        if isinstance(index, slice):
            return [self.codec.decode(vector) for vector in self.vectors[index]]
        return self.codec.decode(self.vectors[index])


def history_front(history, *, initial=()):
    """Только допустимые настоящие оценки tell; predictions из selection исключены.

    Поколения добавляются по одному: в памяти текущий фронт и один малый batch,
    без копий полных PlanEvaluation или общей матрицы всех пройденных точек.
    """
    front = list(initial)
    for entry in history:
        values = front + [row for row, constraint in zip(entry['F'], entry['G'], strict=True)
                          if all(value <= 0 for value in constraint)]
        if values:
            matrix = np.unique(np.asarray(values, dtype=float), axis=0)
            front = matrix[NonDominatedSorting().do(matrix, only_non_dominated_front=True)].tolist()
    return front


class OuterOptimizer:
    """Многоцелевой поиск имеет только независимые физические/science objectives."""

    SCENARIOS = ('antennaarray', 'spacecraft', 'svlbi', 'system-design')
    IMPLEMENTATION_FILES = {'block_decisions': '../../../domain/block_decisions.py',
                            'block_moves': '../../../domain/plans.py', 'hierarchy': '../../../domain/hierarchy.py',
                            'block_model': '../../../domain/models.py'}

    def __init__(self, *, version_provider=None, decision_handlers=None):
        self.version_provider = version_provider or software_manifest
        if decision_handlers is None:
            from planner.plugins.builtin import decision_handlers as installed_handlers
            decision_handlers = installed_handlers()
        self.decision_handlers = dict(decision_handlers)
        self.spec = engine_spec(type(self), "outer", "nsga", title='Генетический поиск', nsga2=True, nsga3=True, extrema=True, sensitivity=True,
                                block_start_decisions=True, optimizer_modes={
                                    'pareto': search_parameters_schema(),
                                    'extrema': search_parameters_schema(),
                                    'sensitivity': {'type': 'object', 'properties': {}, 'additionalProperties': False}})

    def provenance_inputs(self):
        """Код и явные настройки подключённых преобразований входят в cache key."""
        from planner.runtime.registry import implementation_manifest
        return {'decision_handlers': {name: {
            'handler': type(handler).__module__ + '.' + type(handler).__qualname__,
            'implementation': implementation_manifest(type(handler)),
            'inputs': handler.provenance_inputs() if hasattr(handler, 'provenance_inputs') else None,
        } for name, handler in sorted(self.decision_handlers.items())}}

    def optimize(self, intent, variables, evaluator, directory, *, generations=10, population=24,
                 mode="pareto", objective_names=None, control=None, progress=None,
                 candidate_selector=None, selector_contract=None, offspring_multiplier=1,
                 candidate_selector_archive=False):
        """Ask/tell с checkpoint; selector может уступить управление обычному поиску.

        Возврат ``(None, {"fallback_reason": str, ...})`` отключает selector до
        конца поиска, включая resume. Из уже полученного pool берутся первые
        population в исходном порядке; следующие ask используют обычный размер.
        Оценённые поколения и их настоящие objectives остаются в archive/cache.
        """
        units = objective_units(intent.scenario)
        validate_budgets(generations, population)
        if (type(offspring_multiplier) is not int or not 1 <= offspring_multiplier <= 32
                or (offspring_multiplier != 1 and candidate_selector is None)):
            raise PlannerError("OPTIMIZER_CONFIG", "Расширенный offspring pool требует явного candidate selector")
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        all_specs = intent.scenario.config.get("objectives", [])
        if mode == "extrema":
            return {s["name"]: self.optimize(intent, variables, evaluator, directory / ('objective-' + digest(s['name'])[:20]),
                                             generations=generations, population=population, mode="single",
                                             objective_names=[s["name"]], control=control, progress=progress,
                                             candidate_selector=candidate_selector, selector_contract=selector_contract,
                                             offspring_multiplier=offspring_multiplier,
                                             candidate_selector_archive=candidate_selector_archive)
                    for s in all_specs}
        if mode not in ("pareto", "single"):
            raise PlannerError("OPTIMIZER_CONFIG", "Используйте pareto, extrema или метод sensitivity")
        specs = [s for s in all_specs if objective_names is None or s["name"] in objective_names]
        if not specs or any(s["direction"] not in ("min", "max") for s in specs):
            raise PlannerError("OBJECTIVE_INVALID", "Нужны имена метрик и направления min/max")
        codec = DecisionCodec(intent, variables, handlers=self.decision_handlers)
        inputs = getattr(evaluator, 'evaluation_inputs', evaluation_input_manifest)(intent)
        input_key = 'initial_evaluation_inputs' if hasattr(evaluator, 'evaluation_inputs') else 'evaluation_inputs'
        cache = EvaluationCache(directory / "evaluations", versions={
            'software': self.version_provider(), 'decisions': self.provenance_inputs(),
            input_key: inputs})
        problem = Problem(n_var=len(variables), n_obj=len(specs), n_ieq_constr=1, xl=codec.lower, xu=codec.upper)
        if len(specs) == 1:
            algorithm = GA(pop_size=population, n_offsprings=population * offspring_multiplier)
        elif len(specs) <= 3:
            algorithm = NSGA2(pop_size=population, n_offsprings=population * offspring_multiplier)
        else:
            directions = get_reference_directions("energy", len(specs), population, seed=intent.seed)
            algorithm = NSGA3(pop_size=population, ref_dirs=directions, n_offsprings=population * offspring_multiplier)
        algorithm.setup(problem, seed=intent.seed, termination=("n_gen", generations))
        identity = digest({"intent": intent.to_dict(), "variables": variables, "objectives": specs,
                           "population": population, "versions": cache.versions, "mode": mode,
                           "selector": selector_contract, "offspring_multiplier": offspring_multiplier,
                           "selector_archive": candidate_selector_archive})
        path = directory / "checkpoint.json"
        history = []
        if path.exists():
            saved = json.loads(path.read_text())
            if saved["identity"] != identity:
                raise PlannerError("CHECKPOINT_MISMATCH", "Изменены входы или версии optimizer")
            history = saved["history"]
        if len(history) > generations:
            raise PlannerError("CHECKPOINT_MISMATCH", "Новый бюджет меньше сохранённого числа поколений")
        selector_fallback = None
        for entry in history:
            asked = algorithm.ask()
            if not np.array_equal(asked.get("X"), np.asarray(entry.get("raw_requested", entry["requested"]))):
                raise PlannerError("REPLAY_DIVERGED", "Генетическая последовательность не воспроизводится")
            if "selected_indices" in entry:
                asked = asked[np.asarray(entry["selected_indices"], dtype=int)]
            if entry.get("selector_fallback"):
                selector_fallback = entry["selector_fallback"]
                candidate_selector = None
                algorithm.n_offsprings = population
            asked.set("X", np.asarray(entry["repaired"]))
            asked.set("F", np.asarray(entry["F"]))
            asked.set("G", np.asarray(entry["G"]))
            algorithm.tell(infills=asked)
        references = {key for entry in history for key in entry["evaluations"]}
        measured_front = history_front(history) if candidate_selector_archive and candidate_selector is not None else []
        while algorithm.has_next():
            if control:
                control()
            asked = algorithm.ask()
            if asked is None or len(asked) == 0:
                break
            requested = asked.get("X").copy()
            selection = None
            if candidate_selector is not None and len(asked) > population:
                numpy_state, python_state = np.random.get_state(), random.getstate()
                try:
                    context = (measured_front,) if candidate_selector_archive else ()
                    indices, details = candidate_selector(CandidateIntents(codec, requested), population, len(history), *context)
                finally:
                    np.random.set_state(numpy_state)
                    random.setstate(python_state)
                if indices is None:
                    reason = details.get("fallback_reason") if isinstance(details, dict) else None
                    if not isinstance(reason, str) or not reason.strip():
                        raise PlannerError("OUTER_SELECTION_INVALID", "Отказ selector требует явной причины fallback_reason")
                    selector_fallback = reason
                    candidate_selector = None
                    algorithm.n_offsprings = population
                    # Не повторять ask и дорогие оценки уже пройденных поколений.
                    # Это продолжение исходного алгоритма, без neural ranking.
                    indices = list(range(population))
                if (len(indices) != population or len(indices) != len(set(indices)) or
                        any(not isinstance(i, (int, np.integer)) or not 0 <= i < len(asked) for i in indices)):
                    raise PlannerError("OUTER_SELECTION_INVALID", "Selector должен вернуть population уникальных индексов offspring")
                selection = {"raw_requested": requested.tolist(), "selected_indices": [int(i) for i in indices], "selection": details}
                if selector_fallback:
                    selection["selector_fallback"] = selector_fallback
                asked = asked[np.asarray(indices, dtype=int)]
                requested = asked.get("X").copy()
            repaired, objectives, constraints, keys = [], [], [], []
            for vector in requested:
                if control:
                    control()
                evaluation, key = cache.evaluate(codec.decode(vector), evaluator)
                repaired.append(codec.repaired(vector, evaluation).tolist())
                # Недопустимый кандидат исключается по G, а не выдуманной science penalty.
                objectives.append([evaluation.objectives[s["name"]] * (1 if s["direction"] == "min" else -1)
                                   for s in specs] if evaluation.feasible else [0.] * len(specs))
                constraints.append([0.] if evaluation.feasible else [1.])
                keys.append(key)
            asked.set("X", np.asarray(repaired))
            asked.set("F", np.asarray(objectives))
            asked.set("G", np.asarray(constraints))
            algorithm.tell(infills=asked)
            history.append({"requested": requested.tolist(), "repaired": repaired, "F": objectives,
                            "G": constraints, "evaluations": keys, **(selection or {})})
            if candidate_selector_archive and candidate_selector is not None:
                measured_front = history_front([history[-1]], initial=measured_front)
            references.update(keys)
            atomic_json(path, {"identity": identity, "history": history, "versions": cache.versions})
            if progress:
                progress({"generation": len(history), "budget": generations, "evaluations": len(references)})
        candidates = []
        for key in sorted(references):
            payload = json.loads((cache.root / f"{key}.json").read_text())["evaluation"]
            if payload["feasible"]:
                evaluation = checked_evaluation(PlanEvaluation.from_dict(payload), intent.scenario)
                candidates.append({"cache_key": key, "objectives": evaluation.objectives,
                                   "objective_units": evaluation.objective_units, "schedule": payload["schedule"]["name"]})
        front = []
        if candidates:
            scores = np.array([[c["objectives"][s["name"]] * (1 if s["direction"] == "min" else -1)
                                for s in specs] for c in candidates])
            front = [candidates[i] for i in NonDominatedSorting().do(scores, only_non_dominated_front=True)]
        result = {"front": front, "feasible_count": len(candidates), "evaluation_count": len(references),
                  "objective_units": units,
                  "generations": len(history), "engine": type(algorithm).__name__, "identity": identity,
                  "candidate_selector": selector_contract,
                  "selector_fallback": selector_fallback,
                  "screening_rounds": sum("selection" in entry and not entry.get("selector_fallback") for entry in history),
                  "screened_candidates": sum(len(entry.get("raw_requested", entry["requested"])) for entry in history)}
        atomic_json(directory / "result.json", result)
        return result

    def sensitivity(self, intent, configurations, evaluator, directory, *, control=None, progress=None):
        """Оценить явные наборы параметров и OLS с intercept; не объявлять корреляцию причинностью."""
        units = objective_units(intent.scenario)
        cache = EvaluationCache(Path(directory) / "evaluations", versions=self.version_provider())
        records = []
        for index, configuration in enumerate(configurations):
            if control:
                control()
            variant = intent.clone()
            for change in configuration["changes"]:
                assign_path(variant.scenario.config, change["path"], change["value"])
            if variant.scenario.config.get("objectives", []) != intent.scenario.config.get("objectives", []):
                raise PlannerError("OBJECTIVE_INVALID", "Сравниваемые конфигурации должны сохранять определения целей")
            evaluation, key = cache.evaluate(variant, evaluator)
            records.append({"parameters": configuration["regressors"], "feasible": evaluation.feasible,
                            "objectives": evaluation.objectives, "objective_units": evaluation.objective_units, "cache_key": key})
            if progress:
                progress({'configuration': index + 1, 'budget': len(configurations)})
        valid = [row for row in records if row["feasible"]]
        regressions = {}
        if valid:
            x = np.column_stack([np.ones(len(valid)), np.asarray([r["parameters"] for r in valid])])
            for metric in valid[0]["objectives"]:
                y = np.asarray([r["objectives"][metric] for r in valid])
                beta, _, rank, singular = np.linalg.lstsq(x, y, rcond=None)
                residual = y - x @ beta
                regressions[metric] = {"coefficients": beta.tolist(), "rank": int(rank), "singular_values": singular.tolist(),
                                       "residuals": residual.tolist(), "identifiable": bool(rank == x.shape[1])}
        result = {"records": records, "regressions": regressions, "objective_units": units,
                  "interpretation": "Локальная OLS, не причинный закон"}
        atomic_json(Path(directory) / "sensitivity.json", result)
        return result
