"""Additional time-stamped channels in saved model records. No simulator calls."""

import json
import math

from planner.errors import PlannerError

CLOCKS={'time_s','start_s','end_s','ready_s','slew_start_s'}
IDENTITY=('table','station_id','resource_id','spacecraft_id','instrument_id','sensor_id','channel_id','station_a','station_b','device_id','baseline_id')
METADATA={'provenance','payload_refs','units','telemetry_units','artifacts','type','name','id','drive_model'}
LABELS={'signal':'Измеренный сигнал','received_at_s':'Поступление записи','delay_s':'Задержка', 'available_at_s':'Поступление данных', 'correlation_ready_s':'Готовность видности',
        'data_age_at_arrival_s':'Возраст записи при поступлении', 'transmitter_axes':'Бортовая передающая антенна','el_deg':'Угол места','az_mean_rate_deg_s':'Средняя скорость азимута',
        'el_mean_rate_deg_s':'Средняя скорость угла места','pointing_error_deg':'Ошибка наведения луча','entry_state':'Состояние на входе','movement':'Перенаведение','axis_motion':'Движение осей',
        'exposure_s':'Экспозиция','reference_exposure_s':'Опорная экспозиция',
        'intervals_s':'Границы интервалов','usable_intervals_s':'Границы полезных интервалов',
        'reference_usable_intervals_s':'Границы полезных интервалов опорной экспозиции',
        'ready_s':'Момент готовности','az_deg':'Азимут','observed_delay_s':'Измеренная задержка',
        'expected_delay_s':'Ожидаемая задержка','reference_delay_s':'Опорная задержка','usable':'Пригодность измерения',
        'cumulative_slew_deg':'Накопленный путь','angular_path_deg':'Угловой путь','duration_s':'Длительность',
        'visibility_real':'Действительная часть видности','visibility_imag':'Мнимая часть видности',
        'sigma_visibility':'Тепловой шум видности','channel_flux_jy':'Поток в спектральном канале','axis_samples':'Привод антенны',
        'az_rate_deg_s':'Скорость по азимуту','el_rate_deg_s':'Скорость по высоте'}


def _number(value):
    return type(value) in (int,float) and math.isfinite(value)


def identifier(path):
    # Keys with dots, slashes or numeric spellings stay distinct from array indices.
    return json.dumps(path,ensure_ascii=False,separators=(',',':'))


def label(path):
    return ' / '.join(LABELS.get(k,k) for k in path if isinstance(k,str))


def published_units(entity):
    units=dict(getattr(entity,'telemetry_units',{}) or {})
    arrays=getattr(entity,'arrays',None)
    if isinstance(arrays,dict) and isinstance(arrays.get('units'),dict):
        units.update({k:v for k,v in arrays['units'].items() if isinstance(v,str)})
    if getattr(getattr(entity,'scenario',None),'scenario',None)=='antennaarray' and hasattr(entity,'records'):
        # This is the unit used in the antennaarray delay record contract.
        units.update({key:'s' for key in ('observed_delay_s','reference_delay_s','expected_delay_s','sigma_delay_s',
                                         'linearization_remainder_s','scan_start_s','scan_end_s')})
    schedule=getattr(entity,'schedule',entity)
    if getattr(getattr(schedule,'scenario',None),'scenario',None)=='antennaarray':
        from planner.physics.telemetry.telemetry_fields import ANTENNA_FIELDS
        for key in ('az_deg','el_deg','az_velocity_deg_s','el_velocity_deg_s','cumulative_slew_deg','long_slew_count'):
            if key in ANTENNA_FIELDS:
                units.setdefault('entry_state.'+key,ANTENNA_FIELDS[key][1])
    declared=getattr(entity,'provenance',{}).get('record_units')
    if isinstance(declared,dict):
        units.update({key:unit for key,unit in declared.items() if isinstance(unit,str)})
    return units


def measurement_rows(rows, units):
    """Place exposure records at their declared start on the schedule's SI time axis."""
    for row in rows:
        if (isinstance(row,dict) and 'time_s' not in row and 'ready_s' not in row
                and units.get('start_s') in ('s','с') and _number(row.get('start_s'))):
            yield {**row,'time_s':row['start_s']}
        elif (isinstance(row,dict) and 'time_s' not in row and 'ready_s' not in row
              and units.get('intervals_s')=='s' and isinstance(row.get('intervals_s'),list) and row['intervals_s']
              and all(isinstance(v,list) and len(v)==2 and _number(v[0]) and _number(v[1]) and v[0]<v[1] for v in row['intervals_s'])):
            # An exposure mean becomes observable when its final contributing interval ends.
            start, end = max(row['intervals_s'], key=lambda interval:interval[1])
            yield {**row, 'time_s':end, 'start_s':start, 'end_s':end}
        elif (isinstance(row,dict) and units.get('scan_start_s')=='s' and units.get('scan_end_s')=='s'
              and all(_number(row.get(k)) for k in ('scan_start_s','time_s','scan_end_s'))
              and 'start_s' not in row and 'end_s' not in row and row['scan_start_s']<=row['time_s']<=row['scan_end_s']):
            yield {**row,'start_s':row['scan_start_s'],'end_s':row['scan_end_s']}
        else:
            yield row


