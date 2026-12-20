"""Fringe-stopped space VLBI of unresolved phase-centre sources, with shared station errors."""
from copy import deepcopy
from itertools import combinations
import math

import numpy as np
from scipy.constants import c

from planner.physics.astrometry import ARRAY_VISIBILITY_FORMAT as FORMAT
from planner.domain import SyntheticDataset
from planner.domain.plans import schedule_hash
from planner.errors import PlannerError
from planner.physics.astrometry.geometry import source_coordinates
from planner.plugins.experiment.design.programs import SYSTEM_SCENARIO
from planner.plugins.science.astrometry.ariadna_array import AriadnaArrayProgram
from planner.plugins.science.spacecraft.coverage.delivery import delivery_receipt
from planner.plugins.science.spacecraft.coverage import masks
from planner.plugins.science.svlbi import baseline_noise_jy
from planner.plugins.twin.spacecraft.spacecraft_storage import stream_band
from planner.ports.schema import finite_number
from planner.runtime.engines.implementation import engine_spec
from planner.runtime.system_science import iter_system_executions
from planner.ports.runtime_budget import check_budget
from planner.storage.local_project_store import digest

ERROR_FIELDS = ('log_gain_std', 'phase_std_rad', 'clock_std_s', 'orbit_std_m')
UNITS = {'time_s':'s', 'start_s':'s', 'end_s':'s', 'exposure_s':'s', 'available_at_s':'s', 'correlation_ready_s':'s', 'data_age_at_arrival_s':'s',
         'frequency_hz':'Hz', 'bandwidth_hz':'Hz', 'delay_s':'s', 'u_lambda':'1', 'v_lambda':'1',
         'w_lambda':'1', 'visibility_real':'Jy', 'visibility_imag':'Jy', 'sigma_visibility':'Jy'}


def number(value, *, positive=False):
    return finite_number(value) and (value > 0 if positive else value >= 0)


def configuration(scene, *, generating=True):
    cfg = scene.config.get('science', {})
    if not isinstance(cfg,dict):
        raise PlannerError('ARRAY_CORRELATION_CONFIG','Нужна конфигурация совместного наблюдения')
    stations, sources = cfg.get('participants'), cfg.get('point_sources')
    if (set(cfg)-{'data_location','participants','point_sources','observation_ids','receiver_id','as_of_s','efficiency','delay_model','processing'}
            or cfg.get('data_location')!='ground' or not isinstance(stations, dict) or len(stations)<2 or not isinstance(sources, dict) or not sources
            or not isinstance(cfg.get('observation_ids'),list) or not cfg['observation_ids']
            or not all(isinstance(x,str) and x for x in cfg['observation_ids'])
            or len(set(cfg['observation_ids'])) != len(cfg['observation_ids'])
            or not isinstance(cfg.get('delay_model'),dict)
            or not isinstance(cfg.get('receiver_id'),str) or not cfg['receiver_id']
            or not number(cfg.get('as_of_s')) or not number(cfg.get('efficiency'),positive=True) or cfg['efficiency']>1):
        raise PlannerError('ARRAY_CORRELATION_CONFIG', 'Нужны борта, сканы, точечные источники, получатель, момент обработки и эффективность')
    for spec in stations.values():
        if (not isinstance(spec,dict) or not isinstance(spec.get('instrument'),str) or not spec['instrument']
                or not isinstance(spec.get('band'),str) or not spec['band']
                or any(not number(spec.get(key)) for key in ERROR_FIELDS)):
            raise PlannerError('ARRAY_STATION_CONFIG', 'Для каждого борта задайте прибор и неопределённости усиления, фазы, часов и орбиты')
    for source in sources.values():
        if (not isinstance(source,dict) or source.get('role') not in ('science','calibrator')
                or (generating or source['role']=='calibrator') and not number(source.get('flux_jy'),positive=True)):
            raise PlannerError('ARRAY_POINT_SOURCE', 'Задайте роль и поток каждой синтетической точечной цели')
    if 'processing' in cfg:
        processing = cfg['processing']
        if (not isinstance(processing,dict) or set(processing)!={'correlation_latency_s','fit_latency_s','source'}
                or not isinstance(processing['source'],str) or not processing['source']
                or any(not number(processing[k]) for k in ('correlation_latency_s','fit_latency_s'))):
            raise PlannerError('ARRAY_PROCESSING_CLOCK','Явно укажите обе задержки обработки и их происхождение')
    ground = [s for s in stations.values() if 'station_id' in s]
    space = [s.get('input_ref', key) for key, s in stations.items() if 'station_id' not in s]
    if (len(space)<2 or any(not isinstance(ref, str) or not ref.strip() for ref in space)
            or len(set(space))!=len(space)
            or any(not isinstance(s.get(k),str) or not s[k] for s in ground for k in ('station_id','input_ref'))
            or any(s['input_ref'] in space for s in ground)
            or len({(s['input_ref'],s['station_id']) for s in ground})!=len(ground)):
        raise PlannerError('ARRAY_STATION_CONFIG','Нужны два разных борта и однозначные физические станции')
    return cfg


