"""Training §36: immutable измеренные точки L1, отдельно от neural predictions."""

from planner.domain import PlanEvaluation
from planner.domain.content import content_identity
from planner.domain.mission.objectives import checked_evaluation
from planner.domain.plans import require_checked, schedule_hash
from planner.errors import PlannerError
from planner.plugins.training.core.storage import publish_json, read_json
from planner.ports.schema import finite_number
from planner.storage.local_project_store import digest


def validate_vector(vector, variables):
    """Нет clipping/округления; значения должны уже удовлетворять decision contract."""
    if len(vector) != len(variables):
        raise PlannerError('DECISION_INVALID', 'Размер вектора не соответствует variables')
    for value, spec in zip(vector, variables):
        low, high = spec['bounds']
        try:
            valid = (finite_number(value) and low <= value <= high
                     and (spec.get('type', 'float') != 'int' or value == int(value)))
        except (OverflowError, ValueError):
            valid = False
        if not valid:
            raise PlannerError('DECISION_INVALID', 'Вектор вне bounds либо требует неявного округления')


def problem_identity(intent, variables):
    """Контекст, seed, определения целей и координат; имя контейнера не является физикой."""
    value = content_identity(intent.to_dict())
    value.pop('name', None)
    value.pop('provenance', None)
    return digest({'intent': value, 'variables': variables, 'goal_order': list(intent.goals.get_all())})


def validate_observation(intent, evaluation):
    """Сохранённое успешное L3, тот же план и требуемое L4; без нового расчёта."""
    if (not isinstance(evaluation, PlanEvaluation) or not evaluation.feasible
            or evaluation.twin is None or not evaluation.twin.success):
        raise PlannerError('OUTER_ARCHIVE_INVALID', 'Pareto archive требует успешные измеренные PlanEvaluation/L3')
    require_checked(evaluation.schedule)
    if schedule_hash(evaluation.twin.schedule) != schedule_hash(evaluation.schedule):
        raise PlannerError('OUTER_ARCHIVE_INVALID', 'L3 относится к другой версии плана')
    def scene(value):
        result = content_identity(value.to_dict())
        result.pop('name', None); result.pop('provenance', None)
        return result
    if scene(intent.scenario) != scene(evaluation.schedule.scenario):
        raise PlannerError('OUTER_ARCHIVE_INVALID', 'Оценка относится к другому физическому snapshot')
    for goal in intent.goals.get_all().values():
        saved = evaluation.schedule.goals.items.get(goal.name)
        if saved is None or saved.kind != goal.kind or saved.target_id != goal.target_id:
            raise PlannerError('OUTER_ARCHIVE_INVALID', 'Оценка относится к другому набору целей')
    if any(spec['source'] == 'science' for spec in intent.scenario.config.get('objectives', [])) and evaluation.science is None:
        raise PlannerError('OUTER_ARCHIVE_INVALID', 'Научные цели требуют сохранённого L4')
    return checked_evaluation(evaluation, intent.scenario)


def save_outer_observation(planner, intent, variables, vector, evaluation):
    """Связать готовую оценку с запросом L1 и вернуть ссылку с фактическим phenotype.

    Вызывается для результата evaluator именно данного codec.decode(vector).
    Не сертифицирует физическую модель и не создаёт измерения из predictions.
    """
    from planner.plugins.outer.optimization.nsga import DecisionCodec
    codec = DecisionCodec(intent, variables)
    validate_vector(vector, variables)
    candidate = codec.decode(vector)
    evaluation = validate_observation(candidate, evaluation)
    repaired = codec.repaired(vector, evaluation).tolist()
    validate_vector(repaired, variables)
    payload = evaluation.to_dict()
    # MSB помечает повторно встреченную Entity как ссылку. У evaluator план
    # и executed_actions могут быть теми же Python объектами, что у L3.
    # Самостоятельный CAS должен читаться без контекста того object graph.
    payload['twin'] = {**payload['twin'], 'schedule': evaluation.twin.schedule.to_dict(),
                       'executed_actions': [action.to_dict() for action in evaluation.twin.executed_actions]}
    record = {'schema_version': 'outer-planner-observation-1.0', 'problem_sha256': problem_identity(intent, variables),
              'requested_vector': list(vector), 'decision_vector': repaired, 'evaluation': payload}
    return {'decision_vector': repaired, 'evaluation_ref': publish_json(planner, 'outer-observation', record).to_dict()}


def read_archive(planner, intent, variables, codec, records):
    """В RAM одна полная сохранённая оценка; наружу только векторы и малые паспорта."""
    points, origins, hashes = [], [], set()
    identity = problem_identity(intent, variables)
    specs = intent.scenario.config['objectives']
    for row in records:
        sha = row['evaluation_ref']['sha256']
        if sha in hashes:
            raise PlannerError('OUTER_ARCHIVE_INVALID', 'Одна измеренная точка передана дважды')
        hashes.add(sha)
        value = read_json(planner, row['evaluation_ref'])
        if (value.get('schema_version') != 'outer-planner-observation-1.0' or value.get('problem_sha256') != identity
                or value.get('decision_vector') != row['decision_vector']):
            raise PlannerError('OUTER_ARCHIVE_INVALID', 'Архив содержит prediction, другой input или вектор')
        validate_vector(value['requested_vector'], variables)
        candidate = codec.decode(value['requested_vector'])
        evaluation = validate_observation(candidate, PlanEvaluation.from_dict(value['evaluation']))
        if codec.repaired(value['requested_vector'], evaluation).tolist() != row['decision_vector']:
            raise PlannerError('OUTER_ARCHIVE_INVALID', 'Архив не содержит фактический phenotype L2')
        points.append([evaluation.objectives[spec['name']] * (1 if spec['direction'] == 'min' else -1) for spec in specs])
        origins.append({'evaluation_ref': row['evaluation_ref'], 'decision_vector': row['decision_vector'],
                        'objectives': evaluation.objectives, 'objective_units': evaluation.objective_units})
    if points:
        import numpy as np
        from pymoo.util.nds.non_dominated_sorting import NonDominatedSorting
        if len(NonDominatedSorting().do(np.asarray(points), only_non_dominated_front=True)) != len(points):
            raise PlannerError('OUTER_ARCHIVE_INVALID', 'pareto_archive содержит доминируемые точки')
    return points, origins