def _leaves(obj, path, clock, group, selected):
    if selected is not None and path != selected[:len(path)]:
        return
    if isinstance(obj,dict):
        inner=next((obj[k] for k in ('time_s','ready_s') if _number(obj.get(k))),clock)
        if path:
            own=next((str(obj[k]) for k in ('id','name',*IDENTITY) if isinstance(obj.get(k),(str,int))),None)
            if own is not None:
                group=(*group,own)
        keys=obj.keys() if selected is None else selected[len(path):len(path)+1]
        for k in keys:
            if k not in obj or not isinstance(k,str) or k in CLOCKS or k in IDENTITY or k in METADATA or k.endswith(('_id','_sha256','_hash')):
                continue
            stamp=obj.get('slew_start_s') if k=='movement' else None
            yield from _leaves(obj[k],(*path,k),stamp if _number(stamp) else inner,group,selected)
    elif isinstance(obj,(list,tuple)):
        for i,v in enumerate(obj):
            has_identity=isinstance(v,dict) and (_number(v.get('time_s')) or any(isinstance(v.get(k),(str,int)) for k in ('name','id',*IDENTITY)))
            subgroup=group if has_identity else (*group,'Компонента '+str(i+1))
            yield from _leaves(v,(*path,None),clock,subgroup,selected)
    elif path and _number(clock) and (selected is None or selected==path) and (obj is None or _number(obj) or isinstance(obj,(str,bool))):
        yield path,clock,group,obj


def observations(row,selected=None):
    if isinstance(row,dict):
        group=tuple(str(row[k]) for k in IDENTITY if isinstance(row.get(k),(str,int)))
        if 'ground_station_id' in row:
            group += tuple(str(row[k]) for k in ('ground_station_id','band','target_id') if isinstance(row.get(k),str))
        yield from _leaves(row,(),None,group,selected)


def discover(rows, prefix, source, role, units, descriptors):
    for row in rows:
        for path,_,_,value in observations(row):
            if value is None:
                continue
            kind='switch' if isinstance(value,bool) else 'category' if isinstance(value,str) else 'number'
            if (path,kind) in descriptors:
                continue
            if kind=='category' and (len(value)>128 or not value.strip()):
                continue
            key=identifier(path)
            # A nested channel may declare a unit by its full path. Leaf-only units
            # apply only to top-level fields, so unrelated modules cannot share units.
            pointer='/'+ '/'.join('*' if k is None else k.replace('~','~0').replace('/','~1') for k in path)
            unit=units.get(pointer,units.get('.'.join(k for k in path if k is not None)))
            descriptors[path,kind]={'id':prefix+kind+'/'+key,'label':label(path),'unit':unit,
                               'source':source,'role':role,'kind':kind,'line_shape':'linear' if kind=='number' else 'hv'}
        yield row


def sample_channel(rows, path, *, kind, reduce, timed_exposures=False, usable_intervals=False):
    categories={}
    clipped=False
    def stream():
        nonlocal clipped
        previous_end = {}
        for record in rows:
            if not isinstance(record, dict):
                continue
            start, end = (record.get('start_s'), record.get('end_s')) if timed_exposures else (None, None)
            intervals = record.get('usable_intervals_s') if usable_intervals else None
            if (isinstance(intervals, list) and intervals and
                    all(isinstance(span,(list,tuple)) and len(span)==2 and all(_number(x) for x in span)
                        and span[0]<span[1] for span in intervals)):
                start, end = min(span[0] for span in intervals), max(span[1] for span in intervals)
            for _,t,group,v in observations(record,path):
                if kind=='switch' and type(v) is bool:
                    y=float(v)
                elif kind=='number' and _number(v):
                    y=float(v)
                elif kind=='category' and isinstance(v,str) and v and len(v)<=128:
                    if v not in categories and len(categories)>=64:
                        clipped=True
                        y=None
                    else:
                        y=float(categories.setdefault(v,len(categories)))
                else:
                    y=None
                series = {'label':' / '.join(group) or label(path)}
                if _number(start) and _number(end) and start <= t <= end and start < end:
                    last = previous_end.get(group)
                    if last is not None and last < start:
                        yield group, series, last, None
                    previous_end[group] = max(last, end) if last is not None else end
                yield group,series,t,y
    data=reduce(stream())
    if kind=='category' and categories:
        data['axis']={'range':[-.5,max(.5,len(categories)-.5)],'values':list(categories.values()),'labels':list(categories),'power':0,'offset':0,'note':''}
    elif kind=='switch':
        data['axis']={'range':[-.07,1.07],'values':[0,1],'labels':['Нет','Да'],'power':0,'offset':0,'note':''}
    data['partial']=clipped
    return data


def parse_path(raw):
    try:
        path=json.loads(raw)
        if not isinstance(path,list) or not path or any(k is not None and not isinstance(k,str) for k in path):
            raise ValueError
        return tuple(path)
    except (ValueError,TypeError) as error:
        raise PlannerError('PLOT_EMPTY','Неизвестный путь величины') from error