def substream(seed, identity):
    return np.random.default_rng(int(digest([seed, identity]), 16))


def station_response(errors, frequency, direction):
    log_gain, phase, clock, *offset = errors
    return np.exp(log_gain + 1j * (phase + 2*math.pi*frequency*(clock - np.dot(offset,direction)/c)))


def station_scales(spec):
    return np.array([spec['log_gain_std'],spec['phase_std_rad'],spec['clock_std_s'], *([spec['orbit_std_m']]*3)])


def recording(native, action, station):
    scene, params = native.schedule.scenario, action.parameters
    instrument = scene.config.get('system_instruments',{}).get(station['instrument'],{})
    declared = instrument.get('observation_contract',{}).get('instrument')
    if not declared or params.get('instrument') != declared:
        raise PlannerError('ARRAY_RECORDING_INSTRUMENT', 'Исполненная запись не соответствует выбранному приёмнику')
    band = station['band']
    streams = [s for s in params.get('recording_streams',[]) if stream_band(action,s)==band]
    if len(streams)!=1:
        raise PlannerError('ARRAY_RECORDING_CHANNEL', 'Выбранному диапазону должен соответствовать один записанный поток')
    channel = streams[0].get('correlation_channel')
    if (not isinstance(channel,dict) or not isinstance(channel.get('polarization'),str) or not channel['polarization']
            or any(not number(channel.get(key),positive=True) for key in ('frequency_hz','bandwidth_hz','sefd_jy'))):
        raise PlannerError('ARRAY_RECORDING_CHANNEL', 'В исполненной записи нужны частота, полоса, поляризация и SEFD')
    from planner.physics.instrumentation.instrument_bands import validate_frequency
    validate_frequency(scene.config.get('receiver_bands'),band,channel['frequency_hz'],channel['bandwidth_hz'])
    if (streams[0].get('representation') not in ('real','iq') or not number(streams[0].get('sample_rate_hz'),positive=True)
            or channel['bandwidth_hz'] > streams[0]['sample_rate_hz'] / (2 if streams[0]['representation']=='real' else 1)):
        raise PlannerError('ARRAY_RECORDING_CHANNEL', 'Полоса должна помещаться в RF-паспорт и записанный поток')
    return {**channel,'band':band}


