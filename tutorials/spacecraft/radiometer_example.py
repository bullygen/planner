"""Короткий SOAP-сценарий с явно заданным учебным радиометром.

make_configuration создаёт только научные входы, make_intent — задачу аппарата.
Запуск файла сохраняет входной JSON и не вызывает симулятор. Для исполнения
через MissionPlanner нужен установленный SoapAdapter и готовый SOAP runtime.
Поток и характеристики приёмника синтетические, не паспорт аппаратуры.
"""
import argparse
from datetime import date
import json
from pathlib import Path

from mission_planner.plugins.parameters import ParameterRecord, ParameterRegistry
from mission_planner.scenarios.spacecraft.spacecraft import demo_intent


def make_configuration(target_id, *, band='GP3'):
    """Вернуть science.radiometer для указанной пары ID источника и диапазона.

    Поток постоянен: 5 Jy; SEFD 1000 Jy, полоса 1 MHz, одна поляризация.
    Все числа имеют синтетическое происхождение. Функция не запускает SOAP.
    """
    definitions = [('sefd', 'flux_density', 'Jy', 1000.),
                   ('bandwidth', 'frequency', 'Hz', 1e6),
                   ('polarizations', 'count', '1', 1),
                   ('efficiency', 'dimensionless', '1', 1.),
                   ('flux', 'flux_density', 'Jy', 5.)]
    records = [ParameterRecord(parameter_id=key, label=key, quantity=quantity,
        unit=unit, value=value, parameter_bounds=None, source_kind='synthetic',
        calibration_status='not_calibrated', coverage=['tutorial-radiometer'],
        model_assumptions=['Учебная постоянная характеристика, не измерение аппаратуры'],
        source_url_or_ref='declared-radiometer-example', retrieval_date=date.today().isoformat())
        for key, quantity, unit, value in definitions]
    registry = ParameterRegistry('tutorial-radiometer', 'tutorial-radiometer', 1, records)
    return {'schema_version': 'single-dish-radiometry-1.0', 'parameter_registry': registry.to_dict(),
        'receivers': {band: {key: key for key in ('sefd', 'bandwidth', 'polarizations', 'efficiency')}},
        'sources': [{'target_id': target_id, 'band': band, 'flux_parameter': 'flux'}],
        'data_location': 'acquired',
        'noise': {'type': 'independent', 'source_ref': 'declared-independent-thermal-noise'},
        'rank_rtol': 1e-12,
        'measurement_assumptions': 'unpolarized_unresolved_constant_flux; known_subtracted_baseline; fixed_system_noise_at_operating_point'}


def make_intent(*, seed=42):
    """Вернуть ExperimentIntent с одной экспозицией 4 s и записью 0.5 MB/s.

    seed сохраняется в задаче. Динамика исполняется внешней SOAP только при
    последующем вызове планирования или моделирования, а не этой фабрикой.
    """
    intent = demo_intent(seed=seed, exposure_s=4., scan_count=1)
    scene = intent.scenario
    scene.profile.observation, scene.profile.science = 'radiometer_observation', 'radiometer_gls'
    goal = intent.goals.get_items()[0]
    goal.parameters['bands'] = ['GP3']
    goal.parameters['recording_streams'] = [{'band': 'GP3', 'representation': 'real',
        'sample_rate_hz': 2e6, 'bits_per_sample': 2, 'streams': 1,
        'group_fractions': [1., 0., 0., 0., 0., 0., 0.]}]
    scene.config['science'] = {'radiometer': make_configuration(goal.target_id)}
    scene.config['soap_timeout_s'] = 15.
    scene.config['transition']['max_native_evaluations'] = 12
    intent.provenance.update(purpose='radiometer_api_example', production_configuration=False,
        instrument_inputs='explicit synthetic constant flux, sensitivity, bandwidth and independence')
    return intent


def main():
    """Записать вход задачи в --output без запуска её физического исполнения."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    intent = make_intent()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(intent.to_dict(), ensure_ascii=False, indent=2) + '\n')
    print(args.output)


if __name__ == '__main__':
    main()
