"""On-site recording of complete exposures by an explicitly equipped ground feed."""
import math

from planner.domain import Violation
from planner.errors import PlannerError
from planner.ports.schema import finite_number


def validate(recorder):
    keys = {'site_id', 'capacity_bytes', 'writer_bps', 'band', 'sample_rate_hz','bits_per_sample','streams',
            'representation','correlation_channel'}
    if (not isinstance(recorder,dict) or set(recorder)!=keys or not isinstance(recorder['site_id'],str)
            or not recorder['site_id'] or not isinstance(recorder['band'],str) or not recorder['band']
            or any(not finite_number(recorder[k]) or recorder[k]<=0
                   for k in ('writer_bps','sample_rate_hz'))
            or any(type(recorder[k]) is not int or recorder[k]<1 for k in ('capacity_bytes','bits_per_sample','streams'))
            or recorder['representation'] not in ('real','iq') or not isinstance(recorder['correlation_channel'],dict)):
        raise PlannerError('GROUND_RECORDER_INVALID','Нужны адрес регистратора, ёмкость, темп записи и параметры потока')


    channel = recorder['correlation_channel']
    if (not isinstance(channel.get('polarization'),str) or not channel['polarization']
            or any(type(channel.get(k)) not in (int,float) or not math.isfinite(channel[k]) or channel[k]<=0
                   for k in ('frequency_hz','bandwidth_hz','sefd_jy'))
            or channel['bandwidth_hz']>recorder['sample_rate_hz']/(2 if recorder['representation']=='real' else 1)):
        raise PlannerError('GROUND_RECORDER_INVALID','Нужен совместимый с оцифровкой измерительный канал')


def record(scene, actions):
    feeds = scene.config.get('system_instruments',{})
    if not any('recorder' in feed.get('observation_contract',{}) for feed in feeds.values()):
        return {}, []
    used, receipts, errors = {}, {}, []
    for action in sorted(actions,key=lambda row:(row.start_s,row.name)):
        if action.kind!='science_scan':
            continue
        for feed in action.parameters.get('instrument_ids',[]):
            spec = feeds.get(feed,{}).get('observation_contract',{}).get('recorder')
            if spec is None:
                continue
            validate(spec)
            rate = spec['sample_rate_hz']*spec['bits_per_sample']*spec['streams']*(2 if spec['representation']=='iq' else 1)
            size = math.ceil(rate*action.duration_s/8)
            total = used.get(feed,0)+size
            if rate>spec['writer_bps'] or total>spec['capacity_bytes']:
                errors.append(Violation(name='record-'+action.name+'-'+feed,code='0483_GROUND_RECORDING_LIMIT',
                    message='Электроника приёмника не может полностью записать экспозицию',
                    activity_ids=[action.name],time_range=[action.start_s,action.get_end_s()],
                    observed={'feed':feed,'required_bytes':total,'rate_bps':rate},
                    limit={'capacity_bytes':spec['capacity_bytes'],'writer_bps':spec['writer_bps']}))
                continue
            used[feed]=total
            receipts.setdefault(action.goal_id,{})[feed]={'status':'DELIVERED','received_at_s':action.get_end_s(),
                'receiver_id':spec['site_id'],'bytes':size,'band':spec['band'],'scope':'local_station_recorder'}
    return receipts,errors
