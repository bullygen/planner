"""Один короткий КРСДБ-скан: настоящая SOAP и полная внешняя ARIADNA.

Фабрика создаёт только входы. Запуск файла сохраняет JSON и не исполняет
сценарий. Нужны местные JPL/EOP, SoapAdapter и готовый SOAP runtime.
Приёмники, изображение и доступность станций учебные; координаты и параметры
ARIADNA станций заданы в этом файле по эталонному CFX внешней библиотеки.
"""
from copy import deepcopy
import argparse
import json
from pathlib import Path

from mission_planner.errors import PlannerError
from mission_planner.physics.antenna.antenna import visibility
from mission_planner.physics.astrometry.geometry import eop_values
from mission_planner.scenarios.svlbi import demo_intent, demo_resources


from mission_planner.scenarios.antenna.antennaarray import demo_intent as antenna_demo_intent


def ground_inputs(ephemeris_path, eop_path=None, *, seed=42):
    """Наземные координаты и параметры CFX заданы здесь, без другого примера.

    XYZ — m, скорость — m/year, смещение оси — m, эпоха координат — MJD.
    Источник чисел — эталонный CFX внешней ARIADNA; параметры приёмников
    и доступность в make_intent остаются явно учебными.
    """
    ephemeris = Path(ephemeris_path).expanduser().resolve(strict=True)
    if not ephemeris.is_file():
        raise ValueError('ephemeris_path должен указывать на файл JPL')
    if eop_path is None:
        import ariadna_data
        eop_path = ariadna_data.catalogue_directory() / 'EOPC04_14_IAU2000_62-now.cat'
    eop = Path(eop_path).expanduser().resolve(strict=True)
    ground = antenna_demo_intent(seed=seed, scan_count=1).scenario
    station_data = [
        ('BADARY', [-838200.9324, 3865751.5664, 4987670.908], [-.02696, -.00142, -.0035], -.004, 54466., 'AZEL'),
        ('KALYAZIN', [2731190.445, 2126198.279, 5339535.645], [0., 0., 0.], 0., 51544.5, 'AZEL'),
        ('HARTRAO', [5085442.7712, 2668263.7038, -2768696.8294], [-.0011, .0195, .01621], 6.692, 54466., 'EQUA'),
    ]
    parameters = {}
    for station, (name, xyz, velocity, axis, epoch, mount) in zip(ground.config['stations'], station_data, strict=True):
        station['ecef_m'] = xyz
        parameters[station['station_id']] = {
            'name': name, 'velocity_m_per_year': velocity,
            'coordinate_epoch_mjd': epoch, 'axis_offset_m': axis, 'mount': mount,
        }
    return ground, {'engine': 'ariadna', 'ephemeris_path': str(ephemeris),
                    'eop_path': str(eop), 'stations': parameters}


def science_settings(source_id):
    """Вернуть малую статическую модель: один Jy в центре, GP3, два узла каждой квадратуры."""
    return {
        'bands': {'GP3': {'frequency_hz': 100e9, 'bandwidth_hz': 1e9,
                         'coherence_time_s': 5., 'correlator_efficiency': .9}},
        'spacecraft_sefd_jy': {'GP3': 1000.}, 'calibration_covariance_jy2': None,
        'time_quadrature_order': 2, 'frequency_quadrature_order': 2,
        'sky_model': {'source_id': source_id,
            'image_jy_per_pixel': [[0., 0., 0.], [0., 1., 0.], [0., 0., 0.]],
            'pixel_direction_cosine': 1e-8, 'max_dense_pixels': 9,
            'reference_frequency_hz': 100e9, 'spectral_index': 0.},
        'reconstruction': {'ridge_precision_jy_minus2': 0., 'tolerance': 1e-10, 'max_iterations': 200},
        'dense_budget': {'max_visibilities': 64, 'max_operator_elements': 4096,
                         'max_covariance_elements': 16384},
        'geometry': {'source_id': source_id, 'sample_interval_s': 5., 'max_samples': 64,
            'beam_weighting': 'equal_samples',
            'beam_grid': {'shape': [3, 3], 'pixel_direction_cosine': 1e-8, 'max_pixels': 9}},
    }


def make_intent(ephemeris_path, eop_path=None, *, seed=42):
    """Вернуть ExperimentIntent с одним сканом и запасом орбиты для ARIADNA.

    ephemeris_path — местный файл JPL; eop_path — местный C04 рядом с каталогами.
    Если EOP не передан, используется комплект ariadna_data. Выбирается первая
    из явно заданных станций, видящая учебную цель на всём интервале скана.
    """
    ground, delay = ground_inputs(ephemeris_path, eop_path, seed=seed)
    intent = demo_intent(seed=seed, scan_count=1)
    scene, config = intent.scenario, intent.scenario.config
    scene.horizon_s += 40.
    for goal in intent.goals.get_items():
        for window in goal.windows:
            window.set({'start_s': window.start_s + 20., 'end_s': window.end_s + 20.})
    config['soap_payload']['simulation']['interval'] = scene.horizon_s
    config['soap_timeout_s'] = 15.
    config['transition']['max_native_evaluations'] = 16
    config['resources'] = demo_resources(scene.horizon_s)
    science_scan = next(goal for goal in intent.goals.get_items() if goal.kind == 'science_scan')
    begin, end = science_scan.windows[0].start_s, science_scan.windows[0].end_s
    source = config['sources'][0]
    candidates = []
    for template, station in zip(config['stations'], ground.config['stations'], strict=True):
        candidate = deepcopy(template)
        candidate.update(station_id=station['station_id'], ecef_m=station['ecef_m'],
                         availability=[[0., scene.horizon_s]])
        candidate['provenance'] = {'synthetic': True,
            'coordinates': 'upstream ARIADNA CFX example',
            'sefd': 'explicit synthetic sensitivity', 'availability': 'declared tutorial interval'}
        if visibility(source, candidate, scene.epoch_utc, begin, end,
                      eop_values(config), step_s=1., retain_samples=False)['visible']:
            candidates.append(candidate)
    if not candidates:
        raise PlannerError('DEMO_GEOMETRY_UNAVAILABLE', 'Ни одна заданная станция не видит учебный скан')
    config['stations'] = candidates[:1]
    config['array_id'] = 'tutorial-space-ground-baseline'
    delay['stations'] = {s['station_id']: delay['stations'][s['station_id']] for s in config['stations']}
    delay.update(orbit_frame='GCRS', orbit_max_gap_s=1., block_s=6., sample_s=1., degree=3)
    config['science'] = science_settings(source['source_id']) | {'delay_model': delay}
    scene.profile.observation, scene.profile.science = 'visibility', 'image'
    intent.provenance.update(purpose='full_soap_ariadna_visibility_api_example',
        production_configuration=False, scientific_acceptance=False,
        calibration='ideal post-calibration covariance in sandbox; one partial scan triplet')
    return intent


def main():
    """Сохранить входной JSON без запуска GDS, SOAP и ARIADNA."""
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
