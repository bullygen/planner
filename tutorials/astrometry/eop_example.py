"""Один сетевой скан с полной ARIADNA и явно заданными учебными ошибками.

make_intent создаёт только вход. Расчёт выполняется вызовом MissionPlanner.evaluate.
Координаты и скорости взяты из примера CFX внешней ARIADNA; параметры привода,
шума и априорного распределения здесь задают учебный опыт, не паспорт сети.
"""
import argparse
import json
import math
from pathlib import Path

from mission_planner.scenarios.antenna.antennaarray import demo_intent


def make_intent(ephemeris_path, eop_path=None, *, seed=42):
    """Вернуть ExperimentIntent; требуются локальные JPL и EOP с каталогами ARIADNA."""
    ephemeris = Path(ephemeris_path).expanduser().resolve(strict=True)
    if not ephemeris.is_file():
        raise ValueError('ephemeris_path должен указывать на файл JPL')
    if eop_path is None:
        import ariadna_data
        eop_path = ariadna_data.catalogue_directory() / 'EOPC04_14_IAU2000_62-now.cat'
    eop = Path(eop_path).expanduser().resolve(strict=True)
    intent = demo_intent(seed=seed, scan_count=1)
    scene = intent.scenario
    scene.epoch_utc = '2014-04-23T13:00:00Z'
    scene.profile.observation, scene.profile.science = 'eop', 'fisher'
    source = scene.config['sources'][0]
    source.update(ra_rad=math.radians(137.2920483250), dec_rad=math.radians(1.3598938083))
    scene.config['sources'] = [source]
    for goal in intent.goals.get_items():
        goal.target_id = source['source_id']
    stations = [
        ('BADARY', [-838200.9324, 3865751.5664, 4987670.908], [-.02696, -.00142, -.0035], -.004, 54466., 'AZEL'),
        ('KALYAZIN', [2731190.445, 2126198.279, 5339535.645], [0., 0., 0.], 0., 51544.5, 'AZEL'),
        ('HARTRAO', [5085442.7712, 2668263.7038, -2768696.8294], [-.0011, .0195, .01621], 6.692, 54466., 'EQUA'),
    ]
    parameters = {}
    for station, (name, xyz, velocity, axis, epoch, mount) in zip(scene.config['stations'], stations, strict=True):
        station['ecef_m'] = xyz
        station['clock_noise'] = {'random_walk_s2_per_s': 1e-26, 'integrated_walk_s2_per_s3': 1e-33}
        station['wet_turbulence'] = {'cn_m_minus_one_third': 1e-7, 'height_m': 1000.,
                                    'wind_enu_m_s': [5., 0., 0.], 'quadrature_order': 16}
        parameters[station['station_id']] = {
            'name': name, 'velocity_m_per_year': velocity, 'coordinate_epoch_mjd': epoch,
            'axis_offset_m': axis, 'mount': mount,
        }
    scales = [1e-8, 1e-8, 1e-4, 1e-10, 1e-10, 1e-13, 1e-13, .01, .01, .01]
    diagonal = [1e4] * 3 + [100.] * 4 + [1.] * 3
    scene.config['science'] = {
        'parameter_scales': scales, 'true_parameter_offsets': [0.] * len(scales),
        'delay_sigma_ps': 20.,
        'prior_covariance_scaled': [[value if i == j else 0. for j in range(len(scales))]
                                    for i, value in enumerate(diagonal)],
        'delay_model': {
            'engine': 'ariadna', 'ephemeris_path': str(ephemeris), 'eop_path': str(eop),
            'stations': parameters, 'block_s': 30., 'degree': 5, 'sample_s': 6.,
            'derivative_steps': {'xp_rad': 1e-7, 'yp_rad': 1e-7, 'ut1_s': .1},
        },
    }
    # Сохраняем критерии расписания: пример не объявляет точность prior научным выигрышем.
    intent.provenance.update(purpose='explicit_ariadna_api_example', production_configuration=False,
        station_inputs='upstream ARIADNA CFX example; KALYAZIN zero velocity makes its reference epoch immaterial',
        stochastic_inputs='synthetic clock, wet atmosphere and measurement errors')
    return intent


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--ephemeris', type=Path, required=True)
    parser.add_argument('--eop', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    intent = make_intent(args.ephemeris, args.eop)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(intent.to_dict(), ensure_ascii=False, indent=2) + '\n')
    print(args.output)


if __name__ == '__main__':
    main()
