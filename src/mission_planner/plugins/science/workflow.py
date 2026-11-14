"""Обозначенные заглушки L4 для проверки передачи данных между этапами.

Здесь нет модели сигнала, задержки или научного оценивания. Записи содержат
только уже выполненные действия L3; метрики считают обработанные записи.
Номинальная ARIADNA использует тот же интерфейс, но не вызывает библиотеку.
"""

from mission_planner.app.registry import engine_spec
from mission_planner.domain import ScienceEvaluation, SyntheticDataset
from mission_planner.domain.plans import schedule_hash
from mission_planner.errors import PlannerError
from mission_planner.ports.execution_measurements import measured_engine_method

FIDELITY = 'workflow_placeholder'
FORMAT = 'workflow-observations-1.0'


class WorkflowObservationEngine:
    """Передать сведения об исполнении через обычный generate без научной модели."""

    def __init__(self, *, scenarios):
        self.spec = engine_spec(type(self), 'observation', 'workflow_observation', scenarios=tuple(scenarios),
            workflow_placeholder=True, physical_science=False,
            description='Проверка workflow: записи исполнения без модели измерений')

    def exposure_actions(self, schedule):
        """Интервалы всех действий для служебной проверки, не научная экспозиция."""
        return [action.name for action in schedule.actions]

    @measured_engine_method('l4_synthetic_runs')
    def generate(self, execution, seed=42):
        """Вернуть воспроизводимый набор с происхождением и неизвестной наукой."""
        if type(seed) is not int or seed < 0:
            raise PlannerError('SCIENCE_SEED_INVALID', 'Нужен неотрицательный целый seed')
        records = [{'action_id': action.name, 'goal_id': action.goal_id, 'kind': action.kind,
                    'target_id': action.target_id, 'start_s': action.start_s, 'duration_s': action.duration_s,
                    'resources': list(action.resources), 'scientific_values': None}
                   for action in execution.executed_actions]
        nominal_api = self.spec.capabilities.get('nominal_api')
        return SyntheticDataset(name='workflow-observations', scenario=execution.schedule.scenario.clone(),
            schedule_hash=schedule_hash(execution.schedule), records=records, fidelity=FIDELITY,
            arrays={'format': FORMAT}, provenance={
                'engine': self.spec.clone(), 'seed': seed, 'execution_hash': execution.fingerprint(),
                'execution_success': execution.success, 'workflow_placeholder': True,
                'physical_science': False, 'nominal_api': nominal_api, 'external_model_called': False})


class NominalAriadnaObservationEngine(WorkflowObservationEngine):
    """Номинальная точка ARIADNA в pipeline; задержки не вычисляются."""

    def __init__(self, *, scenarios):
        self.spec = engine_spec(type(self), 'observation', 'ariadna_nominal', scenarios=tuple(scenarios),
            workflow_placeholder=True, physical_science=False, nominal_api='ariadna',
            description='Номинальная ARIADNA: проверка интерфейса без расчёта задержек')


class WorkflowScienceEngine:
    """Закончить служебный проход L4, оставив научное содержание недоступным."""

    def __init__(self, *, scenarios):
        self.spec = engine_spec(type(self), 'science', 'workflow_science', scenarios=tuple(scenarios),
            workflow_placeholder=True, physical_science=False,
            description='Проверка workflow: учёт записей, научные оценки не вычислены')

    def infer(self, dataset):
        """Считать записи; NOT_AVAILABLE относится к науке, а не к исполнению шага."""
        if (dataset.fidelity != FIDELITY or dataset.arrays.get('format') != FORMAT
                or dataset.provenance.get('workflow_placeholder') is not True
                or dataset.provenance.get('physical_science') is not False):
            raise PlannerError('WORKFLOW_DATA_REQUIRED', 'Нужен явно обозначенный набор workflow-observations')
        return ScienceEvaluation(name='workflow-science', fidelity=FIDELITY,
            metrics={'processed_records': len(dataset.records)}, metric_units={'processed_records': '1'},
            inference={'status': 'NOT_AVAILABLE', 'workflow_status': 'COMPLETE',
                       'scientific_values': None, 'reason': 'scientific_content_not_implemented'},
            provenance={'engine': self.spec.clone(), 'schedule_hash': dataset.schedule_hash,
                        'workflow_placeholder': True, 'physical_science': False,
                        'nominal_api': dataset.provenance.get('nominal_api'), 'external_model_called': False},
            applicability=['Заглушка научного этапа: проверены передача и обработка записей workflow',
                           'Число записей не является научным качеством, чувствительностью или точностью'])