class ArrayVisibilityEngine:
    SCENARIOS = (SYSTEM_SCENARIO,)
    IMPLEMENTATION_PACKAGES = ('numpy','scipy','astropy')
    IMPLEMENTATION_FILES = {'cfx':'../ariadna_cfx.py','files':'../ariadna_inputs.py',
                            'stream':'../../../twin/spacecraft/spacecraft_storage.py',
                            'receiver_bands':'../../../../physics/instrumentation/instrument_bands.py',
                            'ground_recorder':'../../../twin/antenna/station_recording.py', 'array':'../ariadna_array.py','native':'../ariadna.py','orbit':'../../spacecraft/ariadna_orbit.py',
                            'orbit_sampling': '../../../../physics/astrometry/ariadna_sampling.py',
                            'receipt':'../../spacecraft/coverage/delivery.py','sensitivity':'../../svlbi.py',
                            'execution':'../../../../runtime/system_science.py'}

    def __init__(self, context):
        self.context = context
        self.spec = engine_spec(type(self), 'observation', 'array_visibility', complex_visibilities=True,
            world_model={'title':'Совместные видности','scope':'общая модель интерферометра',
                         'provider_path':['science','delay_model','engine'], 'provider_label':'Расчёт задержек',
                         'description':'Корреляция записей двух бортов после доставки, с задержками полной ARIADNA.'})

    def exposure_actions(self, schedule):
        ids = set(configuration(schedule.scenario)['observation_ids'])
        return [a.name for a in schedule.actions if a.goal_id in ids and a.kind=='system_observation']

    def generate(self, execution, seed=42):
        from astropy.time import TimeDelta
        from planner.physics.astrometry.time import utc_time
        scene = execution.schedule.scenario
        epoch = utc_time(scene.epoch_utc)
        cfg = configuration(scene)
        refs = sorted(cfg['participants'])
        scans = {a.goal_id:a for a in execution.executed_actions if a.kind=='system_observation'}
        requested = cfg['observation_ids']
        available_goals = {g.name for g in execution.schedule.goals.get_items() if g.kind=='system_observation'}
        if any(key not in available_goals for key in requested):
            raise PlannerError('ARRAY_OBSERVATION_UNKNOWN','Запрошенный скан должен быть наблюдением общей программы')
        measurements = {key:{} for key in requested}
        directions, rejected = {}, []
        ground = {key:cfg['participants'][key] for key in refs if 'station_id' in cfg['participants'][key]}
        owners = {key:cfg['participants'][key].get('input_ref', key) for key in refs}
        space = {key:owners[key] for key in refs if key not in ground}
        for owner, native, mapping in iter_system_executions(self.context, execution, input_refs=sorted(set(owners.values()))):
            observed = {a.goal_id:a for a in native.executed_actions}
            losses = masks.execution_losses(native) if owner in space.values() else []
            catalogue = {s['source_id']:s for s in native.schedule.scenario.config['sources']}
            for key in requested:
                ids = mapping.get(key, ())
                action = observed.get(ids[0]) if len(ids)==1 else None
                if key not in scans or action is None:
                    continue
                for ref in refs:
                    if owners[ref]!=owner:
                        continue
                    spec = cfg['participants'][ref]
                    if ref in ground:
                        feed = native.schedule.scenario.config.get('system_instruments',{}).get(spec['instrument'],{})
                        device = feed.get('observation_contract',{}).get('recorder')
                        if (not device or feed['carrier_id']!=spec['station_id'] or spec['station_id'] not in action.resources
                                or spec['instrument'] not in action.parameters.get('instrument_ids',[]) or device['band']!=spec['band']):
                            raise PlannerError('ARRAY_RECORDING_INSTRUMENT','Скан станции не использует выбранный регистратор',station=ref)
                        channel = {**device['correlation_channel'],'band':device['band']}
                        intervals = [[action.start_s,action.get_end_s()]]
                        receipt = native.provenance.get('local_recordings',{}).get(action.goal_id,{}).get(spec['instrument'],{})
                        if receipt.get('receiver_id')!=cfg['receiver_id']:
                            receipt = {'status':'UNKNOWN','received_at_s':None,'reason':'ground_recording_not_at_correlator'}
                    else:
                        channel = recording(native,action,spec)
                        intervals = masks.usable_intervals(native.schedule,action,channel['band'],losses=losses)
                        if not action.parameters.get('partial_science_allowed',False) and not masks.complete_intervals(action,intervals):
                            intervals = []
                        receipt = delivery_receipt(native,action,channel['band'],receiver_id=cfg['receiver_id'],as_of_s=cfg['as_of_s'])
                    measurements[key][ref] = (channel,receipt,intervals)
                ra,dec = source_coordinates(catalogue[action.target_id])
                directions[key] = [math.cos(dec)*math.cos(ra),math.cos(dec)*math.sin(ra),math.sin(dec)]
        eligible = [k for k in requested if len(measurements[k])==len(refs)]
        rejected.extend({'observation':k,'reason':'missing_executed_exposure'} for k in requested if k not in eligible)
        array = None
        records = []
        states = {r:substream(seed,['station',r]).normal(size=6)*station_scales(cfg['participants'][r]) for r in refs}
        for key in eligible:
            action = scans[key]
            target = cfg['point_sources'].get(action.target_id)
            if target is None:
                raise PlannerError('ARRAY_POINT_SOURCE', 'Нет модели источника исполненного наблюдения', source=action.target_id)
            for a,b in combinations(refs,2):
                check_budget()
                left, right = measurements[key][a][0], measurements[key][b][0]
                receipts = {r:measurements[key][r][1] for r in (a,b)}
                if any(v.get('status')!='DELIVERED' or v.get('received_at_s') is None
                       or v['received_at_s']>cfg['as_of_s'] for v in receipts.values()):
                    rejected.append({'observation':key,'baseline':[a,b],'receipts':receipts,'reason':'recordings_not_available'})
                    continue
                available = max(v['received_at_s'] for v in receipts.values())
                ready = available+cfg['processing']['correlation_latency_s'] if 'processing' in cfg else None
                if ready is not None and ready>cfg['as_of_s']:
                    rejected.append({'observation':key,'baseline':[a,b],'reason':'correlation_pending','available_at_s':available,'correlation_ready_s':ready})
                    continue
                if any(left[k]!=right[k] for k in ('frequency_hz','bandwidth_hz','polarization')):
                    rejected.append({'observation':key,'baseline':[a,b],'reason':'incompatible_channels'})
                    continue
                intervals = masks.intersect([measurements[key][a][2],measurements[key][b][2]])
                if not intervals:
                    rejected.append({'observation':key,'baseline':[a,b],'reason':'no_joint_usable_exposure'})
                    continue
                if array is None:
                    array = AriadnaArrayProgram.from_system(self.context, execution, input_refs=space, ground_participants=ground,
                                                           observation_ids=eligible, configuration=cfg['delay_model'])
                    polys = array.calculate()
                for begin,end in intervals:
                    t = (begin+end)/2
                    geom = array.baseline(polys,action.target_id,a,b,t)
                    freq = left['frequency_hz']
                    sigma = baseline_noise_jy(left['sefd_jy'],right['sefd_jy'],left['bandwidth_hz'],end-begin,cfg['efficiency'])
                    gain = station_response(states[b],freq,directions[key])*station_response(states[a],freq,directions[key]).conjugate()
                    noise = substream(seed,['thermal',key,a,b,begin,end]).normal(scale=sigma,size=2)
                    visibility = target['flux_jy']*gain + complex(*noise)
                    records.append({'observation_id':key,'target_id':action.target_id,'role':target['role'],
                        'station_a':a,'station_b':b,'time_s':t,'time_utc':(epoch+TimeDelta(t,format='sec')).utc.isot+'Z','start_s':begin,'end_s':end,
                        'exposure_s':end-begin,'frequency_hz':freq,'bandwidth_hz':left['bandwidth_hz'],
                        'polarization':left['polarization'],'band_a':left['band'],'band_b':right['band'],
                        'instrument_a':cfg['participants'][a]['instrument'],'instrument_b':cfg['participants'][b]['instrument'],
                        'direction_icrf':directions[key],'delay_s':geom['delay_s'],
                        **{k+'_lambda':geom[k+'_s']*freq for k in ('u','v','w')},
                        'visibility_real':float(visibility.real),'visibility_imag':float(visibility.imag),'sigma_visibility':sigma,
                        'receiver_id':cfg['receiver_id'],'receipts':receipts,
                        'time_is_upper_bound':any(v.get('time_is_upper_bound',False) for v in receipts.values()),'available_at_s':available,'data_age_at_arrival_s':available-t,'correlation_ready_s':ready})
        return SyntheticDataset(name='array-visibilities', scenario=scene.clone(), schedule_hash=schedule_hash(execution.schedule),
            records=records, fidelity='synthetic', provenance={'engine':self.spec.clone(),'format_id':FORMAT,'seed':seed,
                'record_units':UNITS,'rejected':rejected,'source_execution':execution.name,
                'model_results':deepcopy(execution.provenance['model_results']),
                'delay_model':deepcopy(array.provenance) if array else None,
                'station_error_model':'constant station log-gain, phase, clock and GCRS position offsets per session',
                'station_realizations':{k:v.tolist() for k,v in states.items()},'data_location':'ground',
                'record_availability_checked':True,
                'visibility_convention':'phase-centre point source; gain_b * conjugate(gain_a); thermal sigma per quadrature'})
