"""Mount geometry and placement of a new instrument in a physical input."""

import math
from copy import deepcopy

from planner.errors import PlannerError
from planner.ports.schema import finite_number


def validate_mount(mount):
    if not isinstance(mount, dict) or set(mount) != {'position_m', 'quaternion_wxyz'}:
        raise PlannerError('SYSTEM_INSTRUMENT_INVALID', 'Задайте положение и поворот прибора')
    for field, length in (('position_m', 3), ('quaternion_wxyz', 4)):
        values = mount[field]
        if (not isinstance(values, list) or len(values) != length
                or any(not finite_number(value) for value in values)):
            raise PlannerError('SYSTEM_INSTRUMENT_INVALID', 'Размещение требует конечных векторов SI')
    if not math.isclose(math.hypot(*mount['quaternion_wxyz']), 1., abs_tol=1e-8, rel_tol=0.):
        raise PlannerError('SYSTEM_INSTRUMENT_INVALID', 'Кватернион wxyz должен быть единичным')


def add_instrument(intent, instrument_id, item, validate):
    """Check existing instruments before the new one. Only the copy receives the new mount."""
    result = intent.clone()
    instruments = result.scenario.config.setdefault('system_instruments', {})
    validate(instruments)
    if not isinstance(instrument_id, str) or not instrument_id.strip():
        raise PlannerError('SYSTEM_INSTRUMENT_INVALID', 'Нужно непустое имя прибора')
    if instrument_id in instruments:
        raise PlannerError('SYSTEM_INSTRUMENT_DUPLICATE', 'Прибор уже объявлен')
    validate({instrument_id: item})
    instruments[instrument_id] = deepcopy(item)
    return result
