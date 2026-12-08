"""Read the coordinates, frame and units of a published telemetry series."""


def soap_position_series(scenario, release):
    """Describe the geocentric GCRF ephemeris produced by SoapTwin."""
    step = scenario.config.get('soap_payload', {}).get('simulation', {}).get('output_step')
    return {'frame': 'GCRF', 'center': 'Earth', 'table': 'ephemeris',
            'fields': ['coord_x', 'coord_y', 'coord_z'], 'max_gap_s': step,
            'epoch_utc': scenario.epoch_utc, 'object_id': 'spacecraft', 'provider': f'SOAP {release}'}


def position_series(twin, scenario):
    """Read declared positions, including supported SOAP records which predate series metadata."""
    saved = twin.provenance.get('position_series')
    if saved is None:
        envelope = twin.provenance.get('soap_result') or {}
        simulator, release, format_id = (envelope.get(k) if isinstance(envelope, dict) else getattr(envelope, k, None)
                                       for k in ('simulator', 'release', 'format_id'))
        if simulator != 'soap' or release not in ('v0.2.0', 'v0.2.3') or format_id != 'simulator-result-1.0':
            return None
        saved = soap_position_series(scenario, release)
    if (not isinstance(saved, dict) or saved.get('center') != 'Earth' or saved.get('epoch_utc') != scenario.epoch_utc
            or saved.get('frame') not in ('ITRS', 'GCRS', 'GCRF') or not isinstance(saved.get('object_id'), str)):
        return None
    fields = saved.get('fields')
    if not isinstance(fields, list) or len(fields) != 3 or not all(isinstance(k, str) for k in fields) or len(set(fields)) != 3:
        return None
    units = [twin.telemetry_units.get(k) for k in fields]
    if units[0] not in ('m', 'km') or len(set(units)) != 1:
        return None
    return {**saved, 'unit': units[0]}
