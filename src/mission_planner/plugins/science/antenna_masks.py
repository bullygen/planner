"""Antennaarray L4: потеря пригодных задержек без отката выполненного движения."""

from mission_planner.errors import PlannerError


def failed_scan_mask(schedule):
    """Проверить явные ID будущих сканов до выделения L4 covariance."""
    entries = schedule.scenario.config.get('science', {}).get('failed_scans', [])
    scans = {a.name: a for a in schedule.actions if a.kind == 'science_scan'}
    if not isinstance(entries, list):
        raise PlannerError('SCAN_FAILURE_INVALID', 'science.failed_scans должен быть списком')
    mask = {}
    for entry in entries:
        if (not isinstance(entry, dict) or set(entry) != {'scan_id', 'reason'}
                or not isinstance(entry['scan_id'], str) or entry['scan_id'] not in scans
                or not isinstance(entry['reason'], str) or not entry['reason']):
            raise PlannerError('SCAN_FAILURE_INVALID', 'Нужны существующий scan_id и непустой reason')
        key = entry['scan_id']
        if scans[key].start_s < schedule.scenario.config.get('past_until_s', 0.):
            raise PlannerError('SCAN_FAILURE_INVALID', 'Маска не меняет подтверждённое прошлое')
        if key in mask and mask[key] != entry['reason']:
            raise PlannerError('SCAN_FAILURE_INVALID', 'Противоречивые причины одного scan failure')
        mask[key] = entry['reason']
    return mask
