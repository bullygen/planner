"""Station coordinates, catalogue directions and teaching models for a geodetic session."""
import math
from pathlib import Path

from astropy.time import Time
from planner.domain import EngineProfile, ScenarioSnapshot
from planner.plugins.science.astrometry.ariadna_cfx import eop_window


ICRF_SOURCE = 'https://datacenter.iers.org/products/reference-systems/celestial/icrf3/icrf3sx.txt'
ICRF_SHA256 = '83abfa7c8ece43066cff93cd256e8744ecd46cdb4c1f6cde6ed4c411b0bab3bb'
# RA и Dec в радианах из строк снимка IERS. Это направления фазовых центров;
# поток, структура квазаров и чувствительность антенн из координат не выводятся.
DIRECTIONS = [
    ('ICRF J073918.0+013704','0736+017',2.0040767788116987,0.028238543724819244,1408),
    ('ICRF J083740.2+245423','0834+250',2.2587648073186926,0.4346990798070876,1620),
    ('ICRF J092833.4-040908','0926-039',2.4808014991597886,-0.07247405585949512,1792),
    ('ICRF J094635.0+101706','0943+105',2.559457713550112,0.1795077653986414,1849),
]
# Координаты XYZ (м), скорость (м/год), смещение оси (м), эпоха MJD и тип
# монтировки BADARY и KALYAZIN взяты из примера GVLBI_RAKS01A0_C, HART15M — из ITRF2014/IVS. У KALYAZIN
# скорость в этом входе нулевая, поэтому выбор опорной эпохи её не меняет.
STATIONS = [
    ('BADARY',[-838200.9324,3865751.5664,4987670.908],[-.02696,-.00142,-.0035],-.004,54466.,'AZEL'),
    ('KALYAZIN',[2731190.445,2126198.279,5339535.645],[0.,0.,0.],0.,51544.5,'AZEL'),
    ('HART15M',[5085490.8006,2668161.4281,-2768692.6691],[-.0011,.0193,.0163],1.495,55197.,'AZEL'),
]


def c04_orientation(epoch, path, *, file_refs=None):
    """Interpolate C04 on the epoch used for geometry and check the file shared with ARIADNA."""
    mjd = Time(epoch, scale='utc').mjd
    day = math.floor(mjd)
    identity, _, rows = eop_window(path, [day])
    if file_refs is not None and identity['sha256'] != file_refs['eop']['sha256']:
        raise ValueError('Геометрия и модель задержек требуют одного файла C04')
    daily = {int(row[3]): row for row in rows}
    fraction = mjd - day
    x, y, dut1 = [(1. - fraction) * float(daily[day][i]) + fraction * float(daily[day + 1][i]) for i in (4, 5, 6)]
    return dict(xp_rad=math.radians(x/3600.), yp_rad=math.radians(y/3600.), dut1_s=dut1), identity


def geodetic_network(station_rows, directions, *, epoch, horizon_s, objective, ephemeris_path=None,
                     eop_path=None, file_refs=None, seed=42, settle_s=2.):
    """Prepare a fresh physical network. Return the scene and the source identities for reproduction."""
    if eop_path is None:
        import ariadna_data
        eop_path = ariadna_data.catalogue_directory()/'EOPC04_14_IAU2000_62-now.cat'
    # EOP для геометрии L2/L3 интерполируется на начало сеанса; L4 читает весь C04.
    orientation, identity = c04_orientation(epoch, eop_path, file_refs=file_refs)
    if file_refs is None:
        files = {'ephemeris_path':str(Path(ephemeris_path).resolve(strict=True)), 'eop_path':str(Path(eop_path).resolve(strict=True))}
    else:
        if ephemeris_path is not None:
            raise ValueError('Для геометрии и задержек нужен один закреплённый набор научных файлов')
        files = {'file_refs':file_refs}

    sources = [{'source_id':key,'name':alias,'ra_rad':ra,'dec_rad':dec,'frame':'ICRF','enabled':True,
                'provenance':{'source_url':ICRF_SOURCE,'source_sha256':ICRF_SHA256,'line':line}}
               for key,alias,ra,dec,line in directions]
    stations, native = [], {}
    for sid,xyz,velocity,offset,mjd,mount in station_rows:
        stations.append({'station_id':sid,'name':sid,'ecef_m':xyz,'available':True,
            'initial_state':{'az_deg':180.,'el_deg':45.}, 'az_limits_deg':[-180.,540.], 'el_limits_deg':[5.,90.],
            'min_elevation_deg':10., 'max_az_speed_deg_s':2. if sid=='HART15M' else 10.,
            'max_el_speed_deg_s':1. if sid=='HART15M' else 10.,
            'az_acceleration_deg_s2':5.,'el_acceleration_deg_s2':5.,'settle_s':settle_s,
            'clock_noise':{'random_walk_s2_per_s':1e-26,'integrated_walk_s2_per_s3':1e-33},
            'wet_turbulence':{'cn_m_minus_one_third':1e-7,'height_m':1000.,
                              'wind_enu_m_s':[5.,0.,0.],'quadrature_order':16}})
        native[sid] = {'name':sid,'velocity_m_per_year':velocity,'axis_offset_m':offset,
                       'coordinate_epoch_mjd':mjd,'mount':mount}
    prior_diagonal = [1e4]*3 + [100.]*4 + [1.]*3
    config = {'sample_axis_rates':True,'stations':stations,'sources':sources,'constraints':[],
        'eop':orientation,
        'minimum_stations_per_science_scan':3,'scan_duration_range_s':[20.,30.],'geometry_step_s':5.,
        'target_observations_per_day':1400,'observation_unit':'network_scan','data_latency':{'status':'not_modeled'},
        'gds':{'iterations':300,'restarts':2,'repair_steps':80,'seed':seed},
        'planning_metrics':{'action_kinds':['science_scan']},'objectives':[
            objective],
        'science':{'parameter_scales':[1e-8,1e-8,1e-4,1e-10,1e-10,1e-13,1e-13,.01,.01,.01],
            'true_parameter_offsets':[2e-9,-3e-9,5e-5,0.,0.,0.,0.,0.,0.,0.], 'delay_sigma_ps':20.,
            'prior_covariance_scaled':[[v if i==j else 0. for j in range(10)] for i,v in enumerate(prior_diagonal)],
            'delay_model':{'engine':'ariadna',**files,'stations':native,'block_s':30.,'degree':5,'sample_s':6.,
                           'derivative_steps':{'xp_rad':1e-7,'yp_rad':1e-7,'ut1_s':.1}}}}
    scene=ScenarioSnapshot(name='ground-network',scenario='antennaarray',frame='ICRF',epoch_utc=epoch,
        horizon_s=float(horizon_s),time_quantum_s=5.,seed=seed,sandbox=True,config=config,
        profile=EngineProfile(name='network-eop',scheduler='gds',twin='antenna',observation='eop',science='fisher'))
    return scene, dict(catalogue_sha256=ICRF_SHA256, eop_sha256=identity['sha256'])
