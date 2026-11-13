"""Оценивание заданного учебного журнала событий и скалярных измерений.

Данные задаются буквально, без запуска динамики и без выдуманного прибора
для реального аппарата. make_dataset возвращает вход SolarEventScienceEngine;
события служат только для проверки результата детектора по измерениям.
"""
from datetime import date

from astropy.time import Time

from mission_planner.domain import EngineProfile, ScenarioSnapshot
from mission_planner.plugins.parameters import ParameterRecord, ParameterRegistry
from mission_planner.plugins.science.spacecraft.solar_events import solar_dataset


def make_context():
    """Вернуть окно 0–30 s, два условных события и паспорт порогового детектора."""
    definitions = [('threshold', 'irradiance', 'W/m2', 5.),
        ('minimum_exposure', 'time', 's', 1.), ('merge_gap', 'time', 's', 0.),
        ('minimum_match_overlap', 'time', 's', 0.), ('processing_delay', 'time', 's', 1.)]
    records = [ParameterRecord(parameter_id=key, label=key, quantity=quantity, unit=unit,
        value=value, parameter_bounds=None, source_kind='synthetic', calibration_status='not_calibrated',
        coverage=['tutorial-detector'], model_assumptions=['Заданный скалярный порог, не паспорт аппаратуры'],
        source_url_or_ref='declared-solar-example', retrieval_date=date.today().isoformat())
        for key, quantity, unit, value in definitions]
    registry = ParameterRegistry('tutorial-detector', 'tutorial-detector', 1, records)
    return {'schema_version': 'solar-event-observations-1.0', 'instrument_id': 'tutorial-detector',
        'event_class': 'flare', 'start_s': 0., 'end_s': 30., 'measurement_unit': 'W/m2',
        'parameter_registry': registry.to_dict(),
        'response': {'status': 'model_known', **{key + '_parameter': key for key, *_ in definitions}},
        'observation_history_complete': True, 'event_catalog_complete': True,
        'events': [{'event_id': name, 'event_class': 'flare', 'start_s': start, 'end_s': end,
                    'source_ref': 'declared-event-catalogue'}
                   for name, start, end in [('first', 2., 5.), ('second', 10., 13.)]]}


def make_measurements():
    """Вернуть три заданных измерения: обнаружение, слабый сигнал и ложную тревогу."""
    return [{'measurement_id': name, 'intervals_s': [[start, end]], 'executed': True,
             'usable': True, 'signal': signal, 'delivery_status': 'DELIVERED',
             'received_at_s': arrival, 'source_ref': 'declared-observation-log'}
            for name, start, end, signal, arrival in [
                ('detected', 2., 4., 6., 6.), ('weak', 10., 12., 3., 14.),
                ('false-alert', 20., 21., 7., 22.)]]


def make_dataset():
    """Вернуть SyntheticDataset с явным синтетическим происхождением журнала."""
    scene = ScenarioSnapshot(name='solar-event-example', scenario='spacecraft',
        epoch_utc=Time(51544.5, format='mjd', scale='utc').isot + 'Z',
        horizon_s=30., time_quantum_s=1.,
        profile=EngineProfile(name='solar-event-analysis', science='solar_events'), sandbox=True)
    return solar_dataset(scene, context=make_context(), measurements=make_measurements(),
        schedule_hash='declared-observation-timeline', source_ref='declared-solar-example', source_kind='synthetic')


if __name__ == '__main__':
    from mission_planner.plugins.science.spacecraft.solar_events import SolarEventScienceEngine
    print(SolarEventScienceEngine().infer(make_dataset()).metrics)
