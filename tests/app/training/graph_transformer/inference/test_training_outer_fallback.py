"""Training §37: заданные ask/tell и прогнозы, без поиска, обучения и физики."""
from copy import deepcopy

import numpy as np
import pytest

from aps_app.jobs.run_controller import JobInterrupted
from planner.domain import Action, PlanEvaluation, ScheduleCandidate
from planner.domain.plans import schedule_hash
from planner.errors import PlannerError
from planner.plugins.outer.optimization import learned, nsga
from planner.plugins.training.graph_transformer.inference import engine as inference

from tests.app.training.graph_transformer.environment.test_training_runtime_contract import runtime_fixture


@pytest.fixture
def outer_fixture(runtime_fixture, monkeypatch, tmp_path):
    """Алгоритм выдаёт буквальную таблицу; evaluator возвращает заданную метрику."""
    data = runtime_fixture
    data.intent.scenario.config['learned_outer'] = {
        'model_entry': data.entry.name, 'offspring_multiplier': 2, 'exploration_fraction': 0.}
    data.intent.scenario.horizon_s = 30.
    data.variables = [{'kind': 'preferred_start', 'goal_id': 'z', 'bounds': [0., 20.]}]
    data.algorithms, data.evaluated = [], []
    data.directory = tmp_path / 'search'

    class Population:
        def __init__(self, values): self.values = values
        def __len__(self): return len(self.values['X'])
        def get(self, name): return self.values[name]
        def set(self, name, value): self.values[name] = value
        def __getitem__(self, indices): return Population({k: v[indices] for k, v in self.values.items()})

    class ScriptedAlgorithm:
        def __init__(self, *, pop_size, n_offsprings, ref_dirs=None):
            self.pop_size, self.n_offsprings = pop_size, n_offsprings
            self.generation, self.sizes, self.told = 0, [], []
            data.algorithms.append(self)
        def setup(self, problem, *, seed, termination): self.limit = termination[1]
        def has_next(self): return self.generation < self.limit
        def ask(self):
            size = self.n_offsprings if self.generation else self.pop_size
            self.sizes.append(size)
            return Population({'X': np.arange(self.generation, self.generation + size, dtype=float).reshape(-1, 1)})
        def tell(self, *, infills):
            self.told.append(deepcopy(infills.values))
            self.generation += 1

    monkeypatch.setattr(nsga, 'GA', ScriptedAlgorithm)
    monkeypatch.setattr(nsga, 'NSGA2', ScriptedAlgorithm)
    monkeypatch.setattr(nsga, 'NSGA3', ScriptedAlgorithm)
    monkeypatch.setattr(nsga, 'get_reference_directions', lambda kind, objectives, population, **k: np.ones((population, objectives)))
    monkeypatch.setattr(learned, 'software_manifest', lambda **kwargs: {'fixture': 'literal'})

    def evaluate(candidate):
        start = candidate.decisions['preferred_starts_s']['z']
        data.evaluated.append(start)
        plan = ScheduleCandidate(name='literal-' + str(start), scenario=candidate.scenario.clone(),
            goals=candidate.goals.clone(), status='FEASIBLE', actions=[
                Action(name=g.name, goal_id=g.name, kind=g.kind, target_id=g.target_id,
                       start_s=start if g.name == 'z' else 21., duration_s=g.duration_s)
                for g in candidate.goals.get_items()])
        plan.checked_hash = schedule_hash(plan)
        return PlanEvaluation(name='literal-evaluation', schedule=plan, feasible=True,
            objectives={spec['name']: 10. - start for spec in candidate.scenario.config['objectives']},
            objective_units={spec['name']: '1' for spec in candidate.scenario.config['objectives']})

    data.evaluate = evaluate
    data.optimize = lambda **kwargs: learned.LearnedOuterOptimizer(data.planner).optimize(
        data.intent, data.variables, data.evaluate, data.directory, population=4, **kwargs)
    return data


@pytest.mark.parametrize('stage', ['teacher', 'prediction', 'load'])
def test_cancellation_and_non_model_errors_are_not_hidden(outer_fixture, monkeypatch, stage):
    data = outer_fixture
    error = JobInterrupted('CANCELLED') if stage == 'prediction' else PlannerError('LITERAL_SOLVER_ERROR', 'literal')
    def broken(*args, **kwargs): raise error
    from planner.plugins.outer.optimization import learned_selection
    module, name = (learned_selection, 'prepare_teacher') if stage == 'teacher' else (
        inference, 'value_prediction' if stage == 'prediction' else 'ModelBundle')
    monkeypatch.setattr(module, name, broken)
    with pytest.raises(type(error)) as caught:
        data.optimize(generations=3)
    assert caught.value is error
    assert data.evaluated == ([] if stage == 'load' else [0., 1., 2., 3.])
    assert not (data.directory / 'result.json').exists()
